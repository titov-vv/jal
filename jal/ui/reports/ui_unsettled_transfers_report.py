# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'unsettled_transfers_report.ui'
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
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox,
    QDateEdit, QFrame, QGridLayout, QHeaderView,
    QLabel, QLineEdit, QPushButton, QSizePolicy,
    QSpacerItem, QSplitter, QToolButton, QVBoxLayout,
    QWidget)

from jal.widgets.account_select import CurrencyComboBox
from jal.widgets.cost_basis_box import CostBasisBox
from jal.widgets.custom.treeview_with_footer import TreeViewWithFooter

class Ui_UnsettledTransfersWidget(object):
    def setupUi(self, UnsettledTransfersWidget):
        if not UnsettledTransfersWidget.objectName():
            UnsettledTransfersWidget.setObjectName(u"UnsettledTransfersWidget")
        UnsettledTransfersWidget.resize(1329, 500)
        self.verticalLayout = QVBoxLayout(UnsettledTransfersWidget)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.ReportParamsFrame = QFrame(UnsettledTransfersWidget)
        self.ReportParamsFrame.setObjectName(u"ReportParamsFrame")
        self.ReportParamsFrame.setFrameShape(QFrame.Shape.StyledPanel)
        self.gridLayout = QGridLayout(self.ReportParamsFrame)
        self.gridLayout.setObjectName(u"gridLayout")
        self.ReportDate = QDateEdit(self.ReportParamsFrame)
        self.ReportDate.setObjectName(u"ReportDate")
        self.ReportDate.setCalendarPopup(True)
        self.ReportDate.setTimeSpec(Qt.TimeSpec.UTC)

        self.gridLayout.addWidget(self.ReportDate, 0, 0, 1, 1)

        self.ReportCurrencyLbl = QLabel(self.ReportParamsFrame)
        self.ReportCurrencyLbl.setObjectName(u"ReportCurrencyLbl")

        self.gridLayout.addWidget(self.ReportCurrencyLbl, 0, 2, 1, 1)

        self.ReportCurrencyCombo = CurrencyComboBox(self.ReportParamsFrame)
        self.ReportCurrencyCombo.setObjectName(u"ReportCurrencyCombo")

        self.gridLayout.addWidget(self.ReportCurrencyCombo, 0, 3, 1, 1)

        self.BasisGapsCheck = QCheckBox(self.ReportParamsFrame)
        self.BasisGapsCheck.setObjectName(u"BasisGapsCheck")

        self.gridLayout.addWidget(self.BasisGapsCheck, 0, 4, 1, 1)

        self.UnsolicitedCheck = QCheckBox(self.ReportParamsFrame)
        self.UnsolicitedCheck.setObjectName(u"UnsolicitedCheck")

        self.gridLayout.addWidget(self.UnsolicitedCheck, 0, 5, 1, 1)

        self.FilterLbl = QLabel(self.ReportParamsFrame)
        self.FilterLbl.setObjectName(u"FilterLbl")

        self.gridLayout.addWidget(self.FilterLbl, 0, 7, 1, 1)

        self.FilterEdit = QLineEdit(self.ReportParamsFrame)
        self.FilterEdit.setObjectName(u"FilterEdit")
        self.FilterEdit.setClearButtonEnabled(True)

        self.gridLayout.addWidget(self.FilterEdit, 0, 8, 1, 1)

        self.GroupLbl = QLabel(self.ReportParamsFrame)
        self.GroupLbl.setObjectName(u"GroupLbl")

        self.gridLayout.addWidget(self.GroupLbl, 0, 10, 1, 1)

        self.GroupCombo = QComboBox(self.ReportParamsFrame)
        self.GroupCombo.setObjectName(u"GroupCombo")

        self.gridLayout.addWidget(self.GroupCombo, 0, 11, 1, 1)

        self.ReportFrameSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.gridLayout.addItem(self.ReportFrameSpacer, 0, 12, 1, 1)

        self.SettleButton = QPushButton(self.ReportParamsFrame)
        self.SettleButton.setObjectName(u"SettleButton")

        self.gridLayout.addWidget(self.SettleButton, 0, 13, 1, 1)

        self.AssignButton = QPushButton(self.ReportParamsFrame)
        self.AssignButton.setObjectName(u"AssignButton")

        self.gridLayout.addWidget(self.AssignButton, 0, 14, 1, 1)

        self.DustButton = QPushButton(self.ReportParamsFrame)
        self.DustButton.setObjectName(u"DustButton")

        self.gridLayout.addWidget(self.DustButton, 0, 15, 1, 1)

        self.PaymentButton = QPushButton(self.ReportParamsFrame)
        self.PaymentButton.setObjectName(u"PaymentButton")

        self.gridLayout.addWidget(self.PaymentButton, 0, 16, 1, 1)

        self.SaveButton = QPushButton(self.ReportParamsFrame)
        self.SaveButton.setObjectName(u"SaveButton")

        self.gridLayout.addWidget(self.SaveButton, 0, 17, 1, 1)

        self.LegendButton = QToolButton(self.ReportParamsFrame)
        self.LegendButton.setObjectName(u"LegendButton")
        self.LegendButton.setAutoRaise(True)

        self.gridLayout.addWidget(self.LegendButton, 0, 18, 1, 1)

        self.currencyGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.gridLayout.addItem(self.currencyGroupSpacer, 0, 1, 1, 1)

        self.filterGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.gridLayout.addItem(self.filterGroupSpacer, 0, 6, 1, 1)

        self.groupGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.gridLayout.addItem(self.groupGroupSpacer, 0, 9, 1, 1)


        self.verticalLayout.addWidget(self.ReportParamsFrame)

        self.PanelsSplitter = QSplitter(UnsettledTransfersWidget)
        self.PanelsSplitter.setObjectName(u"PanelsSplitter")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(1)
        sizePolicy.setHeightForWidth(self.PanelsSplitter.sizePolicy().hasHeightForWidth())
        self.PanelsSplitter.setSizePolicy(sizePolicy)
        self.PanelsSplitter.setOrientation(Qt.Orientation.Horizontal)
        self.PanelsSplitter.setChildrenCollapsible(False)
        self.SentPanel = QWidget(self.PanelsSplitter)
        self.SentPanel.setObjectName(u"SentPanel")
        self.SentLayout = QVBoxLayout(self.SentPanel)
        self.SentLayout.setObjectName(u"SentLayout")
        self.SentLayout.setContentsMargins(0, 0, 0, 0)
        self.SentLbl = QLabel(self.SentPanel)
        self.SentLbl.setObjectName(u"SentLbl")

        self.SentLayout.addWidget(self.SentLbl)

        self.SentTreeView = TreeViewWithFooter(self.SentPanel)
        self.SentTreeView.setObjectName(u"SentTreeView")
        self.SentTreeView.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.SentTreeView.setAlternatingRowColors(True)
        self.SentTreeView.setRootIsDecorated(False)
        self.SentTreeView.setAllColumnsShowFocus(True)
        self.SentTreeView.header().setStretchLastSection(False)

        self.SentLayout.addWidget(self.SentTreeView)

        self.PanelsSplitter.addWidget(self.SentPanel)
        self.ArrivedPanel = QWidget(self.PanelsSplitter)
        self.ArrivedPanel.setObjectName(u"ArrivedPanel")
        self.ArrivedLayout = QVBoxLayout(self.ArrivedPanel)
        self.ArrivedLayout.setObjectName(u"ArrivedLayout")
        self.ArrivedLayout.setContentsMargins(0, 0, 0, 0)
        self.ArrivedLbl = QLabel(self.ArrivedPanel)
        self.ArrivedLbl.setObjectName(u"ArrivedLbl")

        self.ArrivedLayout.addWidget(self.ArrivedLbl)

        self.ArrivedTreeView = TreeViewWithFooter(self.ArrivedPanel)
        self.ArrivedTreeView.setObjectName(u"ArrivedTreeView")
        self.ArrivedTreeView.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ArrivedTreeView.setAlternatingRowColors(True)
        self.ArrivedTreeView.setRootIsDecorated(False)
        self.ArrivedTreeView.setAllColumnsShowFocus(True)
        self.ArrivedTreeView.header().setStretchLastSection(False)

        self.ArrivedLayout.addWidget(self.ArrivedTreeView)

        self.PanelsSplitter.addWidget(self.ArrivedPanel)

        self.verticalLayout.addWidget(self.PanelsSplitter)

        self.PairFrame = QFrame(UnsettledTransfersWidget)
        self.PairFrame.setObjectName(u"PairFrame")
        self.PairFrame.setFrameShape(QFrame.Shape.StyledPanel)
        self.PairLayout = QGridLayout(self.PairFrame)
        self.PairLayout.setObjectName(u"PairLayout")
        self.PairStatus = QLabel(self.PairFrame)
        self.PairStatus.setObjectName(u"PairStatus")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        sizePolicy1.setHorizontalStretch(1)
        sizePolicy1.setVerticalStretch(0)
        sizePolicy1.setHeightForWidth(self.PairStatus.sizePolicy().hasHeightForWidth())
        self.PairStatus.setSizePolicy(sizePolicy1)
        self.PairStatus.setWordWrap(True)

        self.PairLayout.addWidget(self.PairStatus, 0, 0, 1, 1)

        self.MatchButton = QPushButton(self.PairFrame)
        self.MatchButton.setObjectName(u"MatchButton")

        self.PairLayout.addWidget(self.MatchButton, 0, 1, 1, 1)

        self.SwapButton = QPushButton(self.PairFrame)
        self.SwapButton.setObjectName(u"SwapButton")

        self.PairLayout.addWidget(self.SwapButton, 0, 2, 1, 1)

        self.BridgeButton = QPushButton(self.PairFrame)
        self.BridgeButton.setObjectName(u"BridgeButton")

        self.PairLayout.addWidget(self.BridgeButton, 0, 3, 1, 1)

        self.RefundButton = QPushButton(self.PairFrame)
        self.RefundButton.setObjectName(u"RefundButton")

        self.PairLayout.addWidget(self.RefundButton, 0, 4, 1, 1)

        self.BasisBox = CostBasisBox(self.PairFrame)
        self.BasisBox.setObjectName(u"BasisBox")

        self.PairLayout.addWidget(self.BasisBox, 1, 0, 1, 5)


        self.verticalLayout.addWidget(self.PairFrame)

