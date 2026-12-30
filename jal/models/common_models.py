from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtSql import QSqlRelation
from PySide6.QtWidgets import QMessageBox
from jal.constants import CmColumn, CmWidth, CmDelegate, CmReference, IconOwner, PredefinedAccountType, \
    PredefinedAgents, AccountStatus, AccountData, AssetLocation, ImportIdentity
from jal.db.category import JalCategory
from jal.widgets.element_icons import ElementIcons
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.country import JalCountry
from jal.models.common_models_abstract import AbstractReferenceListModel, AttributeListModel, SqlTreeModel
from jal.db.peer import JalPeer
from jal.db.residence import JalResidence
from jal.db.tag import JalTag
from jal.db.token_blacklist import JalTokenBlacklist
from jal.widgets.icons import JalIcon, chain_icon


# ----------------------------------------------------------------------------------------------------------------------
# The glyph that says what kind of account this row is. A WALLET is marked by its blockchain rather than by the
# generic wallet glyph - 'Ethereum' or 'Solana' is what the user knows the account as, and every chain already
# ships a picture. It is the account that is asked and not its type, because a group row of the balances tree
# stands for the type itself and keeps its own glyph.
def account_mark(account: JalAccount) -> QIcon:
    if account.account_type() == PredefinedAccountType.Wallet:
        icon = chain_icon(account.chain())
        if not icon.isNull():
            return icon
    return JalIcon[account.type_icon()]


# What marks an account ROW - a row that says WHICH account this is, as opposed to a column or a group row that says
# what kind it is. Its own icon if it has one; the blockchain it sits on if it is a wallet that has none, because a
# chain is the nearest thing to an identity such an account has; and otherwise the empty space of an icon (or
# nothing, if the user turned that off). Never the glyph of its TYPE: in every place this is used the type is
# already said - by the group row above it, or by the type column beside it.
def account_row_icon(account: JalAccount) -> QIcon:
    size = ElementIcons.grid_size()
    icon = ElementIcons.icon(IconOwner.Account, account.id(), size)
    if not icon.isNull():
        return icon
    chain = chain_icon(account.chain())    # any account that states a chain, which is a wallet or a staking box
    if not chain.isNull():
        return chain
    return ElementIcons.spacer(size)


# The mark of the group an account was put into by its tag, drawn BEFORE the icon that says which account it is -
# the two answer different questions and a row may need both. A null icon where there is nothing to draw, and that
# is deliberately not a spacer: an untagged row gives the space back to its name instead of holding a column of
# blanks for the few accounts that are tagged (unlike the identity icon, which lines a whole list up).
def account_tag_icon(tag_id: int) -> QIcon:
    return ElementIcons.icon(IconOwner.Tag, tag_id, ElementIcons.grid_size()) if tag_id else QIcon()


