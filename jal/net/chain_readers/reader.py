import logging
from decimal import Decimal

from PySide6.QtWidgets import QApplication

from jal.constants import AssetLocation, PredefinedAccountType
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.db import JalDB
from jal.db.receivable import JalReceivable
from jal.db.staking import JalStakingBox
from jal.db.symbol import JalSymbol
from jal.net.web_request import WebRequest


# ----------------------------------------------------------------------------------------------------------------------
# Reads the balances of one chain or protocol: what its staking boxes really hold and what it owes to wallets.
# Descendants are listed in jal/net/chain_balances.py, which stores the balances of boxes; claims are stored here.
class ChainReader(JalDB):
    box_location = None     # the chain whose staking boxes are read, if they are read at all

    # 'cancelled' is the caller's Stop flag, checked while a request is waited for
    def __init__(self, cancelled=None):
        super().__init__()
        self._cancelled = cancelled
        self._receivables = JalReceivable()

    # A text belongs to the class it is written in, so the ancestors are asked too, as QObject.tr() does
    def tr(self, text):
        for context in type(self).__mro__:
            translation = QApplication.translate(context.__name__, text)
            if translation != text:
                return translation
        return text

    # True if box_balance() is the one to read this box
    def reads(self, box: JalStakingBox) -> bool:
        return self.box_location is not None and box.chain() == self.box_location

    # Called before the boxes are read one by one
    def start_boxes(self) -> None:
        pass

    # What the box really holds, as (asset id, amount), or None if it could not be read
    def box_balance(self, box: JalStakingBox, timestamp: int):
        return None

    # Who may owe a wallet something, as {location: {source: reader}}. A reader is called with (timestamp, source,
    # address, {location: account}), stores the claims and returns how many were recorded.
    def reward_sources(self) -> dict:
        return {}

    def _post(self, url: str, request: dict):
        web_request = WebRequest(WebRequest.POST_JSON, url, params=request)
        WebRequest.wait_for(web_request, self._cancelled)
        return web_request.json(parse_float=Decimal)

    def _get(self, url: str, params: dict):
        web_request = WebRequest(WebRequest.GET, url, params=params)
        WebRequest.wait_for(web_request, self._cancelled)
        return web_request.json(parse_float=Decimal)

    # ------------------------------------------------------------------------------------------------------------------
    # The wallet a box was filled from. A box is always created FROM an account and every fill is a transfer, so the
    # relation is recorded even though no column names it - which is what lets an address-less box (a venue's internal
    # staking balance names nothing on a chain) still be tied to the address its balance has to be read at.
    def wallet_of_box(self, box: JalStakingBox) -> JalAccount:
        wallets = box.source_accounts()
        if len(wallets) != 1:
            return None
        return wallets[0]

    # Every staking box that was ever filled from this wallet.
    #
    # The direction of this query is the whole point, and an earlier draft of the plan had it backwards. Asking a BOX
    # for its wallets catches nothing: the shape that breaks an account-level reading is N BOXES for ONE wallet, and
    # in that shape every box still answers with exactly one wallet, so such a guard passes while the reader writes
    # the same account-level total into all N - each box then measures it against its own partial ledger and the
    # displayed accrual multiplies by N.
    #
    # Nothing in the application prevents that shape: the new-box dialog rejects only a duplicate ADDRESS, and a venue
    # box is address-less by design, so its uniqueness check never runs. Four validators in one Hyperliquid staking
    # balance makes per-validator boxes an obvious thing to reach for, which is what moves this from theoretical to
    # likely - and JAL deliberately does not model a validator as a location (it is a risk attribute of one staking
    # balance, not a place assets live), so one box per venue wallet is the design and not merely the common case.
    def _boxes_of_wallet(self, wallet_id: int) -> list:
        box_ids = self._read_to_list(
            "SELECT DISTINCT t.deposit_account FROM transfers t JOIN accounts a ON a.id=t.deposit_account "
            "WHERE t.withdrawal_account=:wallet AND a.account_type=:type",
            [(":wallet", wallet_id), (":type", PredefinedAccountType.Staking)])
        return [JalStakingBox(int(box_id)) for box_id in box_ids]

    # True when the account-level figure of a venue may be attributed to this box alone: it is the only box of its
    # wallet that still holds anything AND that the same reading would land on. Anything else is refused and said out
    # loud - an aggregate that cannot be split must never be distributed across the boxes that share it, and a
    # silently multiplied accrual is exactly the kind of wrong number this whole feature exists to avoid producing.
    #
    # What "the same reading" means is (chain, address), because that pair is the whole of what a reader asks about:
    # two boxes of one wallet on the same venue get the identical figure, while a wallet that stakes into two
    # DIFFERENT protocols gets two figures that have nothing to do with each other. A guard that looked at every
    # sibling regardless would refuse the second case too - and one wallet holding both a stake.link LINK position
    # and a stake.link SDL one is the ordinary shape, not a corner case.
    def _box_may_take_account_total(self, box: JalStakingBox, wallet: JalAccount, timestamp: int) -> bool:
        siblings = [x for x in self._boxes_of_wallet(wallet.id())
                    if x.id() != box.id() and x.chain() == box.chain() and x.address() == box.address()
                    and x.holdings(timestamp)]
        if siblings:
            logging.warning(self.tr("On-chain balance not read - the wallet has several staking boxes: ")
                            + f"{wallet.name()} ({', '.join(x.name() for x in siblings + [box])})")
            return False
        return True

    # ------------------------------------------------------------------------------------------------------------------
    # The asset a box holds, when it holds exactly one.
    #
    # A venue reports its staking balance as a bare number, not as "N of token X", so the reader has to say which
    # asset that number belongs to - and the only honest source for that is what the box is recorded as holding. A box
    # holding two assets, or none, is left alone rather than guessed at: attributing a HYPE figure to the wrong asset
    # would invent quantity out of nothing.
    @staticmethod
    def _sole_asset_of(box: JalStakingBox, timestamp: int):
        holdings = box.holdings(timestamp)
        if len(holdings) != 1:
            return None
        return holdings[0]['asset']

    # The wallet and the asset of a box whose venue reports one figure per wallet, or None if the box can't take it
    def _account_position(self, box: JalStakingBox, timestamp: int):
        wallet = self.wallet_of_box(box)
        if wallet is None or not wallet.address():
            return None
        if not self._box_may_take_account_total(box, wallet, timestamp):
            return None
        asset = self._sole_asset_of(box, timestamp)
        if asset is None:
            return None
        return wallet, asset

    # Contract address of an asset on one chain, or '' when it has no listing there (or none carrying an address).
    def contract_of(self, asset_id: int, location_id: int) -> str:
        id_type = AssetLocation.address_id_of(location_id)
        if id_type is None:
            return ''
        address = self._read(
            "SELECT i.id_value FROM asset_symbol s JOIN symbol_ids i ON i.symbol_id=s.id "
            "WHERE s.asset_id=:asset_id AND s.location_id=:location_id AND i.id_type=:id_type AND s.active=1 LIMIT 1",
            [(":asset_id", asset_id), (":location_id", location_id), (":id_type", id_type)])
        return address if address else ''

    # Writes down as zero every claim of one source that the source no longer reports.
    # A stream that has stopped being reported must be recorded rather than left standing: the display reads the
    # latest row, so a claim that quietly disappeared would otherwise be shown as owed for good. Same discipline the
    # Solana reader follows for a stake account that has been closed.
    def _forget_unreported(self, timestamp: int, account: JalAccount, source: str, reported: set) -> None:
        for asset_id, known_source in self._receivables.known_claims(account.id()):
            if known_source == source and asset_id not in reported:
                self._receivables.store(timestamp, account.id(), asset_id, known_source, Decimal('0'), Decimal('0'))

    # The wallet's native coin of the chain: the one it holds, else the asset of an earlier reading of the source
    def _native_coin(self, account: JalAccount, timestamp: int, location: int, source: str):
        for position in account.assets_list(timestamp):
            listing = JalSymbol(position['asset'].listing_id(currency=account.currency(), location=location))
            if listing.location() == location and AssetLocation.is_native_coin(location, listing.symbol()):
                return position['asset']
        known = [asset_id for asset_id, known_source in self._receivables.known_claims(account.id())
                 if known_source == source]
        return JalAsset(known[0]) if known else None
