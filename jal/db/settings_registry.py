from dataclasses import dataclass
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from jal.db.icon import JalIcons
from jal.db.settings import JalSettings
from jal.db.display_format import DateFormat, RowPadding

# Context that every translatable string of the settings registry belongs to.
# Mind that the registration sites below spell it out as the literal "Preferences" instead of using this
# constant: 'lupdate' reads the source without executing it and silently skips a QT_TRANSLATE_NOOP whose
# context is a variable, so such a string never reaches the translation files. The constant is used on the
# display side only, where the value is resolved at run time.
TR_CONTEXT = "Preferences"


# ----------------------------------------------------------------------------------------------------------------------
# Types a user-editable setting may have. The type decides both how the value is read back from the 'settings'
# table (see the typed accessors of JalSettings) and which editor the preferences dialog builds for it.
class SettingType:
    String = 1
    Integer = 2
    Boolean = 3
    Choice = 4     # one of a fixed set of values, listed in the 'options' of the descriptor
    Account = 5    # id of an account, picked through the same selector every operation form uses
    Folder = 6     # path of a folder, typed or picked in the system dialog
    TickList = 7   # a list to tick the wanted elements in, provided by the 'source' of the descriptor
    Packages = 8   # nothing to set: shows the optional packages and how to install the missing ones


# A row of a TickList setting
@dataclass
class TickItem:
    key: str
    texts: tuple             # what the columns show
    ticked: bool = False
    locked: bool = False     # the tick can't be changed


# Describes one setting that the user may edit in the preferences dialog. Other values of the 'settings' table - the
# schema version, the rebuild flags, window geometry - must not be registered: the dialog shows whatever is.
#
# 'page' and 'label' are stored untranslated and are translated when they are displayed - a descriptor is created at
# import time, long before the translator is installed. Wrap the literals in QT_TRANSLATE_NOOP("Preferences", ...) at
# the registration site so that they are collected into the translation files.
@dataclass
class SettingDescriptor:
    key: str                             # Name of the row in the 'settings' table
    page: str                            # Page of the preferences dialog this setting is shown at
    label: str                           # Text shown next to the editor
    type: int = SettingType.String
    default: object = ''
    tooltip: str = ''
    options: tuple = ()                  # Choice settings only: the values the user may pick from, as (stored value, untranslated label) pairs
    columns: tuple = ()                  # TickList settings only: untranslated headers of the columns
    source: type = None                  # TickList settings only: a class with items() -> list of TickItem and apply(set of ticked keys)
    near_database: bool = False          # Folder settings only: a picked folder of the same disk is stored relative to the database

    def translated_page(self) -> str:
        return QCoreApplication.translate(TR_CONTEXT, self.page)

    def translated_label(self) -> str:
        return QCoreApplication.translate(TR_CONTEXT, self.label)

    def translated_tooltip(self) -> str:
        return QCoreApplication.translate(TR_CONTEXT, self.tooltip) if self.tooltip else ''

    # The options of a Choice setting, with their labels translated, in the order they were declared
    def translated_options(self) -> list:
        return [(value, QCoreApplication.translate(TR_CONTEXT, label)) for value, label in self.options]

    def translated_columns(self) -> list:
        return [QCoreApplication.translate(TR_CONTEXT, x) for x in self.columns]

    # Current value of the setting, typed according to the descriptor. It is a list of TickItem for a TickList, which
    # is written as a set of the ticked keys.
    def value(self):
        if self.type == SettingType.TickList:
            return self.source().items()
        if self.type == SettingType.Packages:
            return None
        settings = JalSettings()
        if self.type == SettingType.Boolean:
            return settings.getBool(self.key, bool(self.default))
        if self.type in (SettingType.Integer, SettingType.Choice, SettingType.Account):
            return settings.getInt(self.key, int(self.default))
        return settings.getStr(self.key, str(self.default))

    def set_value(self, value) -> None:
        if self.type == SettingType.TickList:
            self.source().apply(value)
            return
        if self.type == SettingType.Packages:
            return
        JalSettings().setValue(self.key, value)


