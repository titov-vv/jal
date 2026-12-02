from decimal import Decimal, InvalidOperation
from PySide6.QtWidgets import QApplication
from jal.constants import PredefinedAsset
from jal.db.db import JalDB
from jal.db.country import JalCountry
from jal.db.symbol import JalSymbol
from jal.db.operations import LedgerTransaction, AssetPayment, AssetIncome


# Kinds of a tax override and the values they take
class TaxOverride:
    NotTaxEvent = 1   # The operation is not a tax event in this jurisdiction; value unused
    Treaty = 2        # A tax treaty applies to this dividend (value '1') or doesn't ('0')
    AssetSource = 3   # The income's source is the asset and its country, not the account's broker (value '1')
    TaxEvent = 4      # An exchange the jurisdiction carries is a disposal at market value; value unused
    PricePerShare = 5   # A corporate action is a disposal at this price per received share (value: the price)

    TreatyApplies = '1'
    NoTreaty = '0'
    AssetCountry = '1'

    @staticmethod
    def tr(text):
        return QApplication.translate("TaxOverride", text)

    # The decision as the user reads it
    @staticmethod
    def label(kind: int, value: str) -> str:
        labels = {(TaxOverride.NotTaxEvent, ''): TaxOverride.tr("Not a tax event"),
                  (TaxOverride.Treaty, TaxOverride.TreatyApplies): TaxOverride.tr("Tax treaty applies"),
                  (TaxOverride.Treaty, TaxOverride.NoTreaty): TaxOverride.tr("No tax treaty"),
                  (TaxOverride.AssetSource, TaxOverride.AssetCountry): TaxOverride.tr("Source: the asset's country"),
                  (TaxOverride.TaxEvent, ''): TaxOverride.tr("A tax event")}
        if kind == TaxOverride.PricePerShare:
            return TaxOverride.tr("A tax event at a price per received share") + (f": {value}" if value else '')
        return labels.get((kind, value), '')

    # The results of a corporate action into another asset than money, as asset_action_results dicts
    @staticmethod
    def exchange_results(operation) -> list:
        if operation.type() != LedgerTransaction.CorporateAction:
            return []
        return [x for x in operation.results() if JalSymbol(x['symbol_id']).asset().id() != operation.asset().id()
                and JalSymbol(x['symbol_id']).asset().type() != PredefinedAsset.Money]

    # True for an exchange a jurisdiction may carry: a swap, a wrapping, a corporate action into another asset
    @staticmethod
    def takes_tax_event(operation) -> bool:
        if operation.type() in (LedgerTransaction.Swap, LedgerTransaction.Conversion):
            return not operation.is_fee_row()
        return bool(TaxOverride.exchange_results(operation))

    # True for a corporate action into one other asset - the one a price per received share can be given for
    @staticmethod
    def takes_price(operation) -> bool:
        return len(TaxOverride.exchange_results(operation)) == 1

    # The price a value of PricePerShare holds, None if it isn't a positive number
    @staticmethod
    def price(value: str):
        try:
            price = Decimal(value)
        except (InvalidOperation, TypeError):
            return None
        return price if price.is_finite() and price > Decimal('0') else None

    # True for the operations a report reads as dividends - the only ones a treaty decision applies to
    @staticmethod
    def takes_treaty(operation) -> bool:
        if operation.type() == LedgerTransaction.AssetPayment:
            return operation.subtype() == AssetPayment.Dividend
        if operation.type() == LedgerTransaction.AssetIncome:
            return operation.subtype() in (AssetIncome.StockDividend, AssetIncome.StockVesting)
        return False

    # True for a corporate action that paid cash - the only operation whose source may be switched to its asset
    @staticmethod
    def takes_asset_source(operation) -> bool:
        return operation.type() == LedgerTransaction.CorporateAction and operation.pays_cash()

    # True if the operation, as it is now, still takes a decision of this kind; 'not a tax event' fits any
    @staticmethod
    def fits(kind: int, operation) -> bool:
        checks = {TaxOverride.Treaty: TaxOverride.takes_treaty, TaxOverride.AssetSource: TaxOverride.takes_asset_source,
                  TaxOverride.TaxEvent: TaxOverride.takes_tax_event, TaxOverride.PricePerShare: TaxOverride.takes_price}
        return kind not in checks or checks[kind](operation)


