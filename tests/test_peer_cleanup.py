import base64
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QDate, QItemSelectionModel, QModelIndex, QTimer
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QTreeView

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import create_actions, d2t
from jal.constants import PredefinedCategory
from jal.db.account import JalAccountCreator
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.peer import JalPeer
from jal.db.settings import JalSettings
from jal.widgets import reference_dialogs
from jal.widgets.helpers import date_column_width
from jal.widgets.main_window import MainWindow
from jal.widgets.reference_dialogs import PeerListDialog, CategoryListDialog, TagsListDialog


def _peer(name, group=0) -> int:
    return JalPeer(data={'name': name, 'parent': group}, create=True).id()


# Cinemas: Odeon (1 old operation), Rex (2 old), Lux (1 recent), Roxy (4 old), Never (none); Banks: Bank (has an account)
@pytest.fixture
def peers(prepare_db):
    ids = {'Cinemas': _peer('Cinemas'), 'Banks': _peer('Banks'), 'Alone': _peer('Alone')}
    ids.update({x: _peer(x, ids['Cinemas']) for x in ('Odeon', 'Rex', 'Lux', 'Roxy', 'Never')})
    ids['Bank'] = _peer('Bank', ids['Banks'])
    account = JalAccountCreator(currency_id=2, number='1', name='Card', organization=ids['Bank']).commit().id()
    days = [('Cinemas', 200101), ('Odeon', 200102), ('Rex', 200103), ('Rex', 200104), ('Lux', 260105), ('Alone', 200106)]
    days += [('Roxy', x) for x in (200107, 200108, 200109, 200110)]
    create_actions([(d2t(day), account, ids[name], [(PredefinedCategory.Fees, -1.0)]) for name, day in days])
    JalDB._exec("UPDATE actions SET note='with Ann' WHERE timestamp=:day", [(":day", d2t(200104))], commit=True)
    Ledger().rebuild(from_timestamp=0)
    return ids


@pytest.fixture
def window(peers):
    main_window = MainWindow(None)
    yield main_window
    main_window.close()
    main_window.deleteLater()


@pytest.fixture
def dialog(window):
    peers_list = PeerListDialog(window)
    peers_list.ui.RareSince.setDate(QDate(2024, 1, 1))
    peers_list.show()
    yield peers_list
    peers_list.close()


def _answer(monkeypatch, reply) -> list:
    asked = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: asked.append(args[-3]) or reply)
    return asked


def _shown(dialog, field='name') -> list:
    column = dialog.model.fieldIndex(field)
    return [dialog.model.index(x, column, QModelIndex()).data() for x in range(dialog.model.rowCount(QModelIndex()))]


def _select(dialog, *ids):
    selection = dialog.ui.TreeView.selectionModel()
    selection.clearSelection()
    for x in ids:
        selection.select(dialog.model.locateItem(x), QItemSelectionModel.Select | QItemSelectionModel.Rows)


def _notes(peer_id) -> list:
    return JalDB._read_to_list("SELECT COALESCE(note, '') FROM actions WHERE peer_id=:id ORDER BY timestamp", [(":id", peer_id)])


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("dialog_class", [PeerListDialog, CategoryListDialog, TagsListDialog])
def test_lists_of_the_data_menu_offer_a_replacement(window, dialog_class):
    seen = []

    def look():
        dialog = QApplication.activeModalWidget()
        menu = QMenu(dialog)
        if dialog.custom_context_menu:
            dialog.customizeContextMenu(menu, dialog.model.index(1, 0, QModelIndex()))
        seen.extend(x.text() for x in menu.actions())
        dialog.close()
    QTimer.singleShot(0, look)
    window.onDataDialog(dialog_class)
    assert "Replace with..." in seen


def test_rarely_used_peers(peers):
    def names(count, since):
        return {JalPeer(x).name() for x in JalPeer.rarely_used(count, since)}
    assert names(3, d2t(240101)) == {'Odeon', 'Rex', 'Alone', 'Never'}   # no groups, no bank, no 'None'
    assert names(1, d2t(240101)) == {'Odeon', 'Alone', 'Never'}
    assert names(4, d2t(270101)) == {'Odeon', 'Rex', 'Lux', 'Roxy', 'Alone', 'Never'}
    assert names(0, d2t(240101)) == {'Never'}
    assert names(3, d2t(200103)) == {'Odeon', 'Never'}