#if QT_CONFIG(shortcut)
        self.ReportCurrencyLbl.setBuddy(self.ReportCurrencyCombo)
        self.FilterLbl.setBuddy(self.FilterEdit)
        self.GroupLbl.setBuddy(self.GroupCombo)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.ReportDate, self.ReportCurrencyCombo)
        QWidget.setTabOrder(self.ReportCurrencyCombo, self.BasisGapsCheck)
        QWidget.setTabOrder(self.BasisGapsCheck, self.UnsolicitedCheck)
        QWidget.setTabOrder(self.UnsolicitedCheck, self.FilterEdit)
        QWidget.setTabOrder(self.FilterEdit, self.GroupCombo)
        QWidget.setTabOrder(self.GroupCombo, self.SettleButton)
        QWidget.setTabOrder(self.SettleButton, self.AssignButton)
        QWidget.setTabOrder(self.AssignButton, self.DustButton)
        QWidget.setTabOrder(self.DustButton, self.PaymentButton)
        QWidget.setTabOrder(self.PaymentButton, self.SaveButton)
        QWidget.setTabOrder(self.SaveButton, self.LegendButton)
        QWidget.setTabOrder(self.LegendButton, self.SentTreeView)
        QWidget.setTabOrder(self.SentTreeView, self.ArrivedTreeView)
        QWidget.setTabOrder(self.ArrivedTreeView, self.MatchButton)
        QWidget.setTabOrder(self.MatchButton, self.SwapButton)
        QWidget.setTabOrder(self.SwapButton, self.BridgeButton)
        QWidget.setTabOrder(self.BridgeButton, self.RefundButton)

        self.retranslateUi(UnsettledTransfersWidget)

        QMetaObject.connectSlotsByName(UnsettledTransfersWidget)
    # setupUi

    def retranslateUi(self, UnsettledTransfersWidget):
        UnsettledTransfersWidget.setWindowTitle(QCoreApplication.translate("UnsettledTransfersWidget", u"Unsettled transfers", None))
