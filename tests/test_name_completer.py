import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import create_stocks
from jal.db.asset_models import SymbolsListModel
from jal.db.common_models import PeerTreeModel
from jal.db.db import JalDB
from jal.db.peer import JalPeer
from jal.widgets.reference_dialogs import PeerListDialog
from jal.widgets.reference_selector import ReferenceSelectorWidget

NAMES = ['Super Market', 'Zoo Market', 'market hall', 'Marketing Ltd', 'Bakery', 'Пятёрочка', 'Кафе ПЯТНИЦА']


@pytest.fixture
def peers(prepare_db_fifo):
    for name in NAMES:
        JalPeer(data={'name': name, 'parent': 0}, create=True)


def _found(completer, text) -> list:
    completer.setCompletionPrefix(text)
    model = completer.completionModel()
    return [model.index(row, completer.completionColumn()).data() for row in range(model.rowCount())]


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('text, expected', [
    ('market', ['market hall', 'Marketing Ltd', 'Super Market', 'Zoo Market']),
    ('MARKET', ['market hall', 'Marketing Ltd', 'Super Market', 'Zoo Market']),
    ('er m', ['Super Market']),
    ('пят', ['Пятёрочка', 'Кафе ПЯТНИЦА']),
    ('nothing like it', [])
])
def test_a_name_is_found_by_any_part(peers, text, expected):
    assert _found(PeerTreeModel()._completer, text) == expected


# The order follows the text while it is being typed and erased
def test_the_order_follows_the_text(peers):
    completer = PeerTreeModel()._completer
    assert _found(completer, 'ma')[0] == 'market hall'
    assert _found(completer, 'zoo') == ['Zoo Market']
    assert _found(completer, 'market')[0] == 'market hall'


def test_a_symbol_is_found_by_any_part(prepare_db_fifo):
    create_stocks([('XUSDG', ''), ('USDG', ''), ('aEthUSDG', '')], currency_id=2)
    assert _found(SymbolsListModel()._completer, 'usdg') == ['USDG', 'aEthUSDG', 'XUSDG']


# An SQL model loads 256 rows at first
def test_a_long_list_is_searched_to_its_end(prepare_db_fifo):
    for i in range(600):
        JalDB._exec("INSERT INTO agents(pid, name) VALUES(0, :name)", [(":name", f"Shop {i:04d}")])
    assert _found(PeerTreeModel()._completer, '0599') == ['Shop 0599']


# The picked row is a row of the ordered list, so the id has to be the one of the shown name
def test_the_picked_name_is_the_selected_one(peers):
    window = QWidget()
    selector = ReferenceSelectorWidget(window)
    selector.setup_selector(PeerTreeModel, PeerListDialog, window)
    window.show()
    selector.name.setFocus()
    QTest.keyClicks(selector.name, 'market')
    popup = selector.name.completer().popup()
    assert popup.isVisible()
    for _ in range(3):
        QTest.keyClick(popup, Qt.Key_Down)
    QTest.keyClick(popup, Qt.Key_Return)
    QApplication.processEvents()
    assert JalPeer(selector.selected_id).name() == 'Super Market'
    assert selector.name.text() == 'Super Market'
    window.close()


# A name added while the field is on screen is offered after the list is read again
def test_a_new_name_is_offered_after_a_refresh(peers):
    model = PeerTreeModel()
    assert _found(model._completer, 'florist') == []
    JalPeer(data={'name': 'The Florist', 'parent': 0}, create=True)
    model.completion_model.select()
    assert _found(model._completer, 'florist') == ['The Florist']
