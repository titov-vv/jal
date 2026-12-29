# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'operations_widget.ui'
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
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QSpacerItem, QSplitter,
    QTableView, QTreeView, QVBoxLayout, QWidget)

from jal.widgets.account_select import CurrencyComboBox
from jal.widgets.custom.date_range_selector import DateRangeSelector
from jal.widgets.custom.treeview_with_footer import TreeViewWithFooter
from jal.widgets.custom.valuation_note import ValuationNote
from jal.widgets.operations_tabs import JalOperationsTabs

class Ui_OperationsWidget(object):
    def setupUi(self, OperationsWidget):
        if not OperationsWidget.objectName():
            OperationsWidget.setObjectName(u"OperationsWidget")
        OperationsWidget.resize(1232, 552)
        self.verticalLayout_4 = QVBoxLayout(OperationsWidget)
        self.verticalLayout_4.setObjectName(u"verticalLayout_4")
        self.verticalLayout_4.setContentsMargins(0, 0, 0, 0)
        self.PeriodBar = QWidget(OperationsWidget)
        self.PeriodBar.setObjectName(u"PeriodBar")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.PeriodBar.sizePolicy().hasHeightForWidth())
        self.PeriodBar.setSizePolicy(sizePolicy)
        self.periodBarLayout = QHBoxLayout(self.PeriodBar)
        self.periodBarLayout.setObjectName(u"periodBarLayout")
        self.periodBarLayout.setContentsMargins(6, 6, 6, 6)
        self.DateRange = DateRangeSelector(self.PeriodBar)
        self.DateRange.setObjectName(u"DateRange")
        self.DateRange.setProperty(u"ItemsList", u"week;month;quarter;year;all")

        self.periodBarLayout.addWidget(self.DateRange)

        self.CurrencyLbl = QLabel(self.PeriodBar)
        self.CurrencyLbl.setObjectName(u"CurrencyLbl")

        self.periodBarLayout.addWidget(self.CurrencyLbl)

        self.CurrencyCombo = CurrencyComboBox(self.PeriodBar)
        self.CurrencyCombo.setObjectName(u"CurrencyCombo")

        self.periodBarLayout.addWidget(self.CurrencyCombo)

        self.SearchLbl = QLabel(self.PeriodBar)
        self.SearchLbl.setObjectName(u"SearchLbl")

        self.periodBarLayout.addWidget(self.SearchLbl)

        self.SearchString = QLineEdit(self.PeriodBar)
        self.SearchString.setObjectName(u"SearchString")
        self.SearchString.setClearButtonEnabled(True)

        self.periodBarLayout.addWidget(self.SearchString)

        self.FoldBtn = QPushButton(self.PeriodBar)
        self.FoldBtn.setObjectName(u"FoldBtn")
        self.FoldBtn.setCheckable(True)

        self.periodBarLayout.addWidget(self.FoldBtn)

        self.periodBarSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.periodBarLayout.addItem(self.periodBarSpacer)

        self.ResetAccountBtn = QPushButton(self.PeriodBar)
        self.ResetAccountBtn.setObjectName(u"ResetAccountBtn")
        self.ResetAccountBtn.setVisible(False)

        self.periodBarLayout.addWidget(self.ResetAccountBtn)


        self.verticalLayout_4.addWidget(self.PeriodBar)

        self.BalanceOperationsSplitter = QSplitter(OperationsWidget)
        self.BalanceOperationsSplitter.setObjectName(u"BalanceOperationsSplitter")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(0)
        sizePolicy1.setHeightForWidth(self.BalanceOperationsSplitter.sizePolicy().hasHeightForWidth())
        self.BalanceOperationsSplitter.setSizePolicy(sizePolicy1)
        self.BalanceOperationsSplitter.setOrientation(Qt.Orientation.Horizontal)
        self.BalanceBox = QGroupBox(self.BalanceOperationsSplitter)
        self.BalanceBox.setObjectName(u"BalanceBox")
        sizePolicy2 = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        sizePolicy2.setHorizontalStretch(0)
        sizePolicy2.setVerticalStretch(0)
        sizePolicy2.setHeightForWidth(self.BalanceBox.sizePolicy().hasHeightForWidth())
        self.BalanceBox.setSizePolicy(sizePolicy2)
        self.verticalLayout = QVBoxLayout(self.BalanceBox)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.verticalLayout.setContentsMargins(0, 0, 0, 0)
        self.BalancesTreeView = TreeViewWithFooter(self.BalanceBox)
        self.BalancesTreeView.setObjectName(u"BalancesTreeView")

        self.verticalLayout.addWidget(self.BalancesTreeView)

        self.BalancesNote = ValuationNote(self.BalanceBox)
        self.BalancesNote.setObjectName(u"BalancesNote")
        self.BalancesNote.setVisible(False)
        self.BalancesNote.setWordWrap(True)

        self.verticalLayout.addWidget(self.BalancesNote)

        self.BalanceOperationsSplitter.addWidget(self.BalanceBox)
        self.OperationsBox = QGroupBox(self.BalanceOperationsSplitter)
        self.OperationsBox.setObjectName(u"OperationsBox")
        sizePolicy3 = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        sizePolicy3.setHorizontalStretch(4)
        sizePolicy3.setVerticalStretch(0)
        sizePolicy3.setHeightForWidth(self.OperationsBox.sizePolicy().hasHeightForWidth())
        self.OperationsBox.setSizePolicy(sizePolicy3)
        self.OperationsBox.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
        self.verticalLayout_2 = QVBoxLayout(self.OperationsBox)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.verticalLayout_2.setContentsMargins(0, 0, 0, 0)
        self.OperationsDetailsSplitter = QSplitter(self.OperationsBox)
        self.OperationsDetailsSplitter.setObjectName(u"OperationsDetailsSplitter")
        self.OperationsDetailsSplitter.setOrientation(Qt.Orientation.Vertical)
        self.PositionsOperationsSplitter = QSplitter(self.OperationsDetailsSplitter)
        self.PositionsOperationsSplitter.setObjectName(u"PositionsOperationsSplitter")
        sizePolicy4 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy4.setHorizontalStretch(0)
        sizePolicy4.setVerticalStretch(4)
        sizePolicy4.setHeightForWidth(self.PositionsOperationsSplitter.sizePolicy().hasHeightForWidth())
        self.PositionsOperationsSplitter.setSizePolicy(sizePolicy4)
        self.PositionsOperationsSplitter.setOrientation(Qt.Orientation.Vertical)
        self.PositionsOperationsSplitter.setChildrenCollapsible(False)
        self.PositionsPane = QWidget(self.PositionsOperationsSplitter)
        self.PositionsPane.setObjectName(u"PositionsPane")
        self.PositionsPane.setVisible(False)
        sizePolicy5 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy5.setHorizontalStretch(0)
        sizePolicy5.setVerticalStretch(1)
        sizePolicy5.setHeightForWidth(self.PositionsPane.sizePolicy().hasHeightForWidth())
        self.PositionsPane.setSizePolicy(sizePolicy5)
        self.positionsPaneLayout = QHBoxLayout(self.PositionsPane)
        self.positionsPaneLayout.setObjectName(u"positionsPaneLayout")
        self.positionsPaneLayout.setContentsMargins(0, 0, 10, 0)
        self.PositionsTreeView = QTreeView(self.PositionsPane)
        self.PositionsTreeView.setObjectName(u"PositionsTreeView")
        self.PositionsTreeView.setAlternatingRowColors(True)
        self.PositionsTreeView.setAllColumnsShowFocus(True)

        self.positionsPaneLayout.addWidget(self.PositionsTreeView)

        self.PositionsButtons = QFrame(self.PositionsPane)
        self.PositionsButtons.setObjectName(u"PositionsButtons")
        sizePolicy6 = QSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        sizePolicy6.setHorizontalStretch(0)
        sizePolicy6.setVerticalStretch(0)
        sizePolicy6.setHeightForWidth(self.PositionsButtons.sizePolicy().hasHeightForWidth())
        self.PositionsButtons.setSizePolicy(sizePolicy6)
        self.positionsButtonsLayout = QVBoxLayout(self.PositionsButtons)
        self.positionsButtonsLayout.setObjectName(u"positionsButtonsLayout")
        self.PositionsCollapseBtn = QPushButton(self.PositionsButtons)
        self.PositionsCollapseBtn.setObjectName(u"PositionsCollapseBtn")
        self.PositionsCollapseBtn.setMinimumSize(QSize(46, 0))

        self.positionsButtonsLayout.addWidget(self.PositionsCollapseBtn)

        self.positionsButtonsSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.positionsButtonsLayout.addItem(self.positionsButtonsSpacer)


        self.positionsPaneLayout.addWidget(self.PositionsButtons)

        self.PositionsOperationsSplitter.addWidget(self.PositionsPane)
        self.OperationsPane = QWidget(self.PositionsOperationsSplitter)
        self.OperationsPane.setObjectName(u"OperationsPane")
        sizePolicy7 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy7.setHorizontalStretch(0)
        sizePolicy7.setVerticalStretch(2)
        sizePolicy7.setHeightForWidth(self.OperationsPane.sizePolicy().hasHeightForWidth())
        self.OperationsPane.setSizePolicy(sizePolicy7)
        self.operationsPaneLayout = QHBoxLayout(self.OperationsPane)
        self.operationsPaneLayout.setObjectName(u"operationsPaneLayout")
        self.operationsPaneLayout.setContentsMargins(0, 0, 10, 0)
        self.operationsListLayout = QVBoxLayout()
        self.operationsListLayout.setObjectName(u"operationsListLayout")
        self.SearchOfferFrame = QFrame(self.OperationsPane)
        self.SearchOfferFrame.setObjectName(u"SearchOfferFrame")
        self.SearchOfferFrame.setVisible(False)
        sizePolicy8 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy8.setHorizontalStretch(0)
        sizePolicy8.setVerticalStretch(0)
        sizePolicy8.setHeightForWidth(self.SearchOfferFrame.sizePolicy().hasHeightForWidth())
        self.SearchOfferFrame.setSizePolicy(sizePolicy8)
        self.SearchOfferFrame.setFrameShape(QFrame.Shape.StyledPanel)
        self.searchOfferLayout = QVBoxLayout(self.SearchOfferFrame)
        self.searchOfferLayout.setObjectName(u"searchOfferLayout")
        self.searchOfferTopSpacer = QSpacerItem(20, 20, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.searchOfferLayout.addItem(self.searchOfferTopSpacer)

        self.SearchOfferLbl = QLabel(self.SearchOfferFrame)
        self.SearchOfferLbl.setObjectName(u"SearchOfferLbl")
        self.SearchOfferLbl.setWordWrap(True)
        self.SearchOfferLbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.searchOfferLayout.addWidget(self.SearchOfferLbl)

        self.searchOfferButtonsLayout = QHBoxLayout()
        self.searchOfferButtonsLayout.setObjectName(u"searchOfferButtonsLayout")
        self.searchOfferLeftSpacer = QSpacerItem(20, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.searchOfferButtonsLayout.addItem(self.searchOfferLeftSpacer)

        self.SearchAllDatesBtn = QPushButton(self.SearchOfferFrame)
        self.SearchAllDatesBtn.setObjectName(u"SearchAllDatesBtn")

        self.searchOfferButtonsLayout.addWidget(self.SearchAllDatesBtn)

        self.searchOfferRightSpacer = QSpacerItem(20, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.searchOfferButtonsLayout.addItem(self.searchOfferRightSpacer)


        self.searchOfferLayout.addLayout(self.searchOfferButtonsLayout)

        self.searchOfferBottomSpacer = QSpacerItem(20, 20, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.searchOfferLayout.addItem(self.searchOfferBottomSpacer)


        self.operationsListLayout.addWidget(self.SearchOfferFrame)

        self.FirstStepsFrame = QFrame(self.OperationsPane)
        self.FirstStepsFrame.setObjectName(u"FirstStepsFrame")
        sizePolicy8.setHeightForWidth(self.FirstStepsFrame.sizePolicy().hasHeightForWidth())
        self.FirstStepsFrame.setSizePolicy(sizePolicy8)
        self.FirstStepsFrame.setFrameShape(QFrame.Shape.StyledPanel)
        self.firstStepsLayout = QVBoxLayout(self.FirstStepsFrame)
        self.firstStepsLayout.setObjectName(u"firstStepsLayout")
        self.firstStepsTopSpacer = QSpacerItem(20, 20, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.firstStepsLayout.addItem(self.firstStepsTopSpacer)

        self.NoAccountsLbl = QLabel(self.FirstStepsFrame)
        self.NoAccountsLbl.setObjectName(u"NoAccountsLbl")
        self.NoAccountsLbl.setWordWrap(True)
        self.NoAccountsLbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.firstStepsLayout.addWidget(self.NoAccountsLbl)

        self.NoOperationsLbl = QLabel(self.FirstStepsFrame)
        self.NoOperationsLbl.setObjectName(u"NoOperationsLbl")
        self.NoOperationsLbl.setWordWrap(True)
        self.NoOperationsLbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.firstStepsLayout.addWidget(self.NoOperationsLbl)

        self.firstStepsButtonsLayout = QHBoxLayout()
        self.firstStepsButtonsLayout.setObjectName(u"firstStepsButtonsLayout")
        self.firstStepsLeftSpacer = QSpacerItem(20, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.firstStepsButtonsLayout.addItem(self.firstStepsLeftSpacer)

        self.CreateAccountBtn = QPushButton(self.FirstStepsFrame)
        self.CreateAccountBtn.setObjectName(u"CreateAccountBtn")

        self.firstStepsButtonsLayout.addWidget(self.CreateAccountBtn)

        self.OpeningBalanceBtn = QPushButton(self.FirstStepsFrame)
        self.OpeningBalanceBtn.setObjectName(u"OpeningBalanceBtn")

        self.firstStepsButtonsLayout.addWidget(self.OpeningBalanceBtn)

        self.ImportStatementBtn = QPushButton(self.FirstStepsFrame)
        self.ImportStatementBtn.setObjectName(u"ImportStatementBtn")

        self.firstStepsButtonsLayout.addWidget(self.ImportStatementBtn)

        self.firstStepsRightSpacer = QSpacerItem(20, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.firstStepsButtonsLayout.addItem(self.firstStepsRightSpacer)


        self.firstStepsLayout.addLayout(self.firstStepsButtonsLayout)

        self.firstStepsBottomSpacer = QSpacerItem(20, 20, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.firstStepsLayout.addItem(self.firstStepsBottomSpacer)


        self.operationsListLayout.addWidget(self.FirstStepsFrame)

        self.OperationsTableView = QTableView(self.OperationsPane)
        self.OperationsTableView.setObjectName(u"OperationsTableView")
        sizePolicy8.setHeightForWidth(self.OperationsTableView.sizePolicy().hasHeightForWidth())
        self.OperationsTableView.setSizePolicy(sizePolicy8)
        self.OperationsTableView.setAlternatingRowColors(True)
        self.OperationsTableView.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.OperationsTableView.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.OperationsTableView.setWordWrap(False)
        self.OperationsTableView.verticalHeader().setVisible(False)
        self.OperationsTableView.verticalHeader().setMinimumSectionSize(20)

        self.operationsListLayout.addWidget(self.OperationsTableView)


        self.operationsPaneLayout.addLayout(self.operationsListLayout)

        self.OperationsPaneButtons = QFrame(self.OperationsPane)
        self.OperationsPaneButtons.setObjectName(u"OperationsPaneButtons")
        sizePolicy6.setHeightForWidth(self.OperationsPaneButtons.sizePolicy().hasHeightForWidth())
        self.OperationsPaneButtons.setSizePolicy(sizePolicy6)
        self.operationsPaneButtonsLayout = QVBoxLayout(self.OperationsPaneButtons)
        self.operationsPaneButtonsLayout.setObjectName(u"operationsPaneButtonsLayout")
        self.OperationsCollapseBtn = QPushButton(self.OperationsPaneButtons)
        self.OperationsCollapseBtn.setObjectName(u"OperationsCollapseBtn")
        self.OperationsCollapseBtn.setMinimumSize(QSize(46, 0))

        self.operationsPaneButtonsLayout.addWidget(self.OperationsCollapseBtn)

        self.operationsPaneButtonsSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.operationsPaneButtonsLayout.addItem(self.operationsPaneButtonsSpacer)

        self.DetailsToggleBtn = QPushButton(self.OperationsPaneButtons)
        self.DetailsToggleBtn.setObjectName(u"DetailsToggleBtn")
        self.DetailsToggleBtn.setMinimumSize(QSize(46, 0))
        self.DetailsToggleBtn.setCheckable(True)
        self.DetailsToggleBtn.setChecked(True)

        self.operationsPaneButtonsLayout.addWidget(self.DetailsToggleBtn)


        self.operationsPaneLayout.addWidget(self.OperationsPaneButtons)

        self.PositionsOperationsSplitter.addWidget(self.OperationsPane)
        self.OperationsDetailsSplitter.addWidget(self.PositionsOperationsSplitter)
        self.OperationDetails = QFrame(self.OperationsDetailsSplitter)
        self.OperationDetails.setObjectName(u"OperationDetails")
        sizePolicy9 = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        sizePolicy9.setHorizontalStretch(0)
        sizePolicy9.setVerticalStretch(1)
        sizePolicy9.setHeightForWidth(self.OperationDetails.sizePolicy().hasHeightForWidth())
        self.OperationDetails.setSizePolicy(sizePolicy9)
        self.OperationDetails.setMinimumSize(QSize(0, 100))
        self.OperationDetails.setFrameShape(QFrame.Shape.StyledPanel)
        self.horizontalLayout_4 = QHBoxLayout(self.OperationDetails)
        self.horizontalLayout_4.setObjectName(u"horizontalLayout_4")
        self.OperationsTabs = JalOperationsTabs(self.OperationDetails)
        self.OperationsTabs.setObjectName(u"OperationsTabs")
        sizePolicy2.setHeightForWidth(self.OperationsTabs.sizePolicy().hasHeightForWidth())
        self.OperationsTabs.setSizePolicy(sizePolicy2)

        self.horizontalLayout_4.addWidget(self.OperationsTabs)

        self.OperationsButtons = QFrame(self.OperationDetails)
        self.OperationsButtons.setObjectName(u"OperationsButtons")
        sizePolicy6.setHeightForWidth(self.OperationsButtons.sizePolicy().hasHeightForWidth())
        self.OperationsButtons.setSizePolicy(sizePolicy6)
        self.verticalLayout_3 = QVBoxLayout(self.OperationsButtons)
        self.verticalLayout_3.setObjectName(u"verticalLayout_3")
        self.NewOperationBtn = QPushButton(self.OperationsButtons)
        self.NewOperationBtn.setObjectName(u"NewOperationBtn")

        self.verticalLayout_3.addWidget(self.NewOperationBtn)

        self.CopyOperationBtn = QPushButton(self.OperationsButtons)
        self.CopyOperationBtn.setObjectName(u"CopyOperationBtn")

        self.verticalLayout_3.addWidget(self.CopyOperationBtn)

        self.DeleteOperationBtn = QPushButton(self.OperationsButtons)
        self.DeleteOperationBtn.setObjectName(u"DeleteOperationBtn")

        self.verticalLayout_3.addWidget(self.DeleteOperationBtn)

        self.verticalSpacer_4 = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.verticalLayout_3.addItem(self.verticalSpacer_4)


        self.horizontalLayout_4.addWidget(self.OperationsButtons)

        self.OperationsDetailsSplitter.addWidget(self.OperationDetails)

        self.verticalLayout_2.addWidget(self.OperationsDetailsSplitter)

        self.BalanceOperationsSplitter.addWidget(self.OperationsBox)

        self.verticalLayout_4.addWidget(self.BalanceOperationsSplitter)

#if QT_CONFIG(shortcut)
        self.CurrencyLbl.setBuddy(self.CurrencyCombo)
        self.SearchLbl.setBuddy(self.SearchString)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.DateRange, self.CurrencyCombo)
        QWidget.setTabOrder(self.CurrencyCombo, self.SearchString)
        QWidget.setTabOrder(self.SearchString, self.FoldBtn)
        QWidget.setTabOrder(self.FoldBtn, self.ResetAccountBtn)
        QWidget.setTabOrder(self.ResetAccountBtn, self.BalancesTreeView)
        QWidget.setTabOrder(self.BalancesTreeView, self.PositionsTreeView)
        QWidget.setTabOrder(self.PositionsTreeView, self.PositionsCollapseBtn)
        QWidget.setTabOrder(self.PositionsCollapseBtn, self.CreateAccountBtn)
        QWidget.setTabOrder(self.CreateAccountBtn, self.OpeningBalanceBtn)
        QWidget.setTabOrder(self.OpeningBalanceBtn, self.ImportStatementBtn)
        QWidget.setTabOrder(self.ImportStatementBtn, self.SearchAllDatesBtn)
        QWidget.setTabOrder(self.SearchAllDatesBtn, self.OperationsTableView)
        QWidget.setTabOrder(self.OperationsTableView, self.OperationsCollapseBtn)
        QWidget.setTabOrder(self.OperationsCollapseBtn, self.DetailsToggleBtn)
        QWidget.setTabOrder(self.DetailsToggleBtn, self.OperationsTabs)
        QWidget.setTabOrder(self.OperationsTabs, self.NewOperationBtn)
        QWidget.setTabOrder(self.NewOperationBtn, self.CopyOperationBtn)
        QWidget.setTabOrder(self.CopyOperationBtn, self.DeleteOperationBtn)

        self.retranslateUi(OperationsWidget)

        QMetaObject.connectSlotsByName(OperationsWidget)
    # setupUi

    def retranslateUi(self, OperationsWidget):
        OperationsWidget.setWindowTitle(QCoreApplication.translate("OperationsWidget", u"Operations & Balances", None))
        self.CurrencyLbl.setText(QCoreApplication.translate("OperationsWidget", u"C&urrency:", None))
        self.SearchLbl.setText(QCoreApplication.translate("OperationsWidget", u"S&earch:", None))
#if QT_CONFIG(tooltip)
        self.FoldBtn.setToolTip(QCoreApplication.translate("OperationsWidget", u"Show interest and rewards of a month in one row. Click its arrow to see them all.", None))
#endif // QT_CONFIG(tooltip)
        self.FoldBtn.setText(QCoreApplication.translate("OperationsWidget", u"Fold accruals", None))
#if QT_CONFIG(tooltip)
        self.ResetAccountBtn.setToolTip(QCoreApplication.translate("OperationsWidget", u"Show all accounts", None))
#endif // QT_CONFIG(tooltip)
        self.BalanceBox.setTitle(QCoreApplication.translate("OperationsWidget", u"Balances", None))
        self.OperationsBox.setTitle(QCoreApplication.translate("OperationsWidget", u"Operations", None))
#if QT_CONFIG(tooltip)
        self.PositionsCollapseBtn.setToolTip(QCoreApplication.translate("OperationsWidget", u"Hide positions", None))
#endif // QT_CONFIG(tooltip)
        self.PositionsCollapseBtn.setText("")
        self.SearchOfferLbl.setText(QCoreApplication.translate("OperationsWidget", u"Nothing is found in the chosen period.", None))
        self.SearchAllDatesBtn.setText(QCoreApplication.translate("OperationsWidget", u"Search all dates", None))
        self.NoAccountsLbl.setText(QCoreApplication.translate("OperationsWidget", u"There are no accounts yet. Create the first one: a bank account, a card, cash, a broker. A statement of a broker creates its account while it is imported.", None))
        self.NoOperationsLbl.setText(QCoreApplication.translate("OperationsWidget", u"There are no operations yet. Enter what the account holds now, import a statement, or press + to record an operation.", None))
        self.CreateAccountBtn.setText(QCoreApplication.translate("OperationsWidget", u"Create an account...", None))
        self.OpeningBalanceBtn.setText(QCoreApplication.translate("OperationsWidget", u"Enter opening balance", None))
        self.ImportStatementBtn.setText(QCoreApplication.translate("OperationsWidget", u"Import a statement", None))
#if QT_CONFIG(tooltip)
        self.OperationsCollapseBtn.setToolTip(QCoreApplication.translate("OperationsWidget", u"Hide operations", None))
#endif // QT_CONFIG(tooltip)
        self.OperationsCollapseBtn.setText("")
#if QT_CONFIG(tooltip)
        self.DetailsToggleBtn.setToolTip(QCoreApplication.translate("OperationsWidget", u"Show or hide operation details", None))
#endif // QT_CONFIG(tooltip)
        self.DetailsToggleBtn.setText("")
#if QT_CONFIG(tooltip)
        self.NewOperationBtn.setToolTip(QCoreApplication.translate("OperationsWidget", u"New operation", None))
#endif // QT_CONFIG(tooltip)
        self.NewOperationBtn.setText("")
#if QT_CONFIG(tooltip)
        self.CopyOperationBtn.setToolTip(QCoreApplication.translate("OperationsWidget", u"Copy operation", None))
#endif // QT_CONFIG(tooltip)
        self.CopyOperationBtn.setText("")
#if QT_CONFIG(tooltip)
        self.DeleteOperationBtn.setToolTip(QCoreApplication.translate("OperationsWidget", u"Delete operation", None))
#endif // QT_CONFIG(tooltip)
        self.DeleteOperationBtn.setText("")
    # retranslateUi