#if QT_CONFIG(tooltip)
        self.ReportDate.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Legs that are still unsettled as of this date", None))
#endif // QT_CONFIG(tooltip)
        self.ReportDate.setDisplayFormat(QCoreApplication.translate("UnsettledTransfersWidget", u"dd/MM/yyyy", None))
        self.ReportCurrencyLbl.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"&Currency:", None))
#if QT_CONFIG(tooltip)
        self.BasisGapsCheck.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Also list settled transfers whose asset arrived with no cost basis", None))
#endif // QT_CONFIG(tooltip)
        self.BasisGapsCheck.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Without cost basis", None))
#if QT_CONFIG(tooltip)
        self.UnsolicitedCheck.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Hide the arrivals nobody sent - poisoning attacks and suspected airdrops, which no settlement will ever pair", None))
#endif // QT_CONFIG(tooltip)
        self.UnsolicitedCheck.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Hide unsolicited", None))
        self.FilterLbl.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"&Filter:", None))
#if QT_CONFIG(tooltip)
        self.FilterEdit.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Show only the legs whose asset, account, counterparty, reference or note contains this text", None))
#endif // QT_CONFIG(tooltip)
        self.FilterEdit.setPlaceholderText(QCoreApplication.translate("UnsettledTransfersWidget", u"asset, account, protocol...", None))
        self.GroupLbl.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"&Group by:", None))
