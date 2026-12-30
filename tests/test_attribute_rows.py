import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtSql import QSqlTableModel
from PySide6.QtWidgets import QWidget, QStyleOptionViewItem, QComboBox

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import AssetData, AccountData, AssetLocation, PredefinedAccountType, YesNo
from jal.db.account import JalAccountCreator
from jal.models.asset_models import AssetDataModel
from jal.models.common_models import AccountDataModel
from jal.widgets.symbol_dialog import AssetAttributeDelegate
from jal.widgets.account_dialog import AccountAttributeDelegate

EUR = 3


def _asset_data_model(asset_id=EUR) -> AssetDataModel:
    model = AssetDataModel()
    model.setEditStrategy(QSqlTableModel.OnFieldChange)
    model.filterBy("asset_id", asset_id)
    return model


# What the dialogs' "+" button does: the row is written at once and the grid re-read
def _add(model):
    model.addElement(model.index(0, 0))
    assert model.submitAll()
    model.select()


def _value(model, row=0):
    return model.data(model.index(row, model.fieldIndex("value")), Qt.EditRole)


# "+" gives the first type the asset doesn't have yet; its value stays empty and OK reports it by name
def test_new_row_is_empty_until_filled(prepare_db):
    model = _asset_data_model()
    _add(model)
    assert model.data(model.index(0, model.fieldIndex("datatype")), Qt.EditRole) == AssetData.ExpiryDate
    assert _value(model) == ''
    assert model.empty_attributes() == [AssetData().get_name(AssetData.ExpiryDate)]
    model.setData(model.index(0, model.fieldIndex("value")), '1767225600')
    assert model.empty_attributes() == []


# A yes/no attribute starts as "No", so it never counts as empty
def test_yes_no_row_starts_as_no(prepare_db):
    model = _asset_data_model()
    for _ in range(4):   # expiry, principal, CoinGecko id, then rebasing
        _add(model)
    rows = {model.data(model.index(row, model.fieldIndex("datatype")), Qt.EditRole): row
            for row in range(model.rowCount())}
    assert _value(model, rows[AssetData.Rebasing]) == '0'
    assert model.initial_value(AssetData.Rebasing) == '0'
    assert model.initial_value(AssetData.Decimals) == ''


def test_yes_no_is_shown_as_words(prepare_db):
    model = AssetDataModel()
    assert model._format_value(AssetData.Rebasing, '1') == YesNo().get_name(YesNo.Yes)
    assert model._format_value(AssetData.Rebasing, '0') == YesNo().get_name(YesNo.No)


# The yes/no editor is a drop-down that writes 0 or 1
def test_yes_no_is_picked_from_a_list(prepare_db):
    parent = QWidget()
    model = QStandardItemModel(1, 2, parent)
    model.setData(model.index(0, 0), AssetData.Rebasing)
    model.setData(model.index(0, 1), '1')
    delegate = AssetAttributeDelegate(0, 1, None, None, parent=parent)
    index = model.index(0, 1)

    editor = delegate.createEditor(parent, QStyleOptionViewItem(), index)
    assert isinstance(editor, QComboBox) and editor.count() == 2
    delegate.setEditorData(editor, index)
    assert editor.currentData() == YesNo.Yes

    editor.setCurrentIndex(editor.findData(YesNo.No))
    delegate.setModelData(editor, model, index)
    assert model.data(index) == '0'


# Changing a row's type to yes/no sets "No", to any other type clears the value
def test_type_change_sets_the_initial_value(prepare_db):
    parent = QWidget()
    model = _asset_data_model()
    _add(model)
    model.setData(model.index(0, model.fieldIndex("value")), '1767225600')
    delegate = AssetAttributeDelegate(model.fieldIndex("datatype"), model.fieldIndex("value"), None, None,
                                      parent=parent)
    type_index = model.index(0, model.fieldIndex("datatype"))
    editor = delegate.createEditor(parent, QStyleOptionViewItem(), type_index)

    editor.setCurrentIndex(editor.findData(AssetData.Rebasing))
    delegate.setModelData(editor, model, type_index)
    assert _value(model) == '0'
    editor.setCurrentIndex(editor.findData(AssetData.CoinGeckoId))
    delegate.setModelData(editor, model, type_index)
    assert _value(model) == ''


# Attributes the application keeps itself are never reported as empty
def test_internal_attributes_are_not_reported(prepare_db):
    acc = JalAccountCreator(currency_id=2, number='', account_type=PredefinedAccountType.Cash).commit()
    model = AccountDataModel()
    model.setEditStrategy(QSqlTableModel.OnFieldChange)
    model.filterBy("account_id", acc.id())
    _add(model)
    model.setData(model.index(0, model.fieldIndex("datatype")), AccountData.SyncCursor)
    assert model.empty_attributes() == []
    model.setData(model.index(0, model.fieldIndex("datatype")), AccountData.Number)
    assert model.empty_attributes() == [AccountData().get_name(AccountData.Number)]


def _account_data_model():
    acc = JalAccountCreator(currency_id=2, number='', account_type=PredefinedAccountType.Cash).commit()
    model = AccountDataModel()
    model.setEditStrategy(QSqlTableModel.OnFieldChange)
    model.filterBy("account_id", acc.id())
    _add(model)
    return model


# The shared display names the attribute and formats an account's own type; the icon still reads the raw values
def test_account_chain_is_shown_with_name_and_icon(prepare_db):
    model = _account_data_model()
    model.setData(model.index(0, model.fieldIndex("datatype")), AccountData.Chain)
    model.setData(model.index(0, model.fieldIndex("value")), str(AssetLocation.ETH_BLOCKCHAIN))
    value = model.index(0, model.fieldIndex("value"))
    assert model.data(model.index(0, model.fieldIndex("datatype"))) == AccountData().get_name(AccountData.Chain)
    assert model.data(value) == AssetLocation().get_name(AssetLocation.ETH_BLOCKCHAIN)
    assert model.data(value, Qt.EditRole) == str(AssetLocation.ETH_BLOCKCHAIN)
    assert model.data(value, Qt.DecorationRole) is not None


def test_account_chain_is_picked_from_a_list(prepare_db):
    parent = QWidget()
    model = _account_data_model()
    model.setData(model.index(0, model.fieldIndex("datatype")), AccountData.Chain)
    model.setData(model.index(0, model.fieldIndex("value")), str(AssetLocation.ETH_BLOCKCHAIN))
    delegate = AccountAttributeDelegate(model.fieldIndex("datatype"), model.fieldIndex("value"), None, None,
                                        parent=parent)
    index = model.index(0, model.fieldIndex("value"))
    editor = delegate.createEditor(parent, QStyleOptionViewItem(), index)
    delegate.setEditorData(editor, index)
    assert editor.currentData() == AssetLocation.ETH_BLOCKCHAIN
    other = AssetLocation.BLOCKCHAINS[-1]
    editor.setCurrentIndex(editor.findData(other))
    delegate.setModelData(editor, model, index)
    assert model.data(index, Qt.EditRole) == str(other)


# A row the application maintains has no editor in either column
def test_internal_row_is_read_only(prepare_db):
    parent = QWidget()
    model = _account_data_model()
    model.setData(model.index(0, model.fieldIndex("datatype")), AccountData.SyncCursor)
    delegate = AccountAttributeDelegate(model.fieldIndex("datatype"), model.fieldIndex("value"), None, None,
                                        parent=parent)
    for column in ("datatype", "value"):
        assert delegate.createEditor(parent, QStyleOptionViewItem(), model.index(0, model.fieldIndex(column))) is None
