from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QDialogButtonBox

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import dt2t
from jal.constants import PredefinedCategory, PredefinedAccountType
from jal.db.account import JalAccountCreator
from jal.db.category import JalCategory
from jal.db.merchant_memory import JalMerchantMemory, merchant_key
from jal.db.operations import LedgerTransaction
from jal.db.peer import JalPeer
from jal.widgets.card_import_dialog import CardImportDialog, CardOperationsModel

EUR = 3
FEES, TAXES = PredefinedCategory.Fees, PredefinedCategory.Taxes
PEER, CATEGORY, IMPORT = CardOperationsModel.PEER, CardOperationsModel.CATEGORY, CardOperationsModel.IMPORT
LEDGER, STATEMENT = JalMerchantMemory.LEDGER, JalMerchantMemory.STATEMENT


def _account() -> int:
    return JalAccountCreator(currency_id=EUR, number='CARD', name='Card', account_type=PredefinedAccountType.Card).commit().id()


def _peer(name: str) -> int:
    return JalPeer(data={'name': name}, search=True, create=True).id()


# Stores a purchase with a line of 1.00 per category and returns its id
def _purchase(account_id: int, timestamp: int, peer: str, categories: list, note: str = None) -> int:
    data = {"timestamp": timestamp, "account_id": account_id, "peer_id": _peer(peer),
            "lines": [{"category_id": x, "amount": Decimal('-1')} for x in categories]}
    if note is not None:
        data["note"] = note
    return LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, data).oid()


def _row(merchant: str, transfer: bool = False) -> dict:
    row = {'id': 1, 'timestamp': dt2t(2604011200), 'amount': Decimal('-1'), 'merchant': merchant, 'merchant_category': ''}
    return row | {'transfer': True} if transfer else row


def _match(oid: int, timestamp: int) -> dict:
    return {'oid': oid, 'timestamp': timestamp, 'peer_id': 1, 'peer': '', 'amount': Decimal('-1')}


def _values(model, row: int) -> tuple:
    return tuple(model.data(model.index(row, x)) for x in (PEER, CATEGORY))


def _guessed(model, row: int) -> tuple:
    marks = [model.data(model.index(row, x), Qt.ForegroundRole) is not None for x in (PEER, CATEGORY)]
    assert marks == [model.data(model.index(row, x), Qt.ToolTipRole) is not None for x in (PEER, CATEGORY)]
    return tuple(marks)


# ----------------------------------------------------------------------------------------------------------------------
def test_merchant_key():
    assert merchant_key("Padaria São-João, Lda.") == merchant_key("PADARIA SÃO JOÃO LDA") == "padariasãojoãolda"
    assert merchant_key(" - ") == ''


def test_latest_operation_of_the_merchant_wins(prepare_db):
    account = _account()
    _purchase(account, dt2t(2603020000), "Bakery", [TAXES], "BAKERY, LDA")   # stored first, but it is the later one
    _purchase(account, dt2t(2603010000), "Cafe", [FEES], "Bakery Lda")
    _purchase(account, dt2t(2603030000), "Somebody", [FEES], "")
    _purchase(account, dt2t(2603030000), "Somebody", [FEES])
    memory = JalMerchantMemory()
    assert memory.find("bakery lda") == (_peer("Bakery"), TAXES, LEDGER)
    assert memory.find("BAKERY") == (0, 0, '')           # a similar name isn't the same merchant
    assert memory.find("") == memory.find(" - ") == (0, 0, '')


def test_several_categories_give_the_peer_only(prepare_db):
    account = _account()
    _purchase(account, dt2t(2603010000), "Shop", [FEES, TAXES], "SHOP")
    assert JalMerchantMemory().find("SHOP") == (_peer("Shop"), 0, LEDGER)
    _purchase(account, dt2t(2603020000), "Shop", [FEES, FEES], "SHOP")       # two lines of one category
    _purchase(account, dt2t(2603030000), "Shop", [FEES, TAXES], "SHOP")
    assert JalMerchantMemory().find("SHOP") == (_peer("Shop"), FEES, LEDGER)     # as the same peer had it before
    _purchase(account, dt2t(2603040000), "Other shop", [FEES, TAXES], "SHOP")
    assert JalMerchantMemory().find("SHOP") == (_peer("Other shop"), 0, LEDGER)  # not the category of another peer