# ----------------------------------------------------------------------------------------------------------------------
# Every account picker in the application is built on this model, so hiding an account type here hides it everywhere
# at once (see PredefinedAccountType._HIDDEN). 'account_type' narrows the list and its completer to that one type,
# hidden or not - the way a deposit or staking box is picked.
class AccountListModel(AbstractReferenceListModel):
    def __init__(self, parent=None, account_type: int = None):
        hidden = ','.join(str(int(x)) for x in PredefinedAccountType.hidden_types())
        # Assigned before the base constructor runs, because that one selects the table straight away
        if account_type is None:
            self._baseline_filter = f"accounts.account_type NOT IN ({hidden})"
        else:
            self._baseline_filter = f"accounts.account_type={int(account_type)}"
        columns = [
            CmColumn("id", '', hide=True),
            CmColumn("name", self.tr("Name"), width=CmWidth.WIDTH_STRETCH, sort=True, icon=True),
            CmColumn("currency_id", self.tr("Currency"), delegate_type=CmDelegate.LOOKUP),
            CmColumn("status", self.tr("Status"), width=100, delegate_type=CmDelegate.CONSTANT, delegate_details=AccountStatus),
            CmColumn("investing", self.tr("Invest."), width=64, delegate_type=CmDelegate.BOOL),
            CmColumn("reconciled_on", self.tr("Reconciled @"), width=CmWidth.WIDTH_DATETIME, delegate_type=CmDelegate.TIMESTAMP),
            CmColumn("organization_id", self.tr("Bank/Broker"), delegate_type=CmDelegate.REFERENCE, delegate_details=CmReference.PEER),
            CmColumn("account_type", self.tr("Type"), group=True, delegate_type=CmDelegate.CONSTANT, delegate_details=PredefinedAccountType)
        ]
        super().__init__("accounts", columns, parent)
        self.set_default_values({'status': AccountStatus.Active, 'reconciled_on': 0,
                                 'account_type': PredefinedAccountType.Cash})
        self.setRelation(self.fieldIndex("currency_id"), QSqlRelation("currencies", "id", "symbol"))
        self.setFilter('')   # applies the baseline filter above (setFilter() re-selects the model)
        self.completion_model.setFilter(self._baseline_filter)

    # The baseline filter is AND-ed into whatever the caller asks for, so no caller can accidentally show an account
    # of a hidden type by setting a filter of its own.
    def setFilter(self, filter_text):
        if self._baseline_filter:
            filter_text = f"({filter_text}) AND {self._baseline_filter}" if filter_text else self._baseline_filter
        super().setFilter(filter_text)

    # Accounts are edited via the modal AccountDialog, not in-line - the grid is display/selection only. Marking the
    # cells non-editable makes every delegate (including BoolDelegate's click-to-toggle) honor that automatically.
    def flags(self, index):
        return super().flags(index) & ~Qt.ItemIsEditable

    def data(self, index, role=Qt.DisplayRole):   # Display the mark of the account kind as decoration role
        if not index.isValid():
            return None
        if role == Qt.DecorationRole and index.column() == self.fieldIndex('account_type'):
            return account_mark(JalAccount(self.getId(index)))
        return super().data(index, role)

    # The name column says which account this is, so a wallet with no icon of its own falls back to its chain
    # (see account_row_icon) instead of the blank the model base would give it.
    def icon_decoration(self, index):
        if self._icon_field is None or index.column() != self.fieldIndex(self._icon_field):
            return None
        return account_row_icon(JalAccount(self.getId(index)))

    def removeElement(self, index) -> bool:
        account = JalAccount(self.getId(index))
        shared, fees = account.shared_operations_count(), account.fees_for_others_count()
        question = self.tr("Account '{}' will be deleted together with all its operations (total: {}).").format(
            account.name(), account.operations_count())
        if shared:
            question += "\n" + self.tr("Transfers and exchanges that other accounts lose too: {}").format(shared)
        if fees:
            question += "\n" + self.tr("Operations of other accounts that lose a fee: {}").format(fees)
        question += "\n\n" + self.tr("Do you want to delete the account anyway?")
        reply = QMessageBox().warning(None, self.tr("Warning"), question, QMessageBox.Yes, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return False
        return super().removeElement(index)


# ----------------------------------------------------------------------------------------------------------------------
# Single-record model of the 'accounts' table, used by AccountDialog via a QDataWidgetMapper to edit one account.
# The column list must enumerate every 'accounts' field in physical table order, because the mapper addresses model
# sections by index (fieldIndex() returns the position within this list). No relations are set here so that the mapped
# lookup fields (currency_id, organization_id) expose their raw ids to the editors mapped onto them.
class AccountRecordModel(AbstractReferenceListModel):
    def __init__(self, parent=None):
        columns = [
            CmColumn("id", '', hide=True),
            CmColumn("name", self.tr("Name"), default=True, width=CmWidth.WIDTH_STRETCH),
            CmColumn("currency_id", self.tr("Currency")),
            CmColumn("status", self.tr("Status")),
            CmColumn("investing", self.tr("Investing")),
            CmColumn("reconciled_on", self.tr("Reconciled @")),
            CmColumn("organization_id", self.tr("Bank/Broker")),
            CmColumn("account_type", self.tr("Type"))
        ]
        super().__init__("accounts", columns, parent)
        self.set_default_values({'name': '', 'currency_id': JalAsset.get_base_currency(),
                                 'status': AccountStatus.Active, 'investing': 0, 'reconciled_on': 0,
                                 'organization_id': PredefinedAgents.Empty,
                                 'account_type': PredefinedAccountType.Cash})


# ----------------------------------------------------------------------------------------------------------------------
# Editable model of the 'account_data' table - the flexible set of per-account attributes (number/credit/country/
# precision etc). Bind it to a particular account with filterBy("account_id", account_id).
class AccountDataModel(AttributeListModel):
    def __init__(self, parent=None):
        columns = [
            CmColumn("id", '', hide=True),
            CmColumn("account_id", '', hide=True),
            CmColumn("datatype", self.tr("Attribute"), default=True),
            CmColumn("value", self.tr("Value"), width=CmWidth.WIDTH_STRETCH)
        ]
        super().__init__("account_data", columns, parent)
        self._types = AccountData()
        self.set_default_values({'value': ''})

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.DecorationRole and index.isValid() and index.column() == self.fieldIndex("value"):
            datatype = super().data(index.sibling(index.row(), self.fieldIndex("datatype")), Qt.EditRole)
            # The two attributes that name something with a picture of its own - chain and tag
            if datatype == AccountData.Chain:
                try:
                    return chain_icon(int(super().data(index, Qt.EditRole)))
                except (TypeError, ValueError):
                    return None
            if datatype == AccountData.Tag:
                try:
                    return ElementIcons.icon(IconOwner.Tag, int(super().data(index, Qt.EditRole)), ElementIcons.grid_size())
                except (TypeError, ValueError):
                    return None
        return super().data(index, role)

    def _format_own(self, datatype_of, value):
        if datatype_of == "country":
            return JalCountry(int(value)).name()
        if datatype_of == "chain":
            return AssetLocation().get_name(int(value))
        if datatype_of == "import_id":
            return ImportIdentity().get_name(int(value))
        return None


# ----------------------------------------------------------------------------------------------------------------------
class PeerTreeModel(SqlTreeModel):
    _last_used = JalPeer.last_used

    def __init__(self, parent=None):
        columns = [
            CmColumn("name", self.tr("Name"), sort=True, width=CmWidth.WIDTH_STRETCH, delegate_type=CmDelegate.GRID),
            CmColumn("location", self.tr("Location"), delegate_type=CmDelegate.GRID),
            CmColumn("actions_count", self.tr("Docs count"), delegate_type=CmDelegate.FLOAT, delegate_details=0),
            CmColumn("last_used", self.tr("Last used"), width=CmWidth.WIDTH_DATE, delegate_type=CmDelegate.DATE),
            CmColumn("group", self.tr("Group"), width=200, delegate_type=CmDelegate.GRID)
        ]
        super().__init__("agents", columns, parent)
        self.set_default_values({"name": self.tr("New peer")})
        self._usage = None            # see JalPeer.usage(), loaded when it is needed first
        self._sort_by_group = False

    def _order_by(self) -> str:
        if self._sort_by_group and self._filter_text:
            return f"ORDER BY (SELECT g.name FROM agents g WHERE g.id=agents.pid), {self._sort_by}"
        return super()._order_by()

    # Orders the flat list of a filter by group
    def set_sort_by_group(self, by_group: bool):
        self._sort_by_group = by_group

    def forget_usage(self):
        self._usage = None

    # Adds the operations of a replaced peer to the new one. The ledger can't tell it until it is rebuilt.
    def move_usage(self, old_id: int, new_id: int):
        usage = self.usage()
        count, last = usage.pop(old_id, (0, 0))
        new_count, new_last = usage.get(new_id, (0, 0))
        if count:
            usage[new_id] = (count + new_count, max(last, new_last))

    def usage(self) -> dict:
        if self._usage is None:
            self._usage = JalPeer.usage()
        return self._usage

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and self._columns[index.column()].name in ("actions_count", "last_used", "group"):
            flags &= ~Qt.ItemFlag.ItemIsEditable   # calculated values
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        item_id = index.internalId()
        if role == Qt.DisplayRole or role == Qt.EditRole:
            if index.column() in (self.fieldIndex("actions_count"), self.fieldIndex("last_used")):
                return self.usage().get(item_id, (0, 0))[index.column() - self.fieldIndex("actions_count")]
            if index.column() == self.fieldIndex("group"):
                return self._read("SELECT g.name FROM agents a JOIN agents g ON g.id=a.pid WHERE a.id=:id",
                                  [(":id", item_id)]) or ''
            return super().data(index, role)
        return super().data(index, role)   # every other role is the base model's business, icons among them

    def removeElement(self, index) -> bool:
        peer = JalPeer(self.getId(index))
        if peer.is_predefined():
            QMessageBox().warning(None, self.tr("Warning"), self.tr("You can't delete a predefined peer."), QMessageBox.Ok)
            return False
        predefined = peer.predefined_inside()
        if predefined:
            QMessageBox().warning(None, self.tr("Warning"),
                                  self.tr("'{}' contains the built-in peer '{}'. Move it out first.").format(peer.name(), predefined),
                                  QMessageBox.Ok)
            return False
        operations, accounts = peer.operations_count(), peer.accounts_count()
        if operations or accounts:
            text = self.tr("Peer '{}' can't be deleted: it or its child peers are used (operations: {}, accounts: {}).\n"
                           "To move them, open the list of peers from the 'Data' menu, right-click the peer and choose "
                           "'Replace with...'. Child peers are kept.").format(peer.name(), operations, accounts)
            QMessageBox().warning(None, self.tr("Warning"), text, QMessageBox.Ok)
            return False
        return super().removeElement(index)


# ----------------------------------------------------------------------------------------------------------------------
class CategoryTreeModel(SqlTreeModel):
    def __init__(self, parent=None):
        columns = [
            CmColumn("name", self.tr("Name"), sort=True, width=CmWidth.WIDTH_STRETCH, delegate_type=CmDelegate.GRID)
        ]
        super().__init__("categories", columns, parent)
        self.set_default_values({"name": self.tr("New category")})

    def removeElement(self, index) -> bool:
        category = JalCategory(self.getId(index))
        if category.is_predefined():
            QMessageBox().warning(None, self.tr("Warning"), self.tr("You can't delete a predefined category."), QMessageBox.Ok)
            return False
        predefined = category.predefined_inside()
        if predefined:
            QMessageBox().warning(None, self.tr("Warning"),
                                  self.tr("'{}' contains the built-in category '{}'. Move it out first.").format(category.name(), predefined),
                                  QMessageBox.Ok)
            return False
        operations = category.operations_count()
        if operations:
            text = self.tr("Category '{}' can't be deleted: it or its subcategories are used in operations (total: {}).\n"
                           "To move them, open the list of categories from the 'Data' menu, right-click the category and choose "
                           "'Replace with...'. Subcategories are kept.").format(category.name(), operations)
            QMessageBox().warning(None, self.tr("Warning"), text, QMessageBox.Ok)
            return False
        return super().removeElement(index)


# ----------------------------------------------------------------------------------------------------------------------
class TagTreeModel(SqlTreeModel):
    def __init__(self, parent=None):
        columns = [
            CmColumn("tag", self.tr("Tag"), sort=True, default=True, width=CmWidth.WIDTH_STRETCH, delegate_type=CmDelegate.GRID, icon=True)
        ]
        super().__init__("tags", columns, parent)
        self.set_default_values({"tag": self.tr("New tag")})

    def removeElement(self, index) -> bool:
        tag = JalTag(self.getId(index))
        usage = tag.usage()
        if any(usage):
            question = self.tr("Tag '{}' or one of its child tags is in use.\n"
                               "It will be removed from: lines of operations - {}, accounts - {}, "
                               "portfolio assignments - {}, remembered receipt items - {}.\n"
                               "To set another tag instead, open the list of tags from the 'Data' menu, right-click the tag "
                               "and choose 'Replace with...'.\n\n"
                               "Do you want to delete the tag anyway?").format(tag.name(), *usage)
            reply = QMessageBox().warning(None, self.tr("Warning"), question, QMessageBox.Yes, QMessageBox.No)
            if reply != QMessageBox.Yes:
                return False
        return super().removeElement(index)


# ----------------------------------------------------------------------------------------------------------------------
class QuotesListModel(AbstractReferenceListModel):
    def __init__(self, parent=None):
        columns = [
            CmColumn("id", '', hide=True),
            CmColumn("timestamp", self.tr("Date"), sort=True, width=CmWidth.WIDTH_DATETIME, delegate_type=CmDelegate.TIMESTAMP),
            CmColumn("asset_id", self.tr("Asset"), width=CmWidth.WIDTH_STRETCH, delegate_type=CmDelegate.REFERENCE, delegate_details=CmReference.ASSET_VIA_SYMBOL),
            CmColumn("currency_id", self.tr("Currency"), delegate_type=CmDelegate.LOOKUP),
            CmColumn("quote", self.tr("Quote"), default=True, width=100, delegate_type=CmDelegate.FLOAT, delegate_details=4)
        ]
        super().__init__("quotes", columns, parent)
        self.setRelation(self.fieldIndex("currency_id"), QSqlRelation("currencies", "id", "symbol"))


# ----------------------------------------------------------------------------------------------------------------------
# User location data - the reporting currency, the country and the wall clock in force from the date on.
# A row may leave the country as 'N/A' and the timezone empty, which means it doesn't state that fact
# and the last row that did still holds (see JalResidence).
class ResidenceListModel(AbstractReferenceListModel):
    def __init__(self, parent=None):
        columns = [
            CmColumn("id", '', hide=True),
            CmColumn("since_timestamp", self.tr("Date"), sort=True, width=CmWidth.WIDTH_DATETIME, delegate_type=CmDelegate.DATE),
            CmColumn("currency_id", self.tr("Currency"), default=True, delegate_type=CmDelegate.LOOKUP),
            CmColumn("country_id", self.tr("Country"), width=CmWidth.WIDTH_STRETCH, delegate_type=CmDelegate.LOOKUP),
            CmColumn("timezone", self.tr("Timezone"), width=CmWidth.WIDTH_STRETCH, delegate_type=CmDelegate.TIMEZONE)
        ]
        super().__init__("residence", columns, parent)
        self.set_default_values({'country_id': 0, 'timezone': ''})
        self.setRelation(self.fieldIndex("currency_id"), QSqlRelation("currencies", "id", "symbol"))
        # 'countries_ext' rather than 'countries' - it is the view that carries the name in the interface language
        self.setRelation(self.fieldIndex("country_id"), QSqlRelation("countries_ext", "id", "name"))

    # This dialog is the only writer of the table the residence timeline is built from, so the timeline that is kept
    # in memory has to be dropped after any change made here.
    def submitAll(self):
        result = super().submitAll()
        if result:
            JalResidence.invalidate_cache()
        return result


# ----------------------------------------------------------------------------------------------------------------------
# Tokens that were found in a wallet but must never be imported (see jal.data_import.token_filter).
# Deleting a row un-blacklists the token, so it will be imported by the next fetch from the blockchain.
class TokenBlacklistModel(AbstractReferenceListModel):
    def __init__(self, parent=None):
        columns = [
            CmColumn("id", '', hide=True),
            CmColumn("location_id", self.tr("Chain"), group=True, delegate_type=CmDelegate.CONSTANT, delegate_details=AssetLocation),
            CmColumn("address", self.tr("Address"), sort=True, default=True, width=CmWidth.WIDTH_STRETCH),
            CmColumn("name_hint", self.tr("Token")),
            CmColumn("added_ts", self.tr("Added @"), width=CmWidth.WIDTH_DATETIME, delegate_type=CmDelegate.TIMESTAMP),
            CmColumn("auto", self.tr("Auto"), width=64, delegate_type=CmDelegate.BOOL)
        ]
        super().__init__("token_blacklist", columns, parent)
        self.set_default_values({'location_id': AssetLocation.ETH_BLOCKCHAIN, 'address': '', 'name_hint': '', 'added_ts': 0, 'auto': 0})   # A manually added token is not an automatic one

    # The rows of this table carry no icon of their own, but the chain each of them names does - and it is the same
    # mark the account list and the staked positions put before that chain's name.
    def icon_decoration(self, index):
        if index.column() != self.fieldIndex("location_id"):
            return None
        try:
            return chain_icon(int(super().data(index, Qt.DisplayRole)))
        except (TypeError, ValueError):
            return None

    # The table is maintained by the token filter and by this dialog only, so the shared cache of
    # JalTokenBlacklist has to be dropped after any change made here.
    def submitAll(self):
        result = super().submitAll()
        if result:
            JalTokenBlacklist.db_cache.clear_cache()
        return result