def test_the_filter_lists_rarely_used_peers_by_group(dialog, peers):
    group = dialog.model.fieldIndex('group')
    assert dialog.ui.TreeView.isColumnHidden(group)
    dialog.ui.RareCheck.setChecked(True)
    assert _shown(dialog) == ['Alone', 'Never', 'Odeon', 'Rex']
    assert _shown(dialog, 'group') == ['', 'Cinemas', 'Cinemas', 'Cinemas']
    assert _shown(dialog, 'actions_count') == [1, 0, 1, 2]
    assert _shown(dialog, 'last_used') == [d2t(200106), 0, d2t(200102), d2t(200104)]
    assert not dialog.ui.TreeView.isColumnHidden(group)
    dialog.ui.RareCount.setValue(1)
    assert _shown(dialog) == ['Alone', 'Never', 'Odeon']
    dialog.ui.SearchString.setText('ode')
    assert _shown(dialog) == ['Odeon']
    dialog.ui.SearchString.setText('')
    dialog.ui.RareCheck.setChecked(False)
    assert 'Cinemas' in _shown(dialog) and dialog.ui.TreeView.isColumnHidden(group)


def test_merge_into_group(dialog, peers, monkeypatch):
    dialog.ui.RareCheck.setChecked(True)
    dialog.ui.TreeView.selectAll()
    asked = _answer(monkeypatch, QMessageBox.Yes)
    dialog.mergeIntoGroups()
    assert "groups: 3, their operations: 3." in asked[0] and "stay as they are: 1 " in asked[0]   # 'Alone' has no group
    assert _shown(dialog) == ['Alone'] and dialog.isVisible()
    assert all(JalPeer(peers[x]).name() is None for x in ('Odeon', 'Rex', 'Never'))
    assert _notes(peers['Cinemas']) == ['', 'Odeon', 'Rex', 'with Ann (Rex)']
    dialog.ui.RareCheck.setChecked(False)
    row = dialog.model.locateItem(peers['Cinemas'])   # the ledger isn't rebuilt yet
    assert row.siblingAtColumn(dialog.model.fieldIndex('actions_count')).data() == 4
    assert row.siblingAtColumn(dialog.model.fieldIndex('last_used')).data() == d2t(200104)
    Ledger().rebuild()
    assert JalPeer.usage()[peers['Cinemas']] == (4, d2t(200104))


def test_a_declined_merge_changes_nothing(dialog, peers, monkeypatch):
    before = JalDB.total_changes()
    _select(dialog, peers['Odeon'])
    _answer(monkeypatch, QMessageBox.No)
    dialog.mergeIntoGroups()
    assert JalDB.total_changes() == before


def test_groups_and_banks_are_not_merged(dialog, peers, monkeypatch):
    for name in ('Cinemas', 'Bank', 'Alone'):
        assert JalPeer(peers[name]).group_to_merge_into() == 0
    assert JalPeer(1).group_to_merge_into() == 0
    before = JalDB.total_changes()
    asked = _answer(monkeypatch, QMessageBox.Yes)
    _select(dialog, peers['Cinemas'], peers['Bank'])
    dialog.mergeIntoGroups()
    assert asked == [] and JalDB.total_changes() == before


# Nothing is merged if one of the peers fails
def test_a_failed_merge_is_rolled_back(peers, monkeypatch):
    replace = JalPeer.replace_with

    def fail_on_rex(self, new_id, old_name=''):
        if self.id() == peers['Rex']:
            raise RuntimeError
        replace(self, new_id, old_name)
    monkeypatch.setattr(JalPeer, 'replace_with', fail_on_rex)
    with pytest.raises(RuntimeError):
        JalPeer.merge_into_groups({peers['Odeon']: peers['Cinemas'], peers['Rex']: peers['Cinemas']})
    assert JalPeer(peers['Odeon']).name() == 'Odeon' and _notes(peers['Odeon']) == ['']
    assert not JalDB.in_transaction()