def test_paired_operations_teach_over_the_older_notes(prepare_db):
    account = _account()
    _purchase(account, dt2t(2603050000), "Old", [FEES], "SHOP")
    typed = _purchase(account, dt2t(2603010000), "Typed", [TAXES])
    memory = JalMerchantMemory([("SHOP", typed)])
    assert memory.find("Shop") == (_peer("Typed"), TAXES, STATEMENT)
    assert memory.find("Shop", except_oid=typed) == (_peer("Old"), FEES, LEDGER)


def test_memory_follows_replaced_peer_and_category(prepare_db):
    food = JalCategory._exec("INSERT INTO categories (pid, name) VALUES (2, 'Food')", commit=True).lastInsertId()
    _purchase(_account(), dt2t(2603010000), "Old", [food], "SHOP")
    JalPeer(_peer("Old")).replace_with(_peer("New"))
    JalCategory(food).replace_with(FEES)
    assert JalMerchantMemory().find("SHOP") == (_peer("New"), FEES, LEDGER)


# ----------------------------------------------------------------------------------------------------------------------
def test_dialog_opens_with_guesses(prepare_db):
    account = _account()
    _purchase(account, dt2t(2603010000), "Bakery", [FEES], "BAKERY")
    _purchase(account, dt2t(2603010000), "Market", [FEES, TAXES], "MARKET")
    typed = _purchase(account, dt2t(2604011200), "Grocer", [TAXES])
    rows = [_row("Bakery"), _row("GROCER"), _row("GROCER"), _row("MARKET"), _row("BAKERY", transfer=True)]
    parent = QWidget()   # a dialog built without a parent aborts the process from the cyclic collector
    dialog = CardImportDialog(rows, [None, _match(typed, dt2t(2604011200)), None, None, None], parent)
    model, ok = dialog._model, dialog._buttons.button(QDialogButtonBox.Ok)
    assert [_values(model, x) for x in range(5)] == [
        (_peer("Bakery"), FEES), (0, 0), (_peer("Grocer"), TAXES), (_peer("Market"), 0), (0, 0)]
    assert [_guessed(model, x) for x in range(5)] == [
        (True, True), (False, False), (True, True), (True, False), (False, False)]
    assert not ok.isEnabled()                    # the category of MARKET is still to be given
    model.setData(model.index(3, CATEGORY), FEES)
    assert ok.isEnabled()                        # guesses are enough
    assert dialog.decisions()[0] == {'import': True, 'peer': _peer("Bakery"), 'category': FEES, 'description': "Bakery"}
    # A pairing the user rejects isn't what the peer is guessed by
    model.setData(model.index(1, IMPORT), Qt.Checked, Qt.CheckStateRole)
    assert not ok.isEnabled()
    dialog.close()
    parent.close()


def test_value_given_by_the_user_goes_to_the_same_merchant(prepare_db):
    account = _account()
    _purchase(account, dt2t(2603010000), "Bakery", [FEES], "BAKERY")
    rows = [_row("BAKERY"), _row("Bakery"), _row("NEW"), _row("New."), _row("NEW", transfer=True), _row(""), _row("")]
    model = CardOperationsModel(rows, [None] * len(rows))
    cafe, shop = _peer("Cafe"), _peer("Shop")

    model.setData(model.index(1, PEER), cafe)
    assert _values(model, 1) == (cafe, FEES) and _guessed(model, 1) == (False, True)
    assert _values(model, 0) == (cafe, FEES) and _guessed(model, 0) == (True, True)     # a guess gives way
    model.setData(model.index(0, PEER), shop)
    assert _values(model, 0)[0] == shop and _values(model, 1)[0] == cafe                # a typed value doesn't

    model.setData(model.index(2, CATEGORY), TAXES)
    assert _values(model, 3) == (0, TAXES) and _guessed(model, 3) == (False, True)
    assert _values(model, 4) == (0, 0)                    # a transfer takes no category
    model.setData(model.index(2, CATEGORY), None)         # clearing a value clears nothing elsewhere
    assert _values(model, 2) == (0, 0) and _values(model, 3) == (0, TAXES)

    model.setData(model.index(5, PEER), shop)             # rows without a merchant have nothing in common
    assert _values(model, 6) == (0, 0)
