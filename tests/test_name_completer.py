import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import create_actions, create_stocks, d2t
from jal.constants import PredefinedCategory
from jal.models.asset_models import SymbolsListModel
from jal.models.common_models import PeerTreeModel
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


# A name added, renamed or merged while the field is on screen
def test_the_names_follow_the_database(peers):
    completer = PeerTreeModel()._completer
    assert _found(completer, 'florist') == []
    florist = JalPeer(data={'name': 'The Florist', 'parent': 0}, create=True)
    assert _found(completer, 'florist') == ['The Florist']
    florist.replace_with(1)
    assert _found(completer, 'florist') == []


# The first text is typed long after the field was made
def test_a_change_before_the_first_text_is_noticed(peers):
    completer = PeerTreeModel()._completer
    JalPeer(data={'name': 'The Florist', 'parent': 0}, create=True)
    assert _found(completer, 'florist') == ['The Florist']


# Used peers go first, the latest of them at the top, but still after the names that start with the text
def test_recently_used_peers_go_first(peers):
    ids = {name: JalPeer(data={'name': name}, search=True).id() for name in NAMES}
    completer = PeerTreeModel()._completer
    assert _found(completer, 'market') == ['market hall', 'Marketing Ltd', 'Super Market', 'Zoo Market']

    def spend(day, name):
        create_actions([(d2t(day), 1, ids[name], [(PredefinedCategory.Fees, -1.0)])])
    spend(260101, 'Zoo Market')
    assert _found(completer, 'market') == ['market hall', 'Marketing Ltd', 'Zoo Market', 'Super Market']
    spend(250101, 'market hall')
    spend(260102, 'Marketing Ltd')
    assert _found(completer, 'market') == ['Marketing Ltd', 'market hall', 'Zoo Market', 'Super Market']