# ----------------------------------------------------------------------------------------------------------------------
# Source of a TickList setting that says which of the dynamically loaded modules have an item in the menu. The unticked
# ones are what is stored, so a module that comes with a new version is in the menu until the user removes it.
class ModuleChoice:
    KEY = ''    # name of the row in the 'settings' table

    # To be implemented by a descendant: [(python module, texts of the columns)]
    def modules(self) -> list:
        raise NotImplementedError

    def items(self) -> list:
        return [TickItem(self._name(module), texts, ticked=self.shown(module)) for module, texts in self.modules()]

    def apply(self, keys: set) -> None:
        hidden = {self._name(module) for module, _texts in self.modules()} - set(keys)
        JalSettings().setValue(self.KEY, ','.join(sorted(hidden)))

    @classmethod
    def shown(cls, module) -> bool:
        return cls._name(module) not in JalSettings().getStr(cls.KEY, '').split(',')

    @staticmethod
    def _name(module) -> str:
        return module.__name__.split('.')[-1]


# ----------------------------------------------------------------------------------------------------------------------
# Holds every setting that the user may edit. Modules register the settings they own themselves, so that adding
# a new data source (a blockchain fetcher, a receipt API, a quote provider) doesn't require an edit of any central
# list or of the preferences dialog - it declares its settings next to the code that reads them.
# Pages are kept in registration order, which is why the module-level registrations at the bottom of this file
# define the order of the built-in pages.
class SettingsRegistry:
    LAST_PAGE = "Optional packages"     # there is nothing to set on it
    _settings = []

    @classmethod
    def register(cls, descriptor: SettingDescriptor) -> None:
        if any(x.key == descriptor.key for x in cls._settings):
            raise ValueError(f"Setting '{descriptor.key}' is already registered")
        cls._settings.append(descriptor)

    # Names of the pages, in registration order but for the last one, untranslated
    @classmethod
    def pages(cls) -> list:
        pages = []
        for setting in cls._settings:
            if setting.page not in pages:
                pages.append(setting.page)
        return sorted(pages, key=lambda x: x == cls.LAST_PAGE)

    @classmethod
    def settings_of_page(cls, page: str) -> list:
        return [x for x in cls._settings if x.page == page]


