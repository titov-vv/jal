import logging
from decimal import Decimal
from PySide6.QtWidgets import QApplication
from jal.constants import Setup
from jal.db.account import JalAccount
from jal.db.chain_balance import JalChainBalance
from jal.db.db import JalDB
from jal.db.helpers import remove_exponent
from jal.db.operations import AssetIncome, LedgerAssetShortage, LedgerTransaction
from jal.db.symbol import JalSymbol
from jal.net import lido, stakelink


# ----------------------------------------------------------------------------------------------------------------------
# Books the quantity a rebasing receipt token gained without ever announcing it. The ledger stops short of it on the
# operation that closes the position, and absorb() tries two explanations in order:
#
#   1. the TRUNCATION CRUMB, a few units of the last decimal, worth nothing. The balance of an Aave aToken is a scaled
#      number times the protocol's index, and the amounts of its Transfer events are truncated, so their sum is a little
#      below the balance that a "withdraw max" burns. Booked as an AssetIncome.RebaseAdjustment at zero value: the cost
#      basis was paid in full and none of it belongs to the crumb.
#   2. the ACCRUED INTEREST, a real quantity of real value earned while the position was held (see _realize_accrual()).
#      Its size can't tell it from a missed transaction. The token's rebasing flag is what allows it, and a missed
#      transaction is the fetcher's to report.
#
# A shortage is a crumb if all of the following hold, anything else is left to _realize_accrual():
#  - the ledger stopped on the OUT leg of a Conversion, the only place where lending surrenders a receipt token;
#  - it is a vanishing fraction of the quantity being converted (Setup.REBASE_RESIDUE_TOLERANCE);
#  - it is worth next to nothing (Setup.REBASE_RESIDUE_MAX_VALUE), if the asset can be priced at all.
class RebaseResidue(JalDB):
    def __init__(self):
        super().__init__()

    def tr(self, text):
        return QApplication.translate("RebaseResidue", text)

    # Books the shortage the ledger stopped on, when it is one of the two things a rebasing position leaves behind: a
    # crumb or, if it isn't one, the accrued interest (see the class description).
    # Returns True when an operation was created (the caller has to rebuild the ledger for it to be taken into account),
    # False when both were refused.
    def absorb(self, shortage: LedgerAssetShortage) -> bool:
        if self._absorb_crumb(shortage):
            return True
        return self._realize_accrual(shortage)

    def _absorb_crumb(self, shortage: LedgerAssetShortage) -> bool:
        refusal = self.refusal_to_absorb(shortage)
        if refusal:
            logging.debug(self.tr("Asset shortage is not a rebase residue: ") + refusal)
            return False
        symbol = JalSymbol(shortage.symbol_id)
        gap = shortage.shortage()
        # One second before the operation that revealed it: the quantity has to be on the books by the time the
        # conversion is processed, and its own second is already taken by the conversion.
        payment = {'timestamp': shortage.operation.timestamp() - 1, 'number': shortage.operation.number(),
                   'type': AssetIncome.RebaseAdjustment, 'account_id': shortage.account_id,
                   'symbol_id': shortage.symbol_id, 'amount': gap,
                   'note': self.tr("Rebasing balance not reported by a transfer")}
        LedgerTransaction.create_new(LedgerTransaction.AssetIncome, payment)
        logging.info(self.tr("Rebase residue booked: ") + f"{remove_exponent(gap)} {symbol.symbol()} "
                     + JalAccount(shortage.account_id).name())
        return True

    # Why this shortage can't be booked as a rebase residue, or '' when it can
    def refusal_to_absorb(self, shortage: LedgerAssetShortage) -> str:
        if shortage.operation.type() != LedgerTransaction.Conversion:
            return self.tr("only a wrapping can surrender a rebasing receipt token")
        gap = shortage.shortage()
        if gap <= Decimal('0'):
            return self.tr("nothing is missing")
        # Every posting is rounded to the account's precision, so a crumb finer than that would be booked as a zero
        # and leave the shortage exactly where it was - and the rebuild would come back to it forever. The account is
        # then simply too coarse for the asset it holds, which is the user's to fix and not something to paper over.
        if round(gap, JalAccount(shortage.account_id).precision()) == Decimal('0'):
            return self.tr("the account's precision is too coarse to hold the missing quantity")
        if gap > abs(shortage.required) * Decimal(Setup.REBASE_RESIDUE_TOLERANCE):
            return self.tr("the missing quantity is too large to be a rounding residue")
        currency = JalAccount(shortage.account_id).currency()
        quote_timestamp, price = JalSymbol(shortage.symbol_id).asset().quote(shortage.operation.timestamp(), currency)
        if quote_timestamp and gap * price > Decimal(Setup.REBASE_RESIDUE_MAX_VALUE):
            return self.tr("the missing quantity is worth too much to be a rounding residue")
        return ''

    # ------------------------------------------------------------------------------------------------------------------
    # REALIZATION of the interest a rebasing position earned while it was held, which no event ever announced.
    # While the position is open the gain is unrealized: it is measured and displayed (jal/net/chain_balances.py), but
    # not booked. It becomes an operation when it is withdrawn: an AssetIncome.LendingInterest, as the interest a
    # movement announces is (see split_welded_interest()), or an AssetIncome.StakingReward for a Lido stETH or
    # stake.link stLINK.
    #
    # THE WHOLE tracked delta is recognized and not only what the withdrawal was short of. Otherwise the books would be
    # empty while the chain still holds a remainder, and it would disappear from the portfolio. Example: books 7637.23,
    # chain 7808.43, withdraw 7700 -> recognize 171.20, books become 7808.43, 108.43 is left and the chain agrees.
    # The token keeps growing after its last reading (or was never read): an exit that needs more books what it needs.
    def _realize_accrual(self, shortage: LedgerAssetShortage) -> bool:
        refusal = self.refusal_to_realize(shortage)
        if refusal:
            logging.debug(self.tr("Asset shortage is not an accrued rebase: ") + refusal)
            return False
        symbol = JalSymbol(shortage.symbol_id)
        accrued = self._accrued(shortage)
        income = AssetIncome.LendingInterest
        note = self.tr("Interest accrued on a rebasing balance, realized on withdrawal")
        if symbol.asset().protocol() in (lido.PROTOCOL, stakelink.PROTOCOL):
            income = AssetIncome.StakingReward
            note = self.tr("Staking reward accrued on a rebasing balance, realized on withdrawal")
        # One second before the operation that revealed it, exactly as the crumb is booked: the quantity has to be on
        # the books by the time the withdrawal is processed, and the withdrawal's own second is taken.
        payment = {'timestamp': shortage.operation.timestamp() - 1, 'number': shortage.operation.number(),
                   'type': income, 'account_id': shortage.account_id,
                   'symbol_id': shortage.symbol_id, 'amount': accrued, 'note': note}
        LedgerTransaction.create_new(LedgerTransaction.AssetIncome, payment)
        # The measurement has now been spent, and keeping it would be dangerous rather than merely stale: the books
        # have just risen by the whole delta, so the same snapshot compared against them again would report the
        # withdrawn quantity as a fresh accrual and recognize it a second time. The chain is asked again at the next
        # refresh, and until then this position simply has no measurement - which is the state every other asset is
        # in and shows nothing wrong.
        JalChainBalance().forget(shortage.account_id, symbol.asset().id())
        logging.info(self.tr("Accrued rebasing interest realized: ") + f"{remove_exponent(accrued)} "
                     + f"{symbol.symbol()} " + JalAccount(shortage.account_id).name())
        return True

    # The quantity to book: the accrual of the last reading, or what the exit is short of when that is more
    def _accrued(self, shortage: LedgerAssetShortage) -> Decimal:
        return max(shortage.shortage(), self._tracked_delta(shortage) or Decimal('0'))

    # How much more the chain held than the books at the last reading before the stop, or None without such a reading.
    # Measured at the reading, not at the stop: a sale or send between the two would count as accrual otherwise.
    def _tracked_delta(self, shortage: LedgerAssetShortage):
        asset_id = JalSymbol(shortage.symbol_id).asset().id()
        balances = JalChainBalance()
        snapshot = balances.latest(shortage.account_id, asset_id, shortage.operation.timestamp())
        if snapshot is None:
            return None
        return balances.delta_at_reading(shortage.account_id, asset_id, snapshot)

    # Why this shortage can't be recognized as accrued interest, or '' when it can
    def refusal_to_realize(self, shortage: LedgerAssetShortage) -> str:
        if shortage.operation.type() not in (LedgerTransaction.Conversion, LedgerTransaction.Swap,
                                             LedgerTransaction.Transfer):
            return self.tr("only a wrapping, a swap or a transfer can surrender a rebasing token")
        if shortage.shortage() <= Decimal('0'):
            return self.tr("nothing is missing")
        # The flag is the whole licence to do this. Only a token whose quantity can grow on its own may have a
        # shortage explained away as interest; on anything else a shortage means a movement was missed, and that is
        # what the ledger stopping is FOR.
        if not JalSymbol(shortage.symbol_id).asset().rebasing():
            return self.tr("the asset is not marked as rebasing")
        if round(self._accrued(shortage), JalAccount(shortage.account_id).precision()) == Decimal('0'):
            return self.tr("the account's precision is too coarse to hold the accrued quantity")
        return ''