def test_merge_waits_for_unsaved_changes(dialog, peers, monkeypatch):
    asked = _answer(monkeypatch, QMessageBox.Yes)
    assert dialog.model.setData(dialog.model.locateItem(peers['Lux']), 'Luxor')
    _select(dialog, peers['Odeon'])
    dialog.mergeIntoGroups()
    assert len(asked) == 1 and JalPeer(peers['Odeon']).name() == 'Odeon'
    dialog.onRevert()


# The list stays open after a replacement, with the same groups open
@pytest.mark.parametrize("dialog_class", [PeerListDialog, CategoryListDialog, TagsListDialog])
def test_replacement_keeps_the_list_open(window, peers, monkeypatch, dialog_class):
    if dialog_class == PeerListDialog:
        group, old, new = peers['Cinemas'], peers['Odeon'], peers['Rex']
    else:
        table, name = ("categories", "name") if dialog_class == CategoryListDialog else ("tags", "tag")
        add = lambda x, pid: JalDB._exec(f"INSERT INTO {table} (pid, {name}) VALUES (:pid, :name)",
                                         [(":pid", pid), (":name", x)], commit=True).lastInsertId()
        group = add('Group', 0)
        old, new = add('Old', group), add('New', group)

    class Picked:
        selected_id = new
        def __init__(self, *args): pass
        def exec(self): return QDialog.Accepted
    monkeypatch.setattr(reference_dialogs, 'SelectReferenceDialog', Picked)
    _answer(monkeypatch, QMessageBox.Yes)
    dialog = dialog_class(window)
    dialog.show()
    dialog.ui.TreeView.expand(dialog.model.locateItem(group))
    dialog.customizeContextMenu(QMenu(dialog), dialog.model.locateItem(old))
    dialog.actionReplace.trigger()
    assert dialog.isVisible() and not dialog.model.locateItem(old).isValid()
    assert dialog.ui.TreeView.isExpanded(dialog.model.locateItem(group))
    dialog.close()


# The two new columns are at the end, so a layout saved without them still fits
def test_an_old_layout_is_restored(window, peers):
    old = QTreeView(window)
    old.setModel(QStandardItemModel(0, 3, old))
    old.setColumnWidth(1, 77)
    title = "Peers"
    JalSettings().setValue('DlgViewState_' + title, base64.encodebytes(old.header().saveState().data()).decode('utf-8'))
    dialog = PeerListDialog(window)
    dialog.show()
    view, model = dialog.ui.TreeView, dialog.model
    assert dialog.windowTitle() == title and view.columnWidth(1) == 77
    assert not view.isColumnHidden(model.fieldIndex('last_used')) and view.isColumnHidden(model.fieldIndex('group'))
    assert view.columnWidth(model.fieldIndex('last_used')) >= date_column_width(view, time=False)
    dialog.close()


def test_calculated_columns_are_not_edited(dialog):
    row = dialog.model.index(1, 0, QModelIndex())
    editable = [bool(dialog.model.flags(row.siblingAtColumn(x)) & Qt.ItemIsEditable) for x in range(5)]
    assert editable == [True, True, False, False, False]


# The list of a filter is kept in memory, so it has to notice edits, reverts and changes made elsewhere
def test_a_filtered_list_follows_changes(dialog, peers):
    dialog.ui.SearchString.setText('o')
    assert _shown(dialog) == ['Alone', 'None', 'Odeon', 'Roxy']
    dialog.model.setData(dialog.model.locateItem(peers['Alone']), 'Zoo')
    assert _shown(dialog) == ['None', 'Odeon', 'Roxy', 'Zoo']
    dialog.onRevert()
    assert _shown(dialog) == ['Alone', 'None', 'Odeon', 'Roxy']
    JalPeer(peers['Odeon']).replace_with(peers['Rex'])
    assert _shown(dialog) == ['Alone', 'None', 'Roxy']