# ----------------------------------------------------------------------------------------------------------------------
# Access to 'tax_overrides': the user's decision on how one jurisdiction's tax report treats one operation.
# Report input only, the ledger never reads it.
class JalTaxOverride(JalDB):
    _VALUES = {TaxOverride.NotTaxEvent: ('',), TaxOverride.Treaty: (TaxOverride.TreatyApplies, TaxOverride.NoTreaty),
               TaxOverride.AssetSource: (TaxOverride.AssetCountry,), TaxOverride.TaxEvent: ('',),
               TaxOverride.PricePerShare: None}   # None: any positive number

    # Every override of the operation, as a list of {'jurisdiction', 'kind', 'value', 'note'}
    @classmethod
    def for_operation(cls, operation_id: int) -> list:
        query = cls._exec("SELECT jurisdiction, kind, value, note FROM tax_overrides WHERE operation_id=:oid "
                          "ORDER BY jurisdiction, kind", [(":oid", operation_id)])
        overrides = []
        while query.next():
            jurisdiction, kind, value, note = cls._read_record(query, cast=[str, int, str, str])
            overrides.append({'jurisdiction': jurisdiction, 'kind': kind, 'value': value, 'note': note})
        return overrides

    # The overrides of the operation that it no longer takes, as for_operation() lists them
    @classmethod
    def misfits(cls, operation) -> list:
        return [x for x in cls.for_operation(operation.id()) if not TaxOverride.fits(x['kind'], operation)]

    # Every override of the jurisdiction that its operation no longer takes, as [(operation, override)]
    @classmethod
    def misfits_of(cls, jurisdiction: str) -> list:
        query = cls._exec("SELECT DISTINCT o.id, o.otype FROM tax_overrides t JOIN operations o ON o.id=t.operation_id "
                          "WHERE t.jurisdiction=:code ORDER BY o.timestamp, o.id", [(":code", jurisdiction)])
        found = []
        while query.next():
            oid, otype = cls._read_record(query, cast=[int, int])
            operation = LedgerTransaction.get_operation(otype, oid)
            found += [(operation, x) for x in cls.misfits(operation) if x['jurisdiction'] == jurisdiction]
        return found

    # Ids of every operation that has an override
    @classmethod
    def operation_ids(cls) -> set:
        query = cls._exec("SELECT DISTINCT operation_id FROM tax_overrides")
        ids = set()
        while query.next():
            ids.add(int(query.value(0)))
        return ids

    # Every override of the jurisdiction, as {(operation_id, kind): (value, note)}
    @classmethod
    def for_jurisdiction(cls, jurisdiction: str) -> dict:
        query = cls._exec("SELECT operation_id, kind, value, note FROM tax_overrides WHERE jurisdiction=:code",
                          [(":code", jurisdiction)])
        overrides = {}
        while query.next():
            operation_id, kind, value, note = cls._read_record(query, cast=[int, int, str, str])
            overrides[(operation_id, kind)] = (value, note)
        return overrides

    # Stores the override, replacing one of the same operation, jurisdiction and kind
    @classmethod
    def set(cls, jurisdiction: str, operation_id: int, kind: int, value: str, note: str) -> None:
        if kind not in cls._VALUES:
            raise ValueError(f"Unknown tax override kind: {kind}")
        if cls._VALUES[kind] is None:
            if TaxOverride.price(value) is None:
                raise ValueError(f"Invalid value '{value}' for tax override kind {kind}")
            value = format(TaxOverride.price(value).normalize(), 'f')
        elif value not in cls._VALUES[kind]:
            raise ValueError(f"Invalid value '{value}' for tax override kind {kind}")
        if not jurisdiction or not note.strip():
            raise ValueError("A tax override needs a jurisdiction and a note")
        cls._exec("INSERT INTO tax_overrides (operation_id, jurisdiction, kind, value, note) "
                  "VALUES (:oid, :code, :kind, :value, :note) "
                  "ON CONFLICT (operation_id, jurisdiction, kind) DO UPDATE SET value=excluded.value, note=excluded.note",
                  [(":oid", operation_id), (":code", jurisdiction), (":kind", kind), (":value", value),
                   (":note", note.strip())], commit=True)

    @classmethod
    def delete(cls, jurisdiction: str, operation_id: int, kind: int) -> None:
        cls._exec("DELETE FROM tax_overrides WHERE operation_id=:oid AND jurisdiction=:code AND kind=:kind",
                  [(":oid", operation_id), (":code", jurisdiction), (":kind", kind)], commit=True)

    # One override as a line: "<country>: <decision> - <note>"
    @staticmethod
    def line(item: dict) -> str:
        country = JalCountry(data={'code': item['jurisdiction']}, search=True).name()
        return f"{country}: {TaxOverride.label(item['kind'], item['value'])} - {item['note']}"

    # One line per override of the operation
    @classmethod
    def describe(cls, operation_id: int) -> str:
        return "\n".join(cls.line(x) for x in cls.for_operation(operation_id))

    # Every override of the operation in one short line: "PT: <decision>; RU: <decision>"
    @classmethod
    def summary(cls, operation_id: int) -> str:
        return "; ".join(f"{x['jurisdiction'].upper()}: {TaxOverride.label(x['kind'], x['value'])}"
                         for x in cls.for_operation(operation_id))
