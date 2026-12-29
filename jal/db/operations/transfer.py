import logging
from decimal import Decimal
from jal.constants import Setup, BookAccount, PredefinedAccountType, TransferMark
import jal.db.account
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.display_format import ts2dt
from jal.widgets.icons import JalIcon
from jal.db.operations.base import LedgerError, LedgerAssetShortage, TaxStatus, LedgerTransaction
from jal.db.operations.fees import FeeKind, FeeCarrier


# ----------------------------------------------------------------------------------------------------------------------
# A movement of money or of an asset between two accounts. Either end may be UNKNOWN when the transfer is recorded -
# a statement or a chain fetcher sees the side it was taken from, and the account on the other side may live on a
# chain that isn't fetched yet or reach the user through an exchange whose statement comes later. Such a leg is left
# NULL ("money on the way") instead of being guessed at import time and is settled when its counterpart is met; until
# then the value sits in the Transfers book, which turns an unanswered question into a visible balance rather than a
# silent wrong one. See the description of the table in jal_init.sql.
#
# Only the legs that exist are processed: sequence_parts() below leaves out the part whose account is NULL, so a pending
# transfer contributes exactly one part to the ledger.
class Transfer(FeeCarrier, LedgerTransaction):
    Fee = 0
    Outgoing = -1
    Incoming = 1
    PART_FEE = Fee          # The fee posts into the part it is drawn as - see FeeCarrier.PART_FEE
    FeeFields = {'fee': 'amount', 'fee_symbol_id': 'symbol_id', 'fee_account': 'account_id'}
    FeeAccountFields = ('withdrawal_account', 'deposit_account')
    _db_table = "transfers"
    _otype = LedgerTransaction.Transfer
    LedgerRank = 5
    _db_fields = {
        "withdrawal_timestamp": {"type": int, "mandatory": True, "validation": True},
        "withdrawal_account": {"type": int, "mandatory": False, "validation": True, "default": None},
        "withdrawal": {"type": Decimal, "mandatory": True, "validation": True,},
        "deposit_timestamp": {"type": int, "mandatory": True, "validation": True},
        "deposit_account": {"type": int, "mandatory": False, "validation": True, "default": None},
        # An asset transfer's 'deposit' is a cost basis, not a part of the movement, so it is no duplicate key there
        "deposit": {"type": Decimal, "mandatory": True, "validation": True, "ignored_with": "symbol_id"},
        "number": {"type": str, "mandatory": False, "validation": True, "default": ''},
        # The address of the end that has no account. It is descriptive, not part of the identity of the movement:
        # the two sightings of one transfer name each other's addresses, so making it a validation field would make
        # two records of one movement look like two movements (the same reason 'note' isn't one).
        "counterparty_address": {"type": str, "mandatory": False, "validation": False, "default": None},
        "symbol_id": {"type": int, "mandatory": False, "validation": True, "default": None},
        "note": {"type": str, "mandatory": False, "validation": False},
        **FeeCarrier.FEE_CHILD
    }

    def __init__(self, oid=None, opart=0, duplicate_before=None):
        assert opart in [Transfer.Outgoing, Transfer.Incoming, Transfer.Fee], "Unknown transfer type"
        icons = {
            (Transfer.Outgoing, True): JalIcon.TRANSFER_OUT,
            (Transfer.Incoming, True): JalIcon.TRANSFER_IN,
            (Transfer.Outgoing, False): JalIcon.TRANSFER_ASSET_OUT,
            (Transfer.Incoming, False): JalIcon.TRANSFER_ASSET_IN,
        }
        self.names = {
            (Transfer.Outgoing, True): LedgerTransaction.tr("Outgoing transfer"),
            (Transfer.Incoming, True): LedgerTransaction.tr("Incoming transfer"),
            (Transfer.Fee, True): LedgerTransaction.tr("Transfer fee"),
            (Transfer.Outgoing, False): LedgerTransaction.tr("Outgoing asset transfer"),
            (Transfer.Incoming, False): LedgerTransaction.tr("Incoming asset transfer"),
            (Transfer.Fee, False): LedgerTransaction.tr("Asset transfer fee"),
        }
        super().__init__(oid, duplicate_before)
        self._opart = opart
        self._data = self._read("SELECT t.withdrawal_timestamp, t.withdrawal_account, t.withdrawal, "
                                "t.deposit_timestamp, t.deposit_account, t.deposit, "
                                "t.symbol_id, t.number, t.counterparty_address, t.note "
                                "FROM transfers AS t WHERE t.oid=:oid",
                                [(":oid", self._oid)], named=True)
        if self._data is None:
            raise IndexError(LedgerTransaction.NoOpException)
        present = lambda v: v is not None and v != ''   # _read() returns '' (not None) for a SQL NULL - an absent leg
        self._has_out = present(self._data['withdrawal_account'])
        self._has_in = present(self._data['deposit_account'])
        self._withdrawal_account = jal.db.account.JalAccount(self._data['withdrawal_account']) if self._has_out else None
        self._withdrawal_account_name = self._withdrawal_account.name() if self._has_out else LedgerTransaction.tr("(pending)")
        self._withdrawal_timestamp = int(self._data['withdrawal_timestamp'])
        self._withdrawal = Decimal(self._data['withdrawal'])
        self._withdrawal_currency = JalAsset(self._withdrawal_account.currency()).symbol() if self._has_out else ''
        self._deposit_account = jal.db.account.JalAccount(self._data['deposit_account']) if self._has_in else None
        self._deposit_account_name = self._deposit_account.name() if self._has_in else LedgerTransaction.tr("(pending)")
        self._deposit = Decimal(self._data['deposit'])
        self._deposit_currency = JalAsset(self._deposit_account.currency()).symbol() if self._has_in else ''
        self._deposit_timestamp = int(self._data['deposit_timestamp'])
        self._fees = self._read_fees()
        # The fee part is drawn on the account that bore the fee, which is a leg of the transfer or a third account
        self._fee_account = self._part_fee().account()
        self._fee_currency = JalAsset(self._fee_account.currency()).symbol()
        self._fee_account_name = self._fee_account.name()
        self._symbol = JalSymbol(self._data['symbol_id'])
        self._asset = self._symbol.asset()
        self._number = self._data['number']
        self._counterparty_address = self._data['counterparty_address']
        # The source account is where the deals of BOTH legs are recorded - the arriving leg reads them back with
        # LotEngine.carried() to move the lots on. A transfer that has no source has none to move, so its
        # only account stands here (and the lookup then correctly finds nothing).
        self._account = self._withdrawal_account if self._has_out else self._deposit_account
        self._note = self._data['note']
        # Icon and name describe the transfer itself, so they are resolved from the transferred asset before the
        # fee part re-points self._asset/_account below
        self._icon = JalIcon[self._deposit_box_icon() or icons.get((opart, self._asset.id() == 0), self.fee_icon())]
        self._oname = self.names[(opart, self._asset.id() == 0)]
        if self._opart == Transfer.Fee and self._part_fee().is_asset_fee():
            # A fee paid in an asset is withdrawn from the fee account, not from the account the transfer starts at.
            # FIFO processing and the closed-deal bookkeeping both read account()/asset(), so they must describe the
            # fee here or the gas would be taken out of the transferred asset's position instead.
            self._account = self._part_fee().account()
            self._asset = self._part_fee().asset()
        if self._opart == Transfer.Outgoing:
            self._reconciled = self._has_out and self._withdrawal_account.reconciled_at() >= self._withdrawal_timestamp
        if self._opart == Transfer.Incoming:
            self._reconciled = self._has_in and self._deposit_account.reconciled_at() >= self._deposit_timestamp
        if self._opart == Transfer.Fee:
            self._reconciled = self._fee_account.reconciled_at() >= self._withdrawal_timestamp

    # A movement with a term deposit at one of its ends is drawn as what it does to that deposit - money put into
    # it or taken out of it - instead of a plain transfer arrow.
    def _deposit_box_icon(self):
        is_box = lambda account: account is not None and account.account_type() == PredefinedAccountType.Deposit
        if self._opart == Transfer.Fee or self._asset.id():
            return None
        if is_box(self._deposit_account):
            return JalIcon.DEPOSIT_OPEN
        if is_box(self._withdrawal_account):
            return JalIcon.DEPOSIT_CLOSE
        return None

    # A transfer states who bore its fee, so a transfer with no fee has no payer to fall back to either
    def _fee_payer(self):
        return jal.db.account.JalAccount()

    # A transfer is pending while one of its two ends is still unknown (the value is in transit, or it arrived from
    # a source that hasn't been imported yet)
    def is_pending(self) -> bool:
        return not (self._has_out and self._has_in)

    # The address of the end that has no account ('' when the movement doesn't name one). It is what a settlement
    # resolves into the missing account, and the only exact statement about that end JAL ever holds.
    def counterparty_address(self) -> str:
        return self._counterparty_address if self._counterparty_address else ''

    # A leg whose account isn't known yet is left out: nothing processes a leg that doesn't exist (see the
    # description of 'transfers' in jal_init.sql).
    @classmethod
    def sequence_parts(cls) -> str:
        return (f"SELECT oid AS oid, {cls.Outgoing} AS opart, withdrawal_timestamp AS timestamp, "
                "withdrawal_account AS account_id FROM transfers WHERE NOT withdrawal_account IS NULL "
                f"UNION ALL SELECT oid, {cls.Incoming}, deposit_timestamp, deposit_account FROM transfers "
                "WHERE NOT deposit_account IS NULL "
                "UNION ALL " + cls.fee_parts("withdrawal_timestamp"))

    def timestamp(self):
        if self._opart == Transfer.Incoming:
            return self._deposit_timestamp
        else:
            return self._withdrawal_timestamp

    # This is required for compatibility with other asset actions, but it will also allow to get finish time of transfer
    def settlement(self):
        return self._deposit_timestamp

    def account_name(self):
        if self._opart == Transfer.Fee:
            return self._fee_account_name
        elif self._opart == Transfer.Outgoing:
            return self._withdrawal_account_name + " -> " + self._deposit_account_name
        elif self._opart == Transfer.Incoming:
            return self._deposit_account_name + " <- " + self._withdrawal_account_name
        else:
            assert False, "Unknown transfer type"

    # 0 when the part has no account of its own - such a part is never processed, but the operation may still be
    # asked about it (a pending leg is a legitimate object to display or to update a fee on)
    def account_id(self):
        if self._opart == Transfer.Fee:
            return self._fee_account.id()
        elif self._opart == Transfer.Outgoing:
            return self._withdrawal_account.id() if self._has_out else 0
        elif self._opart == Transfer.Incoming:
            return self._deposit_account.id() if self._has_in else 0
        else:
            assert False, "Unknown transfer type"

    def description(self, part_only=False) -> str:
        if self._opart == Transfer.Fee:
            note = f" ({self._note})" if self._note else ''
            return LedgerTransaction.tr("Transfer fee") + note
        if self.is_pending():   # There is no second currency to restate a cost basis in, and no rate to show
            return self._note
        if self._asset.id():
            if self._opart == Transfer.Incoming and self._withdrawal_currency != self._deposit_currency:
                return self._note + " [" + LedgerTransaction.tr("Cost basis:") + f" @{self._deposit:.2f} {self._deposit_currency}]"
        else:
            try:
                rate = self._withdrawal / self._deposit
            except ZeroDivisionError:
                rate = Decimal('0')
            if self._withdrawal_currency != self._deposit_currency:
                if rate != Decimal('0'):
                    if rate > Decimal('1.0'):
                        return self._note + f" [1 {self._deposit_currency} = {rate:.4f} {self._withdrawal_currency}]"
                    if rate < Decimal('1.0'):
                        rate = Decimal('1.0') / rate
                        return self._note + f" [{rate:.4f} {self._deposit_currency} = 1 {self._withdrawal_currency}]"
                else:
                    return self._note + " " + LedgerTransaction.tr("Error. Zero rate")
        return self._note

    # oid of the transfer that already records the same movement of assets, or 0 if there is none.
    #
    # Identity here is the movement itself, not the record: the transaction it happened in ('number' - a tx hash for
    # a blockchain fetch), the quantity of the asset it moved and the two accounts it moved between. That is exactly
    # what both sides of an on-chain transfer between two wallets of the user's own agree on, while the rest of the
    # record does not - only the sender's side carries the gas - so find_operation(), which compares every validated
    # field, cannot recognize the two as one and the same movement.
    #
    # The search is deliberately narrow. It requires a non-empty 'number', so it can never collapse two transfers
    # that merely look alike, and it keys on the transaction that produced them; and it requires a symbol, so a
    # money transfer (which carries no asset and whose 'number' is a free-form reference) is never matched.
    # 'not_after_oid' bounds it to transfers stored earlier, which is what makes it a search for what an EARLIER
    # import wrote rather than for what the running one just did.
    #
    # An unknown account is part of the key, not a wildcard: a movement seen from its sending wallet alone and the
    # same movement seen from its receiving wallet alone are two DIFFERENT records of one transaction, and the second
    # brings the account the first did not know. Matching them here would drop it and lose that account for good -
    # pairing the two legs into one settled transfer is settlement's job, not deduplication's. So a NULL matches a
    # NULL and nothing else, which is what re-fetching an already imported history produces.
    @classmethod
    def find_by_movement(cls, data: dict, not_after_oid: int) -> int:
        if not data.get('number') or not data.get('symbol_id'):
            return 0
        params = [(":number", data['number']), (":symbol_id", data['symbol_id']),
                  (":withdrawal", data['withdrawal']),
                  (":withdrawal_timestamp", data['withdrawal_timestamp']), (":not_after_oid", not_after_oid)]
        accounts = ''
        for field in ("withdrawal_account", "deposit_account"):
            if data.get(field) is None:
                accounts += f"AND {field} IS NULL "
            else:
                accounts += f"AND {field}=:{field} "
                params.append((f":{field}", data[field]))
        oid = cls._read("SELECT oid FROM transfers WHERE number=:number AND symbol_id=:symbol_id " + accounts +
                        "AND withdrawal=:withdrawal AND withdrawal_timestamp=:withdrawal_timestamp "
                        "AND oid<=:not_after_oid", params)
        return int(oid) if oid else 0

    # The transfer stored earlier that already holds this one-sided record of a movement with both of its accounts,
    # or 0. Assets are compared rather than listings, as the two sides may name different ones, and time isn't compared.
    @classmethod
    def find_completed_counterpart(cls, data: dict, not_after_oid: int) -> int:
        if not data.get('number') or not data.get('symbol_id'):
            return 0
        sending, arriving = data.get('withdrawal_account'), data.get('deposit_account')
        if (sending is None) == (arriving is None):
            return 0
        known = 'deposit_account' if sending is None else 'withdrawal_account'
        oid = cls._read("SELECT t.oid FROM transfers AS t JOIN asset_symbol AS s ON s.id=t.symbol_id "
                        "WHERE t.number=:number AND s.asset_id=:asset_id AND t.withdrawal=:withdrawal "
                        "AND t.oid<=:not_after_oid AND t.withdrawal_account IS NOT NULL "
                        f"AND t.deposit_account IS NOT NULL AND t.{known}=:account",
                        [(":number", data['number']), (":asset_id", JalSymbol(data['symbol_id']).asset().id()),
                         (":withdrawal", data['withdrawal']), (":not_after_oid", not_after_oid),
                         (":account", data[known])])
        return int(oid) if oid else 0

    # Money transfers into or out of 'account_id' between 'begin' and 'end', settled or not, as seen from that account:
    # [{oid, incoming, timestamp, amount}]
    @classmethod
    def money_movements(cls, account_id: int, begin: int, end: int) -> list:
        movements = []
        query = cls._exec("SELECT oid, 1, deposit_timestamp, deposit FROM transfers WHERE deposit_account=:account_id "
                          "AND symbol_id IS NULL AND deposit_timestamp>=:begin AND deposit_timestamp<=:end "
                          "UNION ALL "
                          "SELECT oid, 0, withdrawal_timestamp, withdrawal FROM transfers "
                          "WHERE withdrawal_account=:account_id AND symbol_id IS NULL "
                          "AND withdrawal_timestamp>=:begin AND withdrawal_timestamp<=:end",
                          [(":account_id", account_id), (":begin", begin), (":end", end)])
        while query.next():
            oid, incoming, timestamp, amount = cls._read_record(query)
            movements.append({'oid': int(oid), 'incoming': bool(incoming), 'timestamp': int(timestamp),
                              'amount': Decimal(amount)})
        return movements

    # oid of the money transfer that records the movement the one-ended 'data' describes, or 0 if there is none.
    # The far end may have been filled in since (by hand or by settlement), so only the known side is compared;
    # 'number' stays in the key, as it is all that tells two same-day payments of one amount apart.
    @classmethod
    def find_money_leg(cls, data: dict, not_after_oid: int = None) -> int:
        if data.get('symbol_id') is not None:
            return 0
        known = [x for x in ('withdrawal', 'deposit') if data.get(f"{x}_account") is not None]
        if len(known) != 1:
            return 0
        side = known[0]
        query = (f"SELECT oid FROM transfers WHERE symbol_id IS NULL AND {side}_account=:account "
                 f"AND {side}_timestamp=:timestamp AND {side}=:amount AND number=:number")
        params = [(":account", data[f"{side}_account"]), (":timestamp", data[f"{side}_timestamp"]),
                  (":amount", data[side]), (":number", data.get('number', ''))]
        if not_after_oid is not None:
            query += " AND oid<=:not_after_oid"
            params.append((":not_after_oid", not_after_oid))
        oid = cls._read(query + " ORDER BY oid LIMIT 1", params)
        return int(oid) if oid else 0

    # oid of the pending transfer that records the same movement as 'data' from the side 'data' completes, or 0 if
    # there is none (and 0 as well if there are several, which is not an answer but an ambiguity).
    #
    # This is the counterpart of find_by_movement() for the case that deduplication deliberately doesn't cover: a
    # record that names BOTH ends of a movement one of whose ends is already stored as unknown. The two are the same
    # movement - same transaction, same asset, same quantity - and the second one brings exactly what the first was
    # missing, so it must complete that leg instead of being stored as a transfer of its own.
    #
    # 'not_after_oid' bounds the search to legs stored by an EARLIER import, and that is what makes this safe rather
    # than merely tidy: within ONE import "A -> ?" and "A -> B" of the same transaction, asset and amount is what a
    # multisend paying two addresses looks like when only one of them could be resolved, and folding those together
    # would delete a real movement. A leg an earlier import left pending cannot be the other half of a multisend the
    # running import is writing now.
    @classmethod
    def find_pending_counterpart(cls, data: dict, not_after_oid: int) -> int:
        if not data.get('number') or not data.get('symbol_id'):
            return 0
        if data.get('withdrawal_account') is None or data.get('deposit_account') is None:
            return 0   # a record that doesn't know both ends completes nothing - it is a pending leg itself
        # The ASSET is the identity that is compared, not the listing that names it: the leg stored earlier may have
        # been recorded on another chain or in another currency, and those are two listings of one and the same thing
        # (the rule TransferSettlement follows throughout - see _movements_with_a_pending_leg).
        oid = cls._read("SELECT t.oid FROM transfers AS t JOIN asset_symbol AS s ON s.id=t.symbol_id "
                        "WHERE t.number=:number AND s.asset_id=:asset_id "
                        "AND t.withdrawal=:withdrawal AND t.oid<=:not_after_oid "
                        "AND ((t.withdrawal_account IS NULL AND t.deposit_account=:deposit_account) "
                        "OR (t.deposit_account IS NULL AND t.withdrawal_account=:withdrawal_account))",
                        [(":number", data['number']), (":asset_id", JalSymbol(data['symbol_id']).asset().id()),
                         (":withdrawal", data['withdrawal']), (":not_after_oid", not_after_oid),
                         (":withdrawal_account", data['withdrawal_account']),
                         (":deposit_account", data['deposit_account'])], check_unique=True)
        return int(oid) if oid else 0

    # Fills the end this transfer doesn't know in from 'data', a record of the same movement that names both of them,
    # and reports whether it did. The transfer stops being pending; the record 'data' describes is then stored here and
    # must not be stored again.
    #
    # Only the missing side is taken. Everything the stored leg already states is what the side that WAS known
    # reported, and this record is the other side of the same movement, which is not a better witness to it - the
    # single exception is a fee the stored leg has none of, adopted for the same reason update_fee() exists.
    def settle_with(self, data: dict) -> bool:
        if not self.is_pending():
            return False
        # 'deposit' of an asset transfer is a cost basis rather than an amount, and is left as it is unless the stored
        # leg has none at all - see TransferSettlement._merge() on what a missing one means
        deposit = self._deposit if self._deposit else Decimal(data['deposit'])
        # Across currencies it is read, and no statement states it - importers put the quantity there
        if self._asset.id() and self._crosses_currencies(data):
            deposit = Decimal('0')
        if self._has_out:
            account, timestamp = int(data['deposit_account']), int(data['deposit_timestamp'])
            if account == self._withdrawal_account.id():
                return False   # an account doesn't transfer to itself
            if self._withdrawal_timestamp > timestamp:
                logging.warning(LedgerTransaction.tr("Arrival precedes departure, transfer is left unsettled: ") + self.dump())
                return False
            # The address named the end that had no account; that end is now an account, so it has nothing left to
            # name and is dropped rather than kept as a second statement of the same thing.
            self._exec("UPDATE transfers SET deposit_account=:account, deposit_timestamp=:timestamp, "
                       "deposit=:deposit, note=:note, counterparty_address=NULL WHERE oid=:oid",
                       [(":account", account), (":timestamp", timestamp), (":deposit", deposit),
                        (":note", TransferMark.settled_note(self._note)), (":oid", self._oid)], commit=True)
        else:
            account, timestamp = int(data['withdrawal_account']), int(data['withdrawal_timestamp'])
            if account == self._deposit_account.id():
                return False
            if timestamp > self._deposit_timestamp:
                logging.warning(LedgerTransaction.tr("Arrival precedes departure, transfer is left unsettled: ") + self.dump())
                return False
            self._exec("UPDATE transfers SET withdrawal_account=:account, withdrawal_timestamp=:timestamp, "
                       "deposit=:deposit, note=:note, counterparty_address=NULL WHERE oid=:oid",
                       [(":account", account), (":timestamp", timestamp), (":deposit", deposit),
                        (":note", TransferMark.settled_note(self._note)), (":oid", self._oid)], commit=True)
        if 'fee' in data:
            self.update_fee(data['fee'], data.get('fee_account', 0), data.get('fee_symbol_id'))
        logging.info(LedgerTransaction.tr("Transfer settled by transaction hash: ") + f"{self._number}")
        return True

    # Whether the end 'data' fills in is kept in another currency than the end this pending transfer knows
    def _crosses_currencies(self, data: dict) -> bool:
        known = self._withdrawal_account if self._has_out else self._deposit_account
        other = int(data['deposit_account'] if self._has_out else data['withdrawal_account'])
        return known.currency() != jal.db.account.JalAccount(other).currency()

    # The ticker to show for a leg of pending_legs(): the text of the very listing the leg names.
    #
    # The listing, not the asset: an asset held on several chains has one ACTIVE listing per chain (see
    # JalAsset.add_symbol), so asking the ASSET for its symbol in the leg's currency answers with all of them at once
    # ("USDTUSDT"). Only a money transfer has no listing of its own - it moves the currency of its own account, which
    # is a single symbol.
    @staticmethod
    def leg_symbol(leg: dict) -> str:
        return leg['symbol'].symbol() if leg['symbol'] else leg['asset'].symbol()

    # Every transfer leg that is still unsettled as of 'timestamp'.
    #
    # This is read straight from 'transfers' and involves no ledger at all: an unsettled leg IS a row with a NULL
    # account, so the answer is exact, complete and always fresh - it cannot disagree with the operations themselves
    # and cannot go stale between ledger rebuilds. ('bridges' answers "which halves are pending" the same way.)
    #
    # Each record describes the leg from the side that IS known, and 'opart' says which side that is:
    #   Outgoing - sent from 'account_id', destination unknown: value that left an account and reached none, so it
    #              belongs to no account and is invisible in any per-account balance
    #   Incoming - arrived at 'account_id', source unknown: already counted there, but holding a cost basis of zero
    #              until the sending leg is found (see processPendingArrival)
    # 'qty' is what the leg moves: for an asset transfer both legs carry the quantity in 'withdrawal', while a money
    # transfer may convert currency and so states each side separately.
    @classmethod
    def pending_legs(cls, timestamp: int = None) -> list:
        timestamp = Setup.MAX_TIMESTAMP if timestamp is None else timestamp
        legs = []
        query = cls._exec(
            "SELECT oid, withdrawal_timestamp, deposit_timestamp, withdrawal_account, deposit_account, "
            "withdrawal, deposit, symbol_id, number, counterparty_address, note FROM transfers "
            "WHERE (withdrawal_account IS NULL OR deposit_account IS NULL) "
            "AND (CASE WHEN deposit_account IS NULL THEN withdrawal_timestamp ELSE deposit_timestamp END)<=:timestamp "
            "ORDER BY CASE WHEN deposit_account IS NULL THEN withdrawal_timestamp ELSE deposit_timestamp END, oid",
            [(":timestamp", timestamp)])
        while query.next():
            leg = cls._read_record(query, named=True)
            outgoing = not leg['deposit_account']
            symbol = JalSymbol(leg['symbol_id']) if leg['symbol_id'] else None
            account = jal.db.account.JalAccount(leg['withdrawal_account'] if outgoing else leg['deposit_account'])
            legs.append({
                'oid': int(leg['oid']),
                'opart': Transfer.Outgoing if outgoing else Transfer.Incoming,
                'timestamp': int(leg['withdrawal_timestamp'] if outgoing else leg['deposit_timestamp']),
                'account': account,
                'symbol': symbol,
                # A money transfer moves the account currency itself, which is the asset its value is measured in
                'asset': symbol.asset() if symbol else JalAsset(account.currency()),
                'qty': Decimal(leg['withdrawal'] if (symbol or outgoing) else leg['deposit']),
                'number': leg['number'],
                # The address of the unknown end, when the movement named one - what the leg says about the end it
                # is waiting for, and the only exact thing anyone knows about it
                'address': leg['counterparty_address'],
                'note': leg['note']
            })
        return legs

    # Every asset transfer that arrived with NO COST BASIS for its position to open at, as of 'timestamp'.
    #
    # 'deposit' of an asset transfer is not an amount but the cost basis the arrived asset opens at, and it is read
    # only when the two accounts are kept in different currencies (see processAssetTransfer): a basis travels with the
    # asset when they agree, and has to be restated when they don't. Nothing that records a transfer knows that
    # restatement - an import stores it as zero and a settlement asks the user (see TransferSettlement.settle_linked)
    # - so a cross-currency transfer opens its destination lots at ZERO unless somebody fills it in, and what was paid
    # for the asset is lost at the moment it crosses.
    #
    # A zero is not necessarily wrong - an asset that genuinely cost nothing has no basis to carry - which is why
    # this is a list to look through rather than a fault to report. What makes it worth keeping is that such a
    # transfer sits in no other list: it is complete, so every settlement view is done with it, and the zero surfaces
    # only as a gain when the asset is finally sold.
    #
    # Read straight from 'transfers' like pending_legs() above, and for the same reason: the answer is exact and
    # cannot go stale between ledger rebuilds.
    @classmethod
    def legs_without_cost_basis(cls, timestamp: int = None) -> list:
        timestamp = Setup.MAX_TIMESTAMP if timestamp is None else timestamp
        legs = []
        query = cls._exec(
            "SELECT t.oid, t.deposit_timestamp, t.withdrawal_account, t.deposit_account, t.withdrawal, t.symbol_id, "
            "t.number, t.note FROM transfers AS t "
            "JOIN accounts AS w ON w.id=t.withdrawal_account JOIN accounts AS d ON d.id=t.deposit_account "
            "WHERE NOT t.symbol_id IS NULL AND w.currency_id<>d.currency_id AND CAST(t.deposit AS REAL)=0 "
            "AND t.deposit_timestamp<=:timestamp ORDER BY t.deposit_timestamp, t.oid", [(":timestamp", timestamp)])
        while query.next():
            leg = cls._read_record(query, named=True)
            symbol = JalSymbol(leg['symbol_id'])
            legs.append({
                'oid': int(leg['oid']),
                'timestamp': int(leg['deposit_timestamp']),
                'from_account': jal.db.account.JalAccount(leg['withdrawal_account']),
                'to_account': jal.db.account.JalAccount(leg['deposit_account']),
                'symbol': symbol,
                'asset': symbol.asset(),
                'qty': Decimal(leg['withdrawal']),
                'number': leg['number'],
                'note': leg['note']
            })
        return legs

    # Attaches a fee to a transfer that was stored without one, and reports whether it did.
    #
    # The two sides of an on-chain transfer are not equally complete: gas is paid by the sender alone, so whichever
    # side reaches the database first may know nothing about it. Dropping the second sight of the movement would
    # then lose the gas - which consumes a real quantity of the native coin and must reach the ledger - so the fee
    # it brings is filled in instead. An existing fee is never overwritten: a transfer has one, whoever paid it.
    def update_fee(self, fee: Decimal, fee_account_id: int, fee_symbol_id) -> bool:
        if self._part_fee().amount() or not fee:
            return False
        payer = fee_account_id if fee_account_id else self._account.id()   # the fallback of FeeAccountFields
        _ = self._exec("INSERT INTO fees (operation_id, idx, account_id, symbol_id, amount, kind) "
                       "VALUES (:oid, :idx, :account, :symbol, :amount, :kind)",
                       [(":oid", self._oid),
                        (":idx", self._next_child_index("fees", "operation_id", self._oid, "idx")),
                        (":account", payer), (":symbol", fee_symbol_id if fee_symbol_id else None),
                        (":amount", fee), (":kind", FeeKind.Gas if fee_symbol_id else FeeKind.Commission)],
                       commit=True)
        self._fees = self._read_fees()
        self._fee_account = self._part_fee().account()
        self._fee_currency = JalAsset(self._fee_account.currency()).symbol()
        self._fee_account_name = self._fee_account.name()
        return True

    # Price is undefined for transfer but method is required in FIFO processing of asset transfer
    def price(self):
        return None

    def value_change(self, part_only=False) -> list:
        if self._opart == Transfer.Outgoing:
            return [-self._withdrawal]
        elif self._opart == Transfer.Incoming:
            if self._asset.id():
                return [self._withdrawal]  # amount of asset doesn't change and self._deposit contains a cost basis
            else:
                return [self._deposit]
        elif self._opart == Transfer.Fee:
            return [-self._part_fee().amount()]
        else:
            assert False, "Unknown transfer type"

    def value_currency(self) -> str:
        if self._opart == Transfer.Outgoing:
            if self._asset.id():
                return self._symbol.symbol()
            else:
                return self._withdrawal_currency
        elif self._opart == Transfer.Incoming:
            if self._asset.id():
                return self._symbol.symbol()
            else:
                return self._deposit_currency
        elif self._opart == Transfer.Fee:
            fee = self._part_fee()
            return fee.symbol().symbol() if fee.is_asset_fee() else self._fee_currency
        else:
            assert False, "Unknown transfer type"

    # One line, so one listing: the asset moved, or the currency of the account the leg belongs to. A leg with no
    # account yet (a pending transfer) names no currency either, and gets nothing.
    def value_currency_icons(self) -> list:
        if self._opart == Transfer.Outgoing:
            if self._asset.id():
                return [self._symbol.id()]
            return [JalAsset(self._withdrawal_account.currency()).listing_id()] if self._has_out else []
        elif self._opart == Transfer.Incoming:
            if self._asset.id():
                return [self._symbol.id()]
            return [JalAsset(self._deposit_account.currency()).listing_id()] if self._has_in else []
        elif self._opart == Transfer.Fee:
            if self._part_fee().is_asset_fee():
                return [self._part_fee().symbol_id()]
            # A leg with no account of its own names no currency either - and an absent line takes no icon
            return [JalAsset(self._fee_account.currency()).listing_id()] if self._fee_currency else []
        else:
            assert False, "Unknown transfer type"

    def value_total(self) -> list:
        assert self._opart in (Transfer.Outgoing, Transfer.Incoming, Transfer.Fee), "Unknown transfer type"
        # account_id() gives the account of the part being displayed, and 0 for a leg that has none yet - the totals
        # are then simply not found, which is the same "nothing to show" the helpers return for an unprocessed part
        asset = self._part_fee().asset() if self._opart == Transfer.Fee else self._asset
        if asset.id():
            amount = self._asset_total(self.account_id(), asset.id())
        else:
            amount = self._money_total(self.account_id())
        return [amount]

    def taxable(self) -> int:
        return TaxStatus.NotTaxable

    def processLedger(self, ledger):
        if self._opart == Transfer.Outgoing:
            if self._asset.id():
                self.processAssetTransfer(ledger)
            else:
                credit_taken = ledger.takeCredit(self, self._withdrawal_account.id(), self._withdrawal)
                ledger.appendTransaction(self, BookAccount.Money, -(self._withdrawal - credit_taken))
                ledger.appendTransaction(self, BookAccount.Transfers, self._withdrawal)
        elif self._opart == Transfer.Fee:
            self.processFee(ledger)
        elif self._opart == Transfer.Incoming:
            if self._asset.id():
                self.processAssetTransfer(ledger)
            else:
                credit_returned = ledger.returnCredit(self, self._deposit_account.id(), self._deposit)
                if credit_returned < self._deposit:
                    ledger.appendTransaction(self, BookAccount.Money, self._deposit - credit_returned)
                ledger.appendTransaction(self, BookAccount.Transfers, -self._deposit)
        else:
            assert False, "Unknown transfer type"

    def processAssetTransfer(self, ledger):
        transfer_amount = self._withdrawal
        if self._opart == Transfer.Outgoing:   # Withdraw asset from source account
            asset_amount = ledger.getAmount(BookAccount.Assets, self._withdrawal_account.id(), self._asset.id())
            if asset_amount < transfer_amount:   # in fields too: a sent rebasing token may realize its accrual here
                raise LedgerAssetShortage(
                    LedgerTransaction.tr("Asset amount is not enough for asset transfer processing. Date: ")
                    + f"{ts2dt(self._withdrawal_timestamp)}, Asset amount: {asset_amount}, "
                    + f"Required: {transfer_amount}, Operation: {self.dump()}",
                    self, self._withdrawal_account.id(), self._data['symbol_id'], asset_amount, transfer_amount)
            processed_qty, processed_value = self.process_lots(ledger.lots)
            processed_value = self._transit_value(processed_value, self._withdrawal_account, self._deposit_account)
            crumb = ledger.appendTransaction(self, BookAccount.Assets, -processed_qty, asset_id=self._asset.id(),
                                             value=-processed_value)
            ledger.appendTransaction(self, BookAccount.Transfers, transfer_amount, asset_id=self._asset.id(),
                                     value=processed_value - crumb)
        elif self._opart == Transfer.Incoming:
            if not self._has_out:
                self.processPendingArrival(ledger, transfer_amount)
                return
            # get initial value of withdrawn asset
            value = self._read("SELECT value FROM ledger "
                               "WHERE book_account=:book_transfers AND otype=:otype AND oid=:id",
                               [(":book_transfers", BookAccount.Transfers), (":otype", self._otype),
                                (":id", self._oid)], check_unique=True)
            if not value:
                raise LedgerError(LedgerTransaction.tr("Asset withdrawal not found for transfer.") + f" Operation:  {self.dump()}")
            transfer_value = self.process_lots(ledger.lots, parked=Decimal(value))
            ledger.appendTransaction(self, BookAccount.Transfers, -transfer_amount, asset_id=self._asset.id(), value=-transfer_value)
            ledger.appendTransaction(self, BookAccount.Assets, transfer_amount, asset_id=self._asset.id(), value=transfer_value)
        else:
            assert False, "Unknown transfer type for asset transfer"

    # The sending leg closes the lots at basis: (qty, basis). The arriving leg re-opens them and returns their value;
    # an arrival from an unknown source opens a lot at zero.
    def process_lots(self, engine, parked=None):
        if self.is_fee_row():
            return super().process_lots(engine)
        if not self._asset.id():
            return None
        transfer_amount = self._withdrawal
        if self._opart == Transfer.Outgoing:
            processed_qty, processed_value = engine.carry_out(self._account, self._asset, self, transfer_amount)
            if processed_qty < transfer_amount:
                raise LedgerError(LedgerTransaction.tr("Processed asset amount is less than transfer amount. Date: ")
                                  + f"{ts2dt(self._withdrawal_timestamp)}, Processed amount: {processed_qty}, "
                                  + f"Required: {transfer_amount}, Operation: {self.dump()}")
            engine.park(self, processed_value)
            return processed_qty, processed_value
        if not self._has_out:
            engine.acquire(self._deposit_account, self._asset, self, Decimal('0'), transfer_amount)
            return Decimal('0')
        parked = engine.parked(self) if parked is None else parked
        transfer_trades = engine.carried(self, self._account, self._asset)
        # A zero withdrawn value is treated like the same-currency case: there is no rate that rescales zero to
        # the destination value, and a zero-cost lot stays zero-cost whatever it is multiplied by. This happens
        # when the asset was received with its cost basis left to be filled in later (e.g. a fetched transfer),
        # and without this guard a single unfilled cost basis divides by zero and aborts the whole ledger rebuild.
        if self._withdrawal_account.currency() == self._deposit_account.currency() or parked == 0:
            # A transfer moves a quantity without changing it, so each lot arrives holding exactly what left
            engine.carry_in(transfer_trades, self._deposit_account, self._asset, self)
            return parked
        rate = self._deposit / parked
        engine.carry_in(transfer_trades, self._deposit_account, self._asset, self, fx_factor=rate)
        return self._deposit

    # An asset that arrived from a source that is still unknown. There is no sending leg, so there is neither a value
    # parked in the Transfers book to drain nor a closed deal whose lots could be carried over - the position is
    # opened here instead, at ZERO cost basis. That is the same treatment the zero-value branch of the settled path
    # above already gives an asset "received with its cost basis left to be filled in later"; without it an unmatched
    # arrival would abort the whole ledger rebuild on "Asset withdrawal not found".
    #
    # Zero is deliberately not a guess: it keeps the whole of a later disposal as profit rather than understating it,
    # and it is corrected the moment the transfer is settled and its source leg supplies the real basis. The negative
    # Transfers entry is what makes the arrival visible as in-transit value of its own (the transfer
    # settlement invariant: positive = sent but not arrived, negative = arrived from an unknown source), so a settled
    # pair cancels exactly.
    def processPendingArrival(self, ledger, transfer_amount):
        self.process_lots(ledger.lots)
        ledger.appendTransaction(self, BookAccount.Transfers, -transfer_amount, asset_id=self._asset.id(), value=Decimal('0'))
        ledger.appendTransaction(self, BookAccount.Assets, transfer_amount, asset_id=self._asset.id(), value=Decimal('0'))
