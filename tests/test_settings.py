import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import types
from decimal import Decimal

import pytest

from PySide6.QtWidgets import QApplication, QFileDialog, QWidget

from tests.fixtures import project_root, data_path, prepare_db
import jal.data_import.statements        # these two register their lists in Preferences
import jal.net.chain_fetchers.fetchers
from jal.db.backup_restore import JalBackup
from jal.widgets.rebuild_dialog import RebuildDialog
from jal.db.settings import JalSettings
from jal.db.settings_registry import SettingsRegistry, SettingDescriptor, SettingType, TickItem
from jal.data_import.shop_receipt import RECEIPT_INBOX_SETTING
from jal.data_import.token_filter import TokenFilter
from jal.widgets.helpers import forget_columns
from jal.widgets.preferences_dialog import PreferencesDialog, TickListWidget, near_database_path


# ----------------------------------------------------------------------------------------------------------------------
def test_typed_settings_accessors(prepare_db):
    settings = JalSettings()

    # A value that consists of digits only must stay a string - an API key is the case that matters here
    settings.setValue('TestApiKey', '9876543210')
    assert settings.getStr('TestApiKey') == '9876543210'

    settings.setValue('TestNumber', 42)
    assert settings.getInt('TestNumber') == 42
    assert settings.getStr('TestNumber') == '42'

    # bool is a subclass of int and would be stored as 'True' without an explicit conversion in setValue()
    settings.setValue('TestFlag', True)
    assert settings.getStr('TestFlag') == '1'
    assert settings.getBool('TestFlag')
    settings.setValue('TestFlag', False)
    assert not settings.getBool('TestFlag')

    # Defaults are returned for a key that doesn't exist
    assert settings.getStr('NoSuchKey') == ''
    assert settings.getStr('NoSuchKey', 'fallback') == 'fallback'
    assert settings.getInt('NoSuchKey', 7) == 7
    assert settings.getBool('NoSuchKey', True)

    # A value that doesn't convert to the requested type gives the default instead of raising, so that a
    # settings table edited by hand can't stop the application from starting.
    settings.setValue('TestBroken', 'not-a-number')
    assert settings.getInt('TestBroken', 5) == 5
    assert not settings.getBool('TestBroken')


def test_settings_registry():
    # Every registered setting has a page, and pages keep their registration order
    assert 'Blockchain' in SettingsRegistry.pages()
    keys = [x.key for x in SettingsRegistry.settings_of_page('Blockchain')]
    assert 'ApiKey_TronGrid' in keys
    assert 'TokenDustThreshold' in keys

    # A key may be registered once only - a silently ignored second registration would mean two editors
    # writing to the same row
    with pytest.raises(ValueError):
        SettingsRegistry.register(SettingDescriptor(key='ApiKey_TronGrid', page='Blockchain', label='Duplicate'))

    # Internal values are deliberately absent, so the dialog can't be used to corrupt the database
    all_keys = [x.key for page in SettingsRegistry.pages() for x in SettingsRegistry.settings_of_page(page)]
    for internal in ['SchemaVersion', 'RebuildDB', 'CleanDB', 'WindowGeometry', 'WindowState']:
        assert internal not in all_keys


def test_preferences_dialog_roundtrip(prepare_db):
    dialog = PreferencesDialog()
    # One list entry per registered page, and the stack is kept in sync with the list
    assert dialog.ui.PagesList.count() == len(SettingsRegistry.pages())
    assert dialog.ui.PagesStack.count() == dialog.ui.PagesList.count()
    assert 'ApiKey_TronGrid' in dialog._editors

    # Surrounding whitespace of a pasted API key must not be stored
    dialog._editors['ApiKey_TronGrid'].setText('  1234567890  ')
    dialog._editors['TokenDustThreshold'].setText('2.5')
    dialog.accept()
    assert JalSettings().getStr('ApiKey_TronGrid') == '1234567890'

    # A reopened dialog shows what was stored (the dialog is kept in a variable on purpose - an unreferenced
    # one is garbage collected together with its C++ widgets while it is still being examined)
    reopened = PreferencesDialog()
    assert reopened._editors['ApiKey_TronGrid'].text() == '1234567890'

    # 'Cancel' discards the edits instead of writing them
    cancelled = PreferencesDialog()
    cancelled._editors['ApiKey_TronGrid'].setText('DISCARDED')
    cancelled.reject()
    assert JalSettings().getStr('ApiKey_TronGrid') == '1234567890'


# A long text of the last column is cut instead of making the list wider than its window
def test_tick_list_fits_its_window(prepare_db):
    parent = QWidget()
    parent.resize(400, 200)
    widget = TickListWidget(parent, ["Code", "Used by"], [TickItem('EUR', ("EUR", "accounts: 4, " * 20), True, False)])
    widget.resize(400, 200)
    parent.show()
    QApplication.processEvents()
    assert widget.list.columnWidth(0) >= widget.list.sizeHintForColumn(0)
    assert widget.list.horizontalScrollBar().maximum() == 0
    parent.deleteLater()