# ----------------------------------------------------------------------------------------------------------------------
# Built-in settings.
# The blockchain API keys below are declared here because the chain fetchers that consume them don't exist yet.
# Each of them moves into its fetcher module (as a SettingsRegistry.register() call next to the code that reads
# the key) as soon as that fetcher is written - the dialog picks it up from wherever it is registered.
def _register_builtin_settings() -> None:
    # Every displayed string goes through QT_TRANSLATE_NOOP so that 'lupdate' collects it: the strings are
    # translated later, at display time, and a bare literal here would never reach the translation files.
    # The context must stay a literal here - see the note at TR_CONTEXT above.
    SettingsRegistry.register(SettingDescriptor(
        key=DateFormat.SETTINGS_KEY,
        page=QT_TRANSLATE_NOOP("Preferences", "Interface"),
        label=QT_TRANSLATE_NOOP("Preferences", "Date format"),
        type=SettingType.Choice, default=DateFormat.DEFAULT,
        options=((DateFormat.EU, QT_TRANSLATE_NOOP("Preferences", "EU (dd/mm/yyyy)")),
                 (DateFormat.EU_SHORT, QT_TRANSLATE_NOOP("Preferences", "EU short (dd/mm/yy)")),
                 (DateFormat.US, QT_TRANSLATE_NOOP("Preferences", "US (mm/dd/yyyy)")),
                 (DateFormat.US_SHORT, QT_TRANSLATE_NOOP("Preferences", "US short (mm/dd)")),
                 (DateFormat.ISO, QT_TRANSLATE_NOOP("Preferences", "ISO (yyyy-mm-dd)"))),
        tooltip=QT_TRANSLATE_NOOP("Preferences",
                                  "The layout every date in the application is shown in.")))
    SettingsRegistry.register(SettingDescriptor(
        key=RowPadding.SETTINGS_KEY,
        page=QT_TRANSLATE_NOOP("Preferences", "Interface"),
        label=QT_TRANSLATE_NOOP("Preferences", "Table row padding"),
        type=SettingType.Choice, default=RowPadding.DEFAULT,
        options=((RowPadding.NONE, QT_TRANSLATE_NOOP("Preferences", "None (densest)")),
                 (RowPadding.NORMAL, QT_TRANSLATE_NOOP("Preferences", "Normal")),
                 (RowPadding.ROOMY, QT_TRANSLATE_NOOP("Preferences", "Roomy"))),
        tooltip=QT_TRANSLATE_NOOP("Preferences",
                                  "How much air every table and tree row keeps around its text. The row always "
                                  "follows the font; this only sets what is added on top of it.")))
    SettingsRegistry.register(SettingDescriptor(
        key=JalIcons.INDENT_KEY,
        page=QT_TRANSLATE_NOOP("Preferences", "Interface"),
        label=QT_TRANSLATE_NOOP("Preferences", "Align rows by icons"),
        type=SettingType.Boolean, default=JalIcons.INDENT_DEFAULT,
        tooltip=QT_TRANSLATE_NOOP("Preferences",
                                  "Keep the place of an icon on the rows that have none, so that the names of a "
                                  "list start at one and the same place. Switch it off to give that space back to "
                                  "the text where few elements carry a picture.")))
    SettingsRegistry.register(SettingDescriptor(
        key="ApiKey_TronGrid",
        page=QT_TRANSLATE_NOOP("Preferences", "Blockchain"),
        label=QT_TRANSLATE_NOOP("Preferences", "TronGrid API key"),
        tooltip=QT_TRANSLATE_NOOP("Preferences",
                                  "Required to fetch Tron (TRX/TRC-20) transactions. A free key allows 15 requests "
                                  "per second and 100000 requests per day; without a key TronGrid rejects almost "
                                  "every request.")))
    SettingsRegistry.register(SettingDescriptor(
        key="ApiKey_Etherscan",
        page=QT_TRANSLATE_NOOP("Preferences", "Blockchain"),
        label=QT_TRANSLATE_NOOP("Preferences", "Etherscan API key"),
        tooltip=QT_TRANSLATE_NOOP("Preferences",
                                  "Required to fetch Ethereum and Arbitrum (ETH/ERC-20) transactions. Etherscan's V2 "
                                  "API uses one key for every supported chain; a free key allows 5 requests per "
                                  "second and 100000 requests per day.")))
    SettingsRegistry.register(SettingDescriptor(
        key="ApiKey_Routescan",
        page=QT_TRANSLATE_NOOP("Preferences", "Blockchain"),
        label=QT_TRANSLATE_NOOP("Preferences", "Routescan API key"),
        tooltip=QT_TRANSLATE_NOOP("Preferences",
                                  "Required to fetch Avalanche C-chain (AVAX/ERC-20) transactions. Etherscan serves "
                                  "that chain on a paid tier only, so Routescan is used instead; a free key allows "
                                  "5 requests per second and 100000 requests per day.")))
    SettingsRegistry.register(SettingDescriptor(
        key="ApiKey_Helius",
        page=QT_TRANSLATE_NOOP("Preferences", "Blockchain"),
        label=QT_TRANSLATE_NOOP("Preferences", "Helius API key"),
        tooltip=QT_TRANSLATE_NOOP("Preferences",
                                  "Required to fetch Solana (SOL/SPL) transactions. Helius returns transactions "
                                  "already parsed, which a plain Solana node does not; its free plan allows "
                                  "1000000 credits per month.")))
    SettingsRegistry.register(SettingDescriptor(
        key="TokenDustThreshold",
        page=QT_TRANSLATE_NOOP("Preferences", "Blockchain"),
        label=QT_TRANSLATE_NOOP("Preferences", "Dust airdrop threshold"), default='1',
        tooltip=QT_TRANSLATE_NOOP("Preferences",
                                  "An incoming token transfer that is worth less than this value in account "
                                  "currency, and comes from an address you never dealt with, is treated as an "
                                  "unsolicited airdrop and is not imported.")))


_register_builtin_settings()
