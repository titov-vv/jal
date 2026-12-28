import json
import logging
import os
from PySide6.QtCore import QT_TRANSLATE_NOOP
from jal.constants import AssetLocation, PredefinedAsset, SymbolId
from jal.db.asset import JalAsset, JalAssetCreator
from jal.db.db import JalDB
from jal.db.settings import JalSettings
from jal.db.settings_registry import SettingsRegistry, SettingDescriptor, SettingType, TickItem
from jal.db.symbol import JalSymbol


# ----------------------------------------------------------------------------------------------------------------------
# The currencies the user may choose from: ISO 4217 codes of currencies.json and whatever else the ledger has.
# A ticked currency is one the ledger has: there is no other record of the choice.
class CurrencyChoice(JalDB):
    # currencies.json: codes from the ISO 4217 list, names from Unicode CLDR, 'rates' - banks that publish the rate
    _FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "currencies.json")

    # The TickItems of all currencies, those of the ledger first
    def items(self) -> list:
        known = {x['number']: x for x in self._known()}
        ledger = self._in_ledger()
        language = JalSettings().getLanguage()
        items = []
        for key, currency in ledger.items():
            iso = known.get(key)
            name = iso.get(language, iso['en']) if iso else currency.name()
            usage = self._usage(currency, ledger, known)
            items.append(TickItem(key, (currency.symbol(), name, self._banks(iso), usage), ticked=True, locked=bool(usage)))
        for number, iso in known.items():
            if number not in ledger:
                items.append(TickItem(number, (iso['code'], iso.get(language, iso['en']), self._banks(iso), '')))
        return sorted(items, key=lambda x: (not x.ticked, x.texts[0]))

    # Makes the ledger have exactly the currencies with the given keys; one that is in use stays anyway
    def apply(self, keys: set) -> None:
        known = {x['number']: x for x in self._known()}
        ledger = self._in_ledger()
        keys = set(keys)
        if any(known[x]['rates'] == ["CBR"] for x in keys if x in known):
            keys |= {x['number'] for x in known.values() if x['code'] == 'RUB'}   # these rates are kept in it
        added = [x for x in known if x in keys and x not in ledger]
        removed = [x for x in ledger if x not in keys and not self._usage(ledger[x], ledger, known)]
        if not added and not removed:
            return
        language = JalSettings().getLanguage()
        self.start_transaction()
        done = all([self._add(known[x], known[x].get(language, known[x]['en'])) for x in added] +
                   [self._exec("DELETE FROM assets WHERE id=:id", [(":id", ledger[x].id())]) is not None for x in removed])
        if done:
            self.commit_transaction()
        else:
            self.rollback_transaction()
            logging.error(JalDB.tr("The list of currencies wasn't changed"))
        self.invalidate_cache()

    # Returns [(code, name, True if its rate is published)] of the ISO currencies with names in the given language
    @classmethod
    def choices(cls, language: str) -> list:
        return [(x['code'], x.get(language, x['en']), bool(x['rates'])) for x in cls._known()]

    # Id of the ISO currency, which is added to the ledger if it isn't there. 0 if that fails.
    def provide(self, code: str) -> int:
        number = next((x['number'] for x in self._known() if x['code'] == code), '')
        if number and number not in self._in_ledger():
            self.apply(set(self._in_ledger()) | {number})
        currency = self._in_ledger().get(number)
        return currency.id() if currency is not None else 0

    @classmethod
    def _known(cls) -> list:
        with open(cls._FILE, 'r', encoding='utf-8') as json_file:
            return json.load(json_file)

    # The currencies of the ledger by their ISO number. One that can't be recognized, or a second one with the same
    # number, has a key of its own.
    def _in_ledger(self) -> dict:
        numbers = {x['code']: x['number'] for x in self._known()}
        ledger = {}
        for currency in {x.id(): x for x in JalAsset.get_currencies()}.values():
            symbol = JalSymbol(currency.listing_id())
            key = symbol.identifier(SymbolId.ISO4217_CODE) or numbers.get(symbol.symbol().upper(), '')
            ledger[key if key in numbers.values() and key not in ledger else f"#{currency.id()}"] = currency
        return ledger

    def _banks(self, iso) -> str:
        if iso is None:
            return ''
        return ', '.join(iso['rates']) if iso['rates'] else JalDB.tr("no rates")

    # What keeps the currency in the ledger, '' if nothing does and it may be removed
    def _usage(self, currency: JalAsset, ledger: dict, known: dict) -> str:
        param = [(":id", currency.id())]
        symbols = self._read_to_list("SELECT id FROM asset_symbol WHERE asset_id=:id", param)
        operations = sum(sum(JalSymbol(x).removal_losses()) for x in symbols) + \
                     self._read("SELECT COUNT(*) FROM actions WHERE alt_currency_id=:id", param)
        uses = [
            (JalDB.tr("accounts"), self._read("SELECT COUNT(*) FROM accounts WHERE currency_id=:id", param)),
            (JalDB.tr("residence"), self._read("SELECT COUNT(*) FROM residence WHERE currency_id=:id", param)),
            (JalDB.tr("symbols"), self._read("SELECT COUNT(*) FROM asset_symbol "
                                            "WHERE currency_id=:id AND asset_id!=:id", param)),
            (JalDB.tr("operations of other accounts"), operations),
            (JalDB.tr("asset prices"), self._read("SELECT COUNT(DISTINCT q.asset_id) FROM quotes q "
                                                 "LEFT JOIN assets a ON a.id=q.asset_id "
                                                 "WHERE q.currency_id=:id AND a.type_id!=:money",
                                                 param + [(":money", PredefinedAsset.Money)]))]
        reasons = [f"{name}: {count}" for name, count in uses if count]
        code = next((known[x]['code'] for x, y in ledger.items() if y.id() == currency.id() and x in known), '')
        if code == 'EUR':
            reasons.append(JalDB.tr("ECB rates"))
        elif code == 'USD':
            reasons.append(JalDB.tr("crypto prices"))
        elif code == 'RUB' and any(known[x]['rates'] == ["CBR"] for x in ledger if x in known and ledger[x].id() != currency.id()):
            reasons.append(JalDB.tr("CBR rates"))
        return ', '.join(reasons)

    @staticmethod
    def _add(iso: dict, name: str) -> bool:
        creator = JalAssetCreator(PredefinedAsset.Money, name)
        symbol_id = creator.add_symbol(iso['code'], creator.id(), AssetLocation.BANK_ACCOUNT) if creator.id() else 0
        if symbol_id:
            creator.add_identifier(symbol_id, SymbolId.ISO4217_CODE, iso['number'])
        return bool(symbol_id)


SettingsRegistry.register(SettingDescriptor(
    key="Currencies",
    page=QT_TRANSLATE_NOOP("Preferences", "Currencies"),
    label=QT_TRANSLATE_NOOP("Preferences", "Currencies"),
    type=SettingType.TickList, source=CurrencyChoice,
    columns=(QT_TRANSLATE_NOOP("Preferences", "Code"), QT_TRANSLATE_NOOP("Preferences", "Currency"),
             QT_TRANSLATE_NOOP("Preferences", "Rates from"), QT_TRANSLATE_NOOP("Preferences", "Used by")),
    tooltip=QT_TRANSLATE_NOOP("Preferences",
                              "Ticked currencies are offered for accounts, assets and reports. One that is in use "
                              "can't be removed. Without a bank that publishes its rate a currency counts as zero in "
                              "totals of another one.")))
