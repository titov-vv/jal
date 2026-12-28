# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'first_start_dlg.ui'
##
## Created by: Qt User Interface Compiler version 6.12.1
##
## WARNING! All changes made in this file will be lost when recompiling UI file!
################################################################################

from PySide6.QtCore import (QCoreApplication, QDate, QDateTime, QLocale,
    QMetaObject, QObject, QPoint, QRect,
    QSize, QTime, QUrl, Qt)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QCursor,
    QFont, QFontDatabase, QGradient, QIcon,
    QImage, QKeySequence, QLinearGradient, QPainter,
    QPalette, QPixmap, QRadialGradient, QTransform)
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFormLayout,
    QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QSpacerItem, QWidget)

class Ui_FirstStartDialog(object):
    def setupUi(self, FirstStartDialog):
        if not FirstStartDialog.objectName():
            FirstStartDialog.setObjectName(u"FirstStartDialog")
        FirstStartDialog.resize(520, 310)
        self.formLayout = QFormLayout(FirstStartDialog)
        self.formLayout.setObjectName(u"formLayout")
        self.formLayout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.IntroLbl = QLabel(FirstStartDialog)
        self.IntroLbl.setObjectName(u"IntroLbl")
        self.IntroLbl.setWordWrap(True)

        self.formLayout.setWidget(0, QFormLayout.ItemRole.SpanningRole, self.IntroLbl)

        self.LanguageLbl = QLabel(FirstStartDialog)
        self.LanguageLbl.setObjectName(u"LanguageLbl")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.LanguageLbl)

        self.LanguageCombo = QComboBox(FirstStartDialog)
        self.LanguageCombo.setObjectName(u"LanguageCombo")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.LanguageCombo)

        self.CountryLbl = QLabel(FirstStartDialog)
        self.CountryLbl.setObjectName(u"CountryLbl")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.LabelRole, self.CountryLbl)

        self.CountryCombo = QComboBox(FirstStartDialog)
        self.CountryCombo.setObjectName(u"CountryCombo")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.FieldRole, self.CountryCombo)

        self.CurrencyLbl = QLabel(FirstStartDialog)
        self.CurrencyLbl.setObjectName(u"CurrencyLbl")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.LabelRole, self.CurrencyLbl)

        self.CurrencyCombo = QComboBox(FirstStartDialog)
        self.CurrencyCombo.setObjectName(u"CurrencyCombo")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.FieldRole, self.CurrencyCombo)

        self.NoRatesLbl = QLabel(FirstStartDialog)
        self.NoRatesLbl.setObjectName(u"NoRatesLbl")
        self.NoRatesLbl.setWordWrap(True)

        self.formLayout.setWidget(4, QFormLayout.ItemRole.FieldRole, self.NoRatesLbl)

        self.TimezoneLbl = QLabel(FirstStartDialog)
        self.TimezoneLbl.setObjectName(u"TimezoneLbl")

        self.formLayout.setWidget(5, QFormLayout.ItemRole.LabelRole, self.TimezoneLbl)

        self.TimezoneCombo = QComboBox(FirstStartDialog)
        self.TimezoneCombo.setObjectName(u"TimezoneCombo")

        self.formLayout.setWidget(5, QFormLayout.ItemRole.FieldRole, self.TimezoneCombo)

        self.HintLbl = QLabel(FirstStartDialog)
        self.HintLbl.setObjectName(u"HintLbl")
        self.HintLbl.setWordWrap(True)

        self.formLayout.setWidget(6, QFormLayout.ItemRole.SpanningRole, self.HintLbl)

        self.bottomSpacer = QSpacerItem(20, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.formLayout.setItem(7, QFormLayout.ItemRole.SpanningRole, self.bottomSpacer)

        self.buttonsLayout = QHBoxLayout()
        self.buttonsLayout.setObjectName(u"buttonsLayout")
        self.buttonsSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.buttonsLayout.addItem(self.buttonsSpacer)

        self.SkipBtn = QPushButton(FirstStartDialog)
        self.SkipBtn.setObjectName(u"SkipBtn")
        self.SkipBtn.setAutoDefault(False)

        self.buttonsLayout.addWidget(self.SkipBtn)

        self.SaveBtn = QPushButton(FirstStartDialog)
        self.SaveBtn.setObjectName(u"SaveBtn")

        self.buttonsLayout.addWidget(self.SaveBtn)


        self.formLayout.setLayout(8, QFormLayout.ItemRole.SpanningRole, self.buttonsLayout)

#if QT_CONFIG(shortcut)
        self.LanguageLbl.setBuddy(self.LanguageCombo)
        self.CountryLbl.setBuddy(self.CountryCombo)
        self.CurrencyLbl.setBuddy(self.CurrencyCombo)
        self.TimezoneLbl.setBuddy(self.TimezoneCombo)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.LanguageCombo, self.CountryCombo)
        QWidget.setTabOrder(self.CountryCombo, self.CurrencyCombo)
        QWidget.setTabOrder(self.CurrencyCombo, self.TimezoneCombo)
        QWidget.setTabOrder(self.TimezoneCombo, self.SaveBtn)
        QWidget.setTabOrder(self.SaveBtn, self.SkipBtn)

        self.retranslateUi(FirstStartDialog)

        self.SaveBtn.setDefault(True)


        QMetaObject.connectSlotsByName(FirstStartDialog)
    # setupUi

    def retranslateUi(self, FirstStartDialog):
        FirstStartDialog.setWindowTitle(QCoreApplication.translate("FirstStartDialog", u"Welcome to JAL", None))
        self.IntroLbl.setText(QCoreApplication.translate("FirstStartDialog", u"Where do you live, and in which currency do you want to see your totals? The answers below are a guess from the settings of this computer, please check them.", None))
        self.LanguageLbl.setText(QCoreApplication.translate("FirstStartDialog", u"&Language:", None))
        self.CountryLbl.setText(QCoreApplication.translate("FirstStartDialog", u"&Country:", None))
        self.CurrencyLbl.setText(QCoreApplication.translate("FirstStartDialog", u"C&urrency of totals:", None))
        self.NoRatesLbl.setText(QCoreApplication.translate("FirstStartDialog", u"\u26a0 JAL has no source of rates for this currency: money in other currencies will count as zero in the totals.", None))
        self.TimezoneLbl.setText(QCoreApplication.translate("FirstStartDialog", u"&Timezone:", None))
        self.HintLbl.setText(QCoreApplication.translate("FirstStartDialog", u"JAL will assume that you have lived there since 2000, which matters for tax reports. If you have moved since then, add it in Data \u2192 Residence. More currencies are in Settings \u2192 Preferences \u2192 Currencies.", None))
#if QT_CONFIG(tooltip)
        self.SkipBtn.setToolTip(QCoreApplication.translate("FirstStartDialog", u"JAL will ask again at the next start, until there is an account", None))
#endif // QT_CONFIG(tooltip)
        self.SkipBtn.setText(QCoreApplication.translate("FirstStartDialog", u"Skip", None))
        self.SaveBtn.setText(QCoreApplication.translate("FirstStartDialog", u"Save", None))
    # retranslateUi

