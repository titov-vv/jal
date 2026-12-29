from PySide6.QtGui import QIcon
from jal.constants import PredefinedAccountType
from jal.db.operations import LedgerTransaction, FeeKind, IncomeSpending, AssetPayment, AssetIncome, Trade, Swap, \
    Transfer, CorporateAction, Conversion, Bridge, ChainAction, OpeningBalance
from jal.widgets.icons import JalIcon

# The icon of every subtype of the operations that have them
SUBTYPE_ICONS = {
    AssetPayment: {
        AssetPayment.Dividend: JalIcon.DIVIDEND,
        AssetPayment.BondInterest: JalIcon.BOND_INTEREST,
        AssetPayment.AssetFee: JalIcon.FEE,
        AssetPayment.DepositaryFee: JalIcon.FEE,
        AssetPayment.PositionFinancing: JalIcon.FEE,
        AssetPayment.TransactionTax: JalIcon.FEE
    },
    AssetIncome: {
        AssetIncome.StockDividend: JalIcon.STOCK_DIVIDEND,
        AssetIncome.StockVesting: JalIcon.STOCK_VESTING,
        AssetIncome.StakingReward: JalIcon.STAKING_REWARD,
        AssetIncome.Reward: JalIcon.REWARD,
        AssetIncome.DustAttack: JalIcon.DUST,
        AssetIncome.RebaseAdjustment: JalIcon.REBASE,
        AssetIncome.TokenRentReturn: JalIcon.TOKEN_RENT_RETURN,
        AssetIncome.LendingInterest: JalIcon.INTEREST
    },
    CorporateAction: {
        CorporateAction.NA: JalIcon.NONE,
        CorporateAction.Merger: JalIcon.MERGER,
        CorporateAction.SpinOff: JalIcon.SPINOFF,
        CorporateAction.Split: JalIcon.SPLIT,
        CorporateAction.SymbolChange: JalIcon.SYMBOL_CHANGE,
        CorporateAction.Delisting: JalIcon.DELISTING,
        CorporateAction.WriteOff: JalIcon.WRITE_OFF
    },
    ChainAction: {
        ChainAction.Authorization: JalIcon.GAS_FEE,
        ChainAction.FailedTransaction: JalIcon.GAS_FEE,
        ChainAction.PositionCommand: JalIcon.GAS_FEE,
        ChainAction.NoOp: JalIcon.GAS_FEE,
        ChainAction.ContractCall: JalIcon.GAS_FEE,
        ChainAction.TokenAccountRent: JalIcon.TOKEN_RENT
    }
}


# The icon of an operation's row in a list
def operation_icon(operation) -> QIcon:
    return JalIcon[_ICON_OF[operation.type()](operation)]


# Gas gets its own icon, every other kind of fee shares the plain one
def _fee(operation):
    return JalIcon.GAS_FEE if operation.fee_kind() == FeeKind.Gas else JalIcon.FEE


def _by_subtype(operation_class):
    icons = SUBTYPE_ICONS[operation_class]
    return lambda operation: _fee(operation) if operation.is_fee_row() else icons[operation.subtype()]


def _swap(swap):
    if swap.is_fee_row():
        return _fee(swap)
    if not swap.is_cross_chain():
        return JalIcon.SWAP
    return JalIcon.TRANSFER_ASSET_IN if swap.part() == Swap.Incoming else JalIcon.TRANSFER_ASSET_OUT


# Money moved to or from a term deposit is drawn as what it does to the deposit, the same on both legs
def _transfer(transfer):
    if transfer.is_fee_row():
        return _fee(transfer)
    incoming = transfer.part() == Transfer.Incoming
    if transfer.asset().id():
        return JalIcon.TRANSFER_ASSET_IN if incoming else JalIcon.TRANSFER_ASSET_OUT
    source, destination = transfer.ends()
    if destination is not None and destination.account_type() == PredefinedAccountType.Deposit:
        return JalIcon.DEPOSIT_OPEN
    if source is not None and source.account_type() == PredefinedAccountType.Deposit:
        return JalIcon.DEPOSIT_CLOSE
    return JalIcon.TRANSFER_IN if incoming else JalIcon.TRANSFER_OUT


# Both legs wear the bridge itself, so that a crossing doesn't look like any other transfer; a corner dot names the leg
def _bridge(bridge):
    if bridge.is_fee_row():
        return _fee(bridge)
    return JalIcon.BRIDGE_IN if bridge.part() == Bridge.Incoming else JalIcon.BRIDGE_OUT


_ICON_OF = {
    LedgerTransaction.NA: lambda _: JalIcon.NONE,
    IncomeSpending._otype: lambda x: JalIcon.MINUS if x.amount() < 0 else JalIcon.PLUS,
    AssetPayment._otype: _by_subtype(AssetPayment),
    AssetIncome._otype: _by_subtype(AssetIncome),
    Trade._otype: lambda x: JalIcon.SELL if x.qty() < 0 else JalIcon.BUY,
    Swap._otype: _swap,
    Transfer._otype: _transfer,
    CorporateAction._otype: _by_subtype(CorporateAction),
    Conversion._otype: lambda x: _fee(x) if x.is_fee_row() else JalIcon.CONVERSION,
    Bridge._otype: _bridge,
    ChainAction._otype: _by_subtype(ChainAction),
    OpeningBalance._otype: lambda _: JalIcon.OPENING_BALANCE
}
