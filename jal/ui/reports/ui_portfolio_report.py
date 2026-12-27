# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'portfolio_report.ui'
##
## Created by: Qt User Interface Compiler version 6.12.0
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
from PySide6.QtWidgets import (QApplication, QComboBox, QDateEdit, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QSizePolicy, QSpacerItem, QTreeView, QVBoxLayout,
    QWidget)

from jal.widgets.account_select import CurrencyComboBox
from jal.widgets.custom.valuation_note import ValuationNote

class Ui_PortfolioWidget(object):
    def setupUi(self, PortfolioWidget):
        if not PortfolioWidget.objectName():
            PortfolioWidget.setObjectName(u"PortfolioWidget")
        PortfolioWidget.resize(1066, 589)
        self.verticalLayout = QVBoxLayout(PortfolioWidget)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.PortfolioParamsFrame = QFrame(PortfolioWidget)
        self.PortfolioParamsFrame.setObjectName(u"PortfolioParamsFrame")
        self.PortfolioParamsFrame.setFrameShape(QFrame.Shape.StyledPanel)
        self.horizontalLayout_8 = QHBoxLayout(self.PortfolioParamsFrame)
        self.horizontalLayout_8.setObjectName(u"horizontalLayout_8")
        self.PortfolioDate = QDateEdit(self.PortfolioParamsFrame)
        self.PortfolioDate.setObjectName(u"PortfolioDate")
        self.PortfolioDate.setDateTime(QDateTime(QDate(2020, 11, 24), QTime(0, 0, 0)))
        self.PortfolioDate.setCalendarPopup(True)
        self.PortfolioDate.setTimeSpec(Qt.TimeSpec.UTC)

        self.horizontalLayout_8.addWidget(self.PortfolioDate)

        self.groupGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_8.addItem(self.groupGroupSpacer)

        self.GroupLbl = QLabel(self.PortfolioParamsFrame)
        self.GroupLbl.setObjectName(u"GroupLbl")

        self.horizontalLayout_8.addWidget(self.GroupLbl)

        self.GroupCombo = QComboBox(self.PortfolioParamsFrame)
        self.GroupCombo.setObjectName(u"GroupCombo")

        self.horizontalLayout_8.addWidget(self.GroupCombo)

        self.currencyGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_8.addItem(self.currencyGroupSpacer)

        self.PortfolioCurrencyLbl = QLabel(self.PortfolioParamsFrame)
        self.PortfolioCurrencyLbl.setObjectName(u"PortfolioCurrencyLbl")

        self.horizontalLayout_8.addWidget(self.PortfolioCurrencyLbl)

        self.PortfolioCurrencyCombo = CurrencyComboBox(self.PortfolioParamsFrame)
        self.PortfolioCurrencyCombo.setObjectName(u"PortfolioCurrencyCombo")

        self.horizontalLayout_8.addWidget(self.PortfolioCurrencyCombo)

        self.accountsGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_8.addItem(self.accountsGroupSpacer)

        self.AccountsLbl = QLabel(self.PortfolioParamsFrame)
        self.AccountsLbl.setObjectName(u"AccountsLbl")

        self.horizontalLayout_8.addWidget(self.AccountsLbl)

        self.AccountsCombo = QComboBox(self.PortfolioParamsFrame)
        self.AccountsCombo.setObjectName(u"AccountsCombo")

        self.horizontalLayout_8.addWidget(self.AccountsCombo)

        self.horizontalSpacer = QSpacerItem(1411, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_8.addItem(self.horizontalSpacer)

        self.SaveButton = QPushButton(self.PortfolioParamsFrame)
        self.SaveButton.setObjectName(u"SaveButton")

        self.horizontalLayout_8.addWidget(self.SaveButton)


        self.verticalLayout.addWidget(self.PortfolioParamsFrame)

        self.PortfolioTreeView = QTreeView(PortfolioWidget)
        self.PortfolioTreeView.setObjectName(u"PortfolioTreeView")
        self.PortfolioTreeView.setAlternatingRowColors(True)
        self.PortfolioTreeView.setUniformRowHeights(True)
        self.PortfolioTreeView.setAnimated(True)
        self.PortfolioTreeView.setAllColumnsShowFocus(True)

        self.verticalLayout.addWidget(self.PortfolioTreeView)

        self.ValuationNoteLbl = ValuationNote(PortfolioWidget)
        self.ValuationNoteLbl.setObjectName(u"ValuationNoteLbl")
        self.ValuationNoteLbl.setVisible(False)
        self.ValuationNoteLbl.setWordWrap(True)

        self.verticalLayout.addWidget(self.ValuationNoteLbl)

#if QT_CONFIG(shortcut)
        self.GroupLbl.setBuddy(self.GroupCombo)
        self.PortfolioCurrencyLbl.setBuddy(self.PortfolioCurrencyCombo)
        self.AccountsLbl.setBuddy(self.AccountsCombo)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.PortfolioDate, self.GroupCombo)
        QWidget.setTabOrder(self.GroupCombo, self.PortfolioCurrencyCombo)
        QWidget.setTabOrder(self.PortfolioCurrencyCombo, self.AccountsCombo)
        QWidget.setTabOrder(self.AccountsCombo, self.SaveButton)
        QWidget.setTabOrder(self.SaveButton, self.PortfolioTreeView)

        self.retranslateUi(PortfolioWidget)

        QMetaObject.connectSlotsByName(PortfolioWidget)
    # setupUi

    def retranslateUi(self, PortfolioWidget):
        PortfolioWidget.setWindowTitle(QCoreApplication.translate("PortfolioWidget", u"Asset portfolio", None))
        self.PortfolioDate.setDisplayFormat(QCoreApplication.translate("PortfolioWidget", u"dd/MM/yyyy", None))
        self.GroupLbl.setText(QCoreApplication.translate("PortfolioWidget", u"&Group by:", None))
        self.PortfolioCurrencyLbl.setText(QCoreApplication.translate("PortfolioWidget", u"&Common currency:", None))
        self.AccountsLbl.setText(QCoreApplication.translate("PortfolioWidget", u"&Accounts:", None))
        self.SaveButton.setText(QCoreApplication.translate("PortfolioWidget", u"Save...", None))
    # retranslateUi