# The size and the widths are kept by 'Cancel' too, and every list has widths of its own
def test_preferences_dialog_keeps_its_layout(prepare_db):
    forget_columns()
    parent = QWidget()
    dialog = PreferencesDialog(parent)
    dialog.show()
    lists = {key: x.list for key, x in dialog._editors.items() if hasattr(x, 'list')}
    assert len(lists) == 4
    for tree in lists.values():                           # the texts are seen at first
        assert all(tree.columnWidth(x) >= tree.sizeHintForColumn(x) for x in range(tree.columnCount() - 1))
    dialog.resize(720, 510)
    widths = {key: 130 + 10 * i for i, key in enumerate(lists)}
    for key, tree in lists.items():
        tree.setColumnWidth(0, widths[key])
    dialog.reject()
    forget_columns()                                      # they have to come back from the database

    reopened = PreferencesDialog(parent)
    reopened.show()
    assert (reopened.width(), reopened.height()) == (720, 510)
    assert {key: reopened._editors[key].list.columnWidth(0) for key in lists} == widths
    reopened.accept()
    forget_columns()
    parent.deleteLater()


def test_folder_setting(prepare_db, tmp_path, monkeypatch):
    dialog = PreferencesDialog()
    backup, inbox = dialog._editors['AutoBackupFolder'], dialog._editors[RECEIPT_INBOX_SETTING]
    db_folder = os.path.dirname(os.path.abspath(JalSettings.path(JalSettings.PATH_DB_FILE)))
    picked = tmp_path.parent / "picked"
    picked.mkdir()
    opened_at = []

    def pick(answer):
        monkeypatch.setattr(QFileDialog, 'getExistingDirectory',
                            lambda parent, title, start: opened_at.append(start) or answer)

    pick(str(picked))
    backup.button.click()
    inbox.button.click()
    assert backup.text() == "../picked"            # the same disk: relative to the database ...
    assert inbox.text() == str(picked)             # ... where the setting asks for it
    backup.button.click()
    assert opened_at == [db_folder, db_folder, str(picked)]   # opens where the setting points to

    pick("")                                       # cancelled
    backup.button.click()
    assert backup.text() == "../picked"

    real_stat = os.stat
    pick(str(picked))
    with monkeypatch.context() as patch:           # another disk
        patch.setattr(os, 'stat', lambda path, *args, **kwargs: types.SimpleNamespace(st_dev=1)
                      if str(path) == str(picked) else real_stat(path, *args, **kwargs))
        assert near_database_path(str(picked)) == str(picked)
    dialog.accept()
    assert JalSettings().getStr('AutoBackupFolder') == "../picked"
    assert JalBackup().auto_folder() == str(picked)


def test_dust_threshold_setting_reaches_filter(prepare_db):
    # Default of the descriptor applies while the user hasn't set anything
    assert TokenFilter(lists=None)._dust_threshold == Decimal('1')

    JalSettings().setValue('TokenDustThreshold', '2.5')
    assert TokenFilter(lists=None)._dust_threshold == Decimal('2.5')

    # An explicit argument still wins over the setting (that is what the tests of TokenFilter rely on)
    assert TokenFilter(lists=None, dust_threshold=Decimal('7'))._dust_threshold == Decimal('7')

    # A broken setting falls back to the built-in default rather than breaking every import
    JalSettings().setValue('TokenDustThreshold', 'not-a-number')
    assert TokenFilter(lists=None)._dust_threshold == Decimal('1')


def test_rebuild_dialog_remembers_range(prepare_db):
    parent = QWidget()

    # 'Since last actual' is the choice a database without the setting opens with
    dialog = RebuildDialog(parent, frontier=0)
    assert dialog.ui.LastRadioButton.isChecked()

    # Only an accepted dialog stores the choice - a cancelled one leaves the previous one in place
    dialog.ui.AllRadioButton.setChecked(True)
    dialog.reject()
    assert JalSettings().getStr(RebuildDialog.SETTINGS_KEY) == ''

    dialog.accept()
    assert JalSettings().getInt(RebuildDialog.SETTINGS_KEY) == RebuildDialog.RANGE_ALL

    reopened = RebuildDialog(parent, frontier=0)
    assert reopened.ui.AllRadioButton.isChecked()

    reopened.ui.DateRadionButton.setChecked(True)
    reopened.accept()
    assert JalSettings().getInt(RebuildDialog.SETTINGS_KEY) == RebuildDialog.RANGE_DATE
    assert RebuildDialog(parent, frontier=0).ui.DateRadionButton.isChecked()

    # A value that names no option falls back to the default instead of opening with nothing selected
    JalSettings().setValue(RebuildDialog.SETTINGS_KEY, 42)
    assert RebuildDialog(parent, frontier=0).ui.LastRadioButton.isChecked()

    parent.deleteLater()
