from zoneinfo import available_timezones
from PySide6.QtCore import QLocale, QTimeZone, QTranslator, Slot
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
from jal.db.account import JalAccount
from jal.db.country import JalCountry
from jal.db.currency import CurrencyChoice
from jal.db.db import JalDB
from jal.db.residence import JalResidence
from jal.db.settings import JalSettings
from jal.ui.ui_first_start_dlg import Ui_FirstStartDialog


# ----------------------------------------------------------------------------------------------------------------------
# What the settings of the computer tell about its user
class SystemGuess:
    @staticmethod
    def language() -> str:
        return QLocale().name()[:2]

    @staticmethod
    def timezone() -> str:
        return QTimeZone.systemTimeZoneId().data().decode()

    # 2-letter code or ''. The clock goes first: people abroad often keep the locale of another country.
    @classmethod
    def country(cls) -> str:
        for territory in (QTimeZone(cls.timezone().encode()).territory(), QLocale.system().territory()):
            code = QLocale.territoryToCode(territory).lower()
            if len(code) == 2:     # a region of the world has digits instead
                return code
        return ''

    # ISO code of the currency used in the country or ''
    @staticmethod
    def currency(country_code: str) -> str:
        territory = QLocale.codeToTerritory(country_code.upper())
        if territory == QLocale.Country.AnyCountry:
            return ''
        return QLocale(QLocale.Language.AnyLanguage, territory).currencySymbol(QLocale.CurrencySymbolFormat.CurrencyIsoCode)


# ----------------------------------------------------------------------------------------------------------------------
# Asks the user of a new ledger for the language, country, currency and timezone. Nothing is written without 'Save'.
class FirstStartDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ui = Ui_FirstStartDialog()
        self.ui.setupUi(self)
        self._translator = QTranslator(self)
        self._currency_chosen = False      # by the user, so it doesn't follow the country anymore

        languages = JalSettings().languages()
        for code in languages:
            self.ui.LanguageCombo.addItem(self._language_name(code), code)
        language = SystemGuess.language()
        self.ui.LanguageCombo.setCurrentIndex(languages.index(language) if language in languages else 0)
        self.ui.TimezoneCombo.addItems([''] + sorted(available_timezones()))
        self.ui.TimezoneCombo.setCurrentText(SystemGuess.timezone())
        self._change_language()
        self.ui.CountryCombo.setCurrentIndex(self._find_country(SystemGuess.country()))
        self._country_changed()

        self.ui.LanguageCombo.currentIndexChanged.connect(self._change_language)
        self.ui.CountryCombo.currentIndexChanged.connect(self._country_changed)
        self.ui.CurrencyCombo.currentIndexChanged.connect(self._update_state)
        self.ui.CurrencyCombo.activated.connect(self._currency_picked)   # by the user only
        self.ui.SaveBtn.clicked.connect(self.accept)
        self.ui.SkipBtn.clicked.connect(self.reject)

    # Shows the window if the ledger is new. Returns True if the user gave the answers.
    @classmethod
    def ask(cls) -> bool:
        if not JalResidence.is_initial() or JalAccount.any_exists():
            return False
        return cls().exec() == QDialog.Accepted

    # Its own name without a country: Qt calls plain 'en' American English
    @staticmethod
    def _language_name(code: str) -> str:
        return QLocale(QLocale(code).language(), QLocale.Script.AnyScript, QLocale.Country.World).nativeLanguageName().capitalize()

    def _find_country(self, code: str) -> int:
        return next((i for i in range(self.ui.CountryCombo.count()) if self.ui.CountryCombo.itemData(i)[1] == code), -1)

    # Puts the window and its lists into the chosen language and keeps what is selected
    @Slot()
    def _change_language(self):
        language = self.ui.LanguageCombo.currentData()
        QApplication.removeTranslator(self._translator)
        if self._translator.load(f"{JalSettings.path(JalDB.PATH_LANG)}{language}.qm"):
            QApplication.installTranslator(self._translator)
        self.ui.retranslateUi(self)
        countries = [(name, (country_id, code)) for country_id, code, name in JalCountry.choices(language)]
        currencies = [(f"{code} · {name}", (code, rates)) for code, name, rates in CurrencyChoice.choices(language)]
        for combo, items in ((self.ui.CountryCombo, countries), (self.ui.CurrencyCombo, currencies)):
            selected = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for text, data in items:
                combo.addItem(text, data)
            combo.setCurrentIndex(next((i for i, x in enumerate(items) if x[1] == selected), -1))
            combo.blockSignals(False)
        self._update_state()

    @Slot()
    def _country_changed(self):
        country = self.ui.CountryCombo.currentData()
        if country and not self._currency_chosen:
            code = SystemGuess.currency(country[1])
            combo = self.ui.CurrencyCombo
            combo.setCurrentIndex(next((i for i in range(combo.count()) if combo.itemData(i)[0] == code), -1))
        self._update_state()

    @Slot()
    def _currency_picked(self):
        self._currency_chosen = True

    @Slot()
    def _update_state(self):
        currency = self.ui.CurrencyCombo.currentData()
        self.ui.NoRatesLbl.setVisible(bool(currency) and not currency[1])
        self.ui.SaveBtn.setEnabled(bool(currency) and bool(self.ui.CountryCombo.currentData()))

    def accept(self) -> None:
        try:
            with JalDB().transaction():
                JalSettings().setLanguage(self.ui.LanguageCombo.currentData())
                currency_id = CurrencyChoice().provide(self.ui.CurrencyCombo.currentData()[0])
                if not currency_id or not JalResidence.state(currency_id, self.ui.CountryCombo.currentData()[0],
                                                             self.ui.TimezoneCombo.currentText()):
                    raise RuntimeError("The facts of the ledger weren't written")
        except RuntimeError:
            QMessageBox.critical(self, self.windowTitle(), self.tr("The answers can't be saved"))
            return
        super().accept()

    def done(self, result) -> None:
        QApplication.removeTranslator(self._translator)
        super().done(result)