#if QT_CONFIG(tooltip)
        self.GroupCombo.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"File the legs under a common heading, with the money in transit totalled for each", None))
#endif // QT_CONFIG(tooltip)
#if QT_CONFIG(tooltip)
        self.SettleButton.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Settle every leg that its transaction hash or the address it names pairs unambiguously", None))
#endif // QT_CONFIG(tooltip)
        self.SettleButton.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Settle", None))
#if QT_CONFIG(tooltip)
        self.AssignButton.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Name the account or the staked position at the end a leg doesn't know", None))
#endif // QT_CONFIG(tooltip)
        self.AssignButton.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Assign", None))
#if QT_CONFIG(tooltip)
        self.DustButton.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Write off an arrival nobody sent, or every poisoning arrival, as the dust attack it is", None))
#endif // QT_CONFIG(tooltip)
        self.DustButton.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Dust", None))
#if QT_CONFIG(tooltip)
        self.PaymentButton.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Record a money leg as the spending or the income it is", None))
#endif // QT_CONFIG(tooltip)
        self.PaymentButton.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Payment...", None))
        self.SaveButton.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Save...", None))
#if QT_CONFIG(tooltip)
        self.LegendButton.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"What the row colors mean", None))
#endif // QT_CONFIG(tooltip)
        self.LegendButton.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"?", None))
#if QT_CONFIG(tooltip)
        self.SentLbl.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Legs that left an account, and cross-chain sends whose arrival is awaited", None))
#endif // QT_CONFIG(tooltip)
        self.SentLbl.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Sent \u2014 where it arrived isn't known", None))
#if QT_CONFIG(tooltip)
        self.ArrivedLbl.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Legs that landed on an account; already counted there", None))
#endif // QT_CONFIG(tooltip)
        self.ArrivedLbl.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Arrived \u2014 where it came from isn't known", None))
#if QT_CONFIG(tooltip)
        self.MatchButton.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Make the two selected legs one transfer", None))
#endif // QT_CONFIG(tooltip)
        self.MatchButton.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Match", None))
#if QT_CONFIG(tooltip)
        self.SwapButton.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Replace the two selected legs by the swap they are", None))
#endif // QT_CONFIG(tooltip)
        self.SwapButton.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Swap", None))
#if QT_CONFIG(tooltip)
        self.BridgeButton.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Replace the two selected legs by the bridge they are, or find the arrival of the selected cross-chain send", None))
#endif // QT_CONFIG(tooltip)
        self.BridgeButton.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Bridge", None))
#if QT_CONFIG(tooltip)
        self.RefundButton.setToolTip(QCoreApplication.translate("UnsettledTransfersWidget", u"Record the two selected legs as one failed transaction whose fee is what was kept", None))
#endif // QT_CONFIG(tooltip)
        self.RefundButton.setText(QCoreApplication.translate("UnsettledTransfersWidget", u"Refund", None))
    # retranslateUi

