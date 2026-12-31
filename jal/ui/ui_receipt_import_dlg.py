# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'receipt_import_dlg.ui'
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
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QDateTimeEdit,
    QDialog, QDialogButtonBox, QGridLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QSpacerItem, QSplitter,
    QTableView, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget)

from jal.widgets.receipt_scan_view import ReceiptScanView
from jal.widgets.reference_selector import ReferenceSelectorWidget

class Ui_ImportShopReceiptDlg(object):
    def setupUi(self, ImportShopReceiptDlg):
        if not ImportShopReceiptDlg.objectName():
            ImportShopReceiptDlg.setObjectName(u"ImportShopReceiptDlg")
        ImportShopReceiptDlg.resize(1000, 760)
        self.verticalLayout = QVBoxLayout(ImportShopReceiptDlg)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.ScanSplitter = QSplitter(ImportShopReceiptDlg)
        self.ScanSplitter.setObjectName(u"ScanSplitter")
        self.ScanSplitter.setOrientation(Qt.Orientation.Horizontal)
        self.ScanSplitter.setChildrenCollapsible(False)
        self.FormPane = QWidget(self.ScanSplitter)
        self.FormPane.setObjectName(u"FormPane")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sizePolicy.setHorizontalStretch(2)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.FormPane.sizePolicy().hasHeightForWidth())
        self.FormPane.setSizePolicy(sizePolicy)
        self.FormLayout = QVBoxLayout(self.FormPane)
        self.FormLayout.setObjectName(u"FormLayout")
        self.FormLayout.setContentsMargins(0, 0, 0, 0)
        self.InboxGroup = QGroupBox(self.FormPane)
        self.InboxGroup.setObjectName(u"InboxGroup")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(0)
        sizePolicy1.setHeightForWidth(self.InboxGroup.sizePolicy().hasHeightForWidth())
        self.InboxGroup.setSizePolicy(sizePolicy1)
        self.gridLayout_3 = QGridLayout(self.InboxGroup)
        self.gridLayout_3.setObjectName(u"gridLayout_3")
        self.InboxList = QTableWidget(self.InboxGroup)
        if (self.InboxList.columnCount() < 7):
            self.InboxList.setColumnCount(7)
        __qtablewidgetitem = QTableWidgetItem()
        self.InboxList.setHorizontalHeaderItem(0, __qtablewidgetitem)
        __qtablewidgetitem1 = QTableWidgetItem()
        self.InboxList.setHorizontalHeaderItem(1, __qtablewidgetitem1)
        __qtablewidgetitem2 = QTableWidgetItem()
        self.InboxList.setHorizontalHeaderItem(2, __qtablewidgetitem2)
        __qtablewidgetitem3 = QTableWidgetItem()
        self.InboxList.setHorizontalHeaderItem(3, __qtablewidgetitem3)
        __qtablewidgetitem4 = QTableWidgetItem()
        self.InboxList.setHorizontalHeaderItem(4, __qtablewidgetitem4)
        __qtablewidgetitem5 = QTableWidgetItem()
        self.InboxList.setHorizontalHeaderItem(5, __qtablewidgetitem5)
        __qtablewidgetitem6 = QTableWidgetItem()
        self.InboxList.setHorizontalHeaderItem(6, __qtablewidgetitem6)
        self.InboxList.setObjectName(u"InboxList")
        self.InboxList.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.InboxList.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.InboxList.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.InboxList.setColumnCount(7)
        self.InboxList.horizontalHeader().setStretchLastSection(True)
        self.InboxList.verticalHeader().setVisible(False)
        self.InboxList.verticalHeader().setMinimumSectionSize(20)

        self.gridLayout_3.addWidget(self.InboxList, 0, 0, 7, 1)

        self.InboxLoadBtn = QPushButton(self.InboxGroup)
        self.InboxLoadBtn.setObjectName(u"InboxLoadBtn")

        self.gridLayout_3.addWidget(self.InboxLoadBtn, 0, 1, 1, 1)

        self.InboxRefreshBtn = QPushButton(self.InboxGroup)
        self.InboxRefreshBtn.setObjectName(u"InboxRefreshBtn")

        self.gridLayout_3.addWidget(self.InboxRefreshBtn, 1, 1, 1, 1)

        self.InboxSkipBtn = QPushButton(self.InboxGroup)
        self.InboxSkipBtn.setObjectName(u"InboxSkipBtn")

        self.gridLayout_3.addWidget(self.InboxSkipBtn, 2, 1, 1, 1)

        self.InboxAddFilesBtn = QPushButton(self.InboxGroup)
        self.InboxAddFilesBtn.setObjectName(u"InboxAddFilesBtn")

        self.gridLayout_3.addWidget(self.InboxAddFilesBtn, 3, 1, 1, 1)

        self.InboxReceiveBtn = QPushButton(self.InboxGroup)
        self.InboxReceiveBtn.setObjectName(u"InboxReceiveBtn")

        self.gridLayout_3.addWidget(self.InboxReceiveBtn, 4, 1, 1, 1)

        self.InboxAddReadyBtn = QPushButton(self.InboxGroup)
        self.InboxAddReadyBtn.setObjectName(u"InboxAddReadyBtn")

        self.gridLayout_3.addWidget(self.InboxAddReadyBtn, 5, 1, 1, 1)

        self.inboxButtonsSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.gridLayout_3.addItem(self.inboxButtonsSpacer, 6, 1, 1, 1)

        self.InboxFolderLbl = QLabel(self.InboxGroup)
        self.InboxFolderLbl.setObjectName(u"InboxFolderLbl")
        sizePolicy2 = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sizePolicy2.setHorizontalStretch(0)
        sizePolicy2.setVerticalStretch(0)
        sizePolicy2.setHeightForWidth(self.InboxFolderLbl.sizePolicy().hasHeightForWidth())
        self.InboxFolderLbl.setSizePolicy(sizePolicy2)

        self.gridLayout_3.addWidget(self.InboxFolderLbl, 7, 0, 1, 2)


        self.FormLayout.addWidget(self.InboxGroup)

        self.ReceiptGroup = QGroupBox(self.FormPane)
        self.ReceiptGroup.setObjectName(u"ReceiptGroup")
        sizePolicy3 = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        sizePolicy3.setHorizontalStretch(0)
        sizePolicy3.setVerticalStretch(0)
        sizePolicy3.setHeightForWidth(self.ReceiptGroup.sizePolicy().hasHeightForWidth())
        self.ReceiptGroup.setSizePolicy(sizePolicy3)
        self.gridLayout = QGridLayout(self.ReceiptGroup)
        self.gridLayout.setObjectName(u"gridLayout")
        self.SlipDateTime = QDateTimeEdit(self.ReceiptGroup)
        self.SlipDateTime.setObjectName(u"SlipDateTime")
        self.SlipDateTime.setTimeSpec(Qt.TimeSpec.UTC)

        self.gridLayout.addWidget(self.SlipDateTime, 2, 1, 1, 1)

        self.DateTimeLbl = QLabel(self.ReceiptGroup)
        self.DateTimeLbl.setObjectName(u"DateTimeLbl")

        self.gridLayout.addWidget(self.DateTimeLbl, 1, 1, 1, 1)

        self.CorrespondenceLbl = QLabel(self.ReceiptGroup)
        self.CorrespondenceLbl.setObjectName(u"CorrespondenceLbl")

        self.gridLayout.addWidget(self.CorrespondenceLbl, 3, 3, 1, 1)

        self.PeerEdit = ReferenceSelectorWidget(self.ReceiptGroup)
        self.PeerEdit.setObjectName(u"PeerEdit")

        self.gridLayout.addWidget(self.PeerEdit, 3, 4, 1, 1)

        self.PeerLbl = QLabel(self.ReceiptGroup)
        self.PeerLbl.setObjectName(u"PeerLbl")

        self.gridLayout.addWidget(self.PeerLbl, 3, 0, 1, 1)

        self.SlipShopName = QLineEdit(self.ReceiptGroup)
        self.SlipShopName.setObjectName(u"SlipShopName")
        self.SlipShopName.setEnabled(False)

        self.gridLayout.addWidget(self.SlipShopName, 3, 1, 1, 1)

        self.NoteLbl = QLabel(self.ReceiptGroup)
        self.NoteLbl.setObjectName(u"NoteLbl")

        self.gridLayout.addWidget(self.NoteLbl, 4, 0, 1, 1)

        self.NoteEdit = QLineEdit(self.ReceiptGroup)
        self.NoteEdit.setObjectName(u"NoteEdit")

        self.gridLayout.addWidget(self.NoteEdit, 4, 1, 1, 5)

        self.VerdictLbl = QLabel(self.ReceiptGroup)
        self.VerdictLbl.setObjectName(u"VerdictLbl")

        self.gridLayout.addWidget(self.VerdictLbl, 5, 1, 1, 5)

        self.LinesFooterLayout = QHBoxLayout()
        self.LinesFooterLayout.setObjectName(u"LinesFooterLayout")
        self.AddLineBtn = QPushButton(self.ReceiptGroup)
        self.AddLineBtn.setObjectName(u"AddLineBtn")

        self.LinesFooterLayout.addWidget(self.AddLineBtn)

        self.DeleteLineBtn = QPushButton(self.ReceiptGroup)
        self.DeleteLineBtn.setObjectName(u"DeleteLineBtn")

        self.LinesFooterLayout.addWidget(self.DeleteLineBtn)

        self.linesFooterSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.LinesFooterLayout.addItem(self.linesFooterSpacer)

        self.TotalsLbl = QLabel(self.ReceiptGroup)
        self.TotalsLbl.setObjectName(u"TotalsLbl")

        self.LinesFooterLayout.addWidget(self.TotalsLbl)

        self.DifferenceLbl = QLabel(self.ReceiptGroup)
        self.DifferenceLbl.setObjectName(u"DifferenceLbl")

        self.LinesFooterLayout.addWidget(self.DifferenceLbl)


        self.gridLayout.addLayout(self.LinesFooterLayout, 7, 1, 1, 5)

        self.LinesLbl = QLabel(self.ReceiptGroup)
        self.LinesLbl.setObjectName(u"LinesLbl")
        self.LinesLbl.setAlignment(Qt.AlignmentFlag.AlignLeading|Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignTop)

        self.gridLayout.addWidget(self.LinesLbl, 6, 0, 1, 1)

        self.AccountLbl = QLabel(self.ReceiptGroup)
        self.AccountLbl.setObjectName(u"AccountLbl")

        self.gridLayout.addWidget(self.AccountLbl, 1, 4, 1, 1)

        self.AccountEdit = ReferenceSelectorWidget(self.ReceiptGroup)
        self.AccountEdit.setObjectName(u"AccountEdit")

        self.gridLayout.addWidget(self.AccountEdit, 2, 4, 1, 1)

        self.LinesTableView = QTableView(self.ReceiptGroup)
        self.LinesTableView.setObjectName(u"LinesTableView")
        self.LinesTableView.verticalHeader().setVisible(False)
        self.LinesTableView.verticalHeader().setMinimumSectionSize(20)

        self.gridLayout.addWidget(self.LinesTableView, 6, 1, 1, 5)

        self.AssignCategoryBtn = QPushButton(self.ReceiptGroup)
        self.AssignCategoryBtn.setObjectName(u"AssignCategoryBtn")

        self.gridLayout.addWidget(self.AssignCategoryBtn, 2, 5, 1, 1)

        self.AssignTagBtn = QPushButton(self.ReceiptGroup)
        self.AssignTagBtn.setObjectName(u"AssignTagBtn")

        self.gridLayout.addWidget(self.AssignTagBtn, 3, 5, 1, 1)

        self.accountGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.gridLayout.addItem(self.accountGroupSpacer, 1, 2, 1, 1)


        self.FormLayout.addWidget(self.ReceiptGroup)

        self.ScanSplitter.addWidget(self.FormPane)
        self.ScanView = ReceiptScanView(self.ScanSplitter)
        self.ScanView.setObjectName(u"ScanView")
        sizePolicy4 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy4.setHorizontalStretch(1)
        sizePolicy4.setVerticalStretch(0)
        sizePolicy4.setHeightForWidth(self.ScanView.sizePolicy().hasHeightForWidth())
        self.ScanView.setSizePolicy(sizePolicy4)
        self.ScanView.setMinimumSize(QSize(250, 0))
        self.ScanSplitter.addWidget(self.ScanView)

        self.verticalLayout.addWidget(self.ScanSplitter)

        self.DialogButtonBox = QDialogButtonBox(ImportShopReceiptDlg)
        self.DialogButtonBox.setObjectName(u"DialogButtonBox")
        self.DialogButtonBox.setOrientation(Qt.Orientation.Horizontal)
        self.DialogButtonBox.setStandardButtons(QDialogButtonBox.StandardButton.Close)

        self.verticalLayout.addWidget(self.DialogButtonBox)

#if QT_CONFIG(shortcut)
        self.PeerLbl.setBuddy(self.SlipShopName)
        self.NoteLbl.setBuddy(self.NoteEdit)
        self.LinesLbl.setBuddy(self.LinesTableView)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.InboxList, self.InboxLoadBtn)
        QWidget.setTabOrder(self.InboxLoadBtn, self.InboxRefreshBtn)
        QWidget.setTabOrder(self.InboxRefreshBtn, self.InboxSkipBtn)
        QWidget.setTabOrder(self.InboxSkipBtn, self.InboxAddFilesBtn)
        QWidget.setTabOrder(self.InboxAddFilesBtn, self.InboxReceiveBtn)
        QWidget.setTabOrder(self.InboxReceiveBtn, self.InboxAddReadyBtn)
        QWidget.setTabOrder(self.InboxAddReadyBtn, self.SlipDateTime)
        QWidget.setTabOrder(self.SlipDateTime, self.PeerEdit)
        QWidget.setTabOrder(self.PeerEdit, self.SlipShopName)
        QWidget.setTabOrder(self.SlipShopName, self.AccountEdit)
        QWidget.setTabOrder(self.AccountEdit, self.NoteEdit)
        QWidget.setTabOrder(self.NoteEdit, self.LinesTableView)
        QWidget.setTabOrder(self.LinesTableView, self.AssignCategoryBtn)
        QWidget.setTabOrder(self.AssignCategoryBtn, self.AssignTagBtn)
        QWidget.setTabOrder(self.AssignTagBtn, self.AddLineBtn)
        QWidget.setTabOrder(self.AddLineBtn, self.DeleteLineBtn)
        QWidget.setTabOrder(self.DeleteLineBtn, self.ScanView)
        QWidget.setTabOrder(self.ScanView, self.DialogButtonBox)

        self.retranslateUi(ImportShopReceiptDlg)

        QMetaObject.connectSlotsByName(ImportShopReceiptDlg)
    # setupUi

    def retranslateUi(self, ImportShopReceiptDlg):
        ImportShopReceiptDlg.setWindowTitle(QCoreApplication.translate("ImportShopReceiptDlg", u"Import shop receipt", None))
        self.InboxGroup.setTitle(QCoreApplication.translate("ImportShopReceiptDlg", u"Get receipt from phone inbox", None))
        ___qtablewidgetitem = self.InboxList.horizontalHeaderItem(0)
        ___qtablewidgetitem.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Shop", None))
        ___qtablewidgetitem1 = self.InboxList.horizontalHeaderItem(1)
        ___qtablewidgetitem1.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Date", None))
        ___qtablewidgetitem2 = self.InboxList.horizontalHeaderItem(2)
        ___qtablewidgetitem2.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Total", None))
        ___qtablewidgetitem3 = self.InboxList.horizontalHeaderItem(3)
        ___qtablewidgetitem3.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Lines", None))
        ___qtablewidgetitem4 = self.InboxList.horizontalHeaderItem(4)
        ___qtablewidgetitem4.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"State", None))
        ___qtablewidgetitem5 = self.InboxList.horizontalHeaderItem(5)
        ___qtablewidgetitem5.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Source", None))
        ___qtablewidgetitem6 = self.InboxList.horizontalHeaderItem(6)
        ___qtablewidgetitem6.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Captured", None))
        self.InboxLoadBtn.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"L&oad", None))
        self.InboxRefreshBtn.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Re&fresh", None))
#if QT_CONFIG(tooltip)
        self.InboxSkipBtn.setToolTip(QCoreApplication.translate("ImportShopReceiptDlg", u"Move the selected file into the 'done' folder without importing it", None))
#endif // QT_CONFIG(tooltip)
        self.InboxSkipBtn.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"S&kip", None))
#if QT_CONFIG(tooltip)
        self.InboxAddFilesBtn.setToolTip(QCoreApplication.translate("ImportShopReceiptDlg", u"Put receipts of this computer, PDF, JPG or PNG files, into the inbox. Files can be dropped onto the window too", None))
#endif // QT_CONFIG(tooltip)
        self.InboxAddFilesBtn.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"A&dd files...", None))
#if QT_CONFIG(tooltip)
        self.InboxReceiveBtn.setToolTip(QCoreApplication.translate("ImportShopReceiptDlg", u"Show a code for the phone app to connect by, and receive its receipts straight from it", None))
#endif // QT_CONFIG(tooltip)
        self.InboxReceiveBtn.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"&Receive from phone...", None))
#if QT_CONFIG(tooltip)
        self.InboxAddReadyBtn.setToolTip(QCoreApplication.translate("ImportShopReceiptDlg", u"List the receipts that need nothing from you, and add them to the ledger together", None))
#endif // QT_CONFIG(tooltip)
        self.InboxAddReadyBtn.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Add all r&eady...", None))
        self.ReceiptGroup.setTitle(QCoreApplication.translate("ImportShopReceiptDlg", u"Operation data", None))
        self.SlipDateTime.setDisplayFormat(QCoreApplication.translate("ImportShopReceiptDlg", u"dd/MM/yyyy hh:mm:ss", None))
        self.DateTimeLbl.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Date / Time:", None))
        self.CorrespondenceLbl.setText(QCoreApplication.translate("ImportShopReceiptDlg", u" \u279c ", None))
        self.PeerLbl.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"&Peer:", None))
        self.NoteLbl.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"&Note:", None))
        self.VerdictLbl.setText("")
        self.AddLineBtn.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Add line", None))
        self.DeleteLineBtn.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Delete line", None))
        self.TotalsLbl.setText("")
        self.DifferenceLbl.setText("")
        self.LinesLbl.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"&Lines:", None))
        self.AccountLbl.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Account:", None))
#if QT_CONFIG(tooltip)
        self.AssignCategoryBtn.setToolTip(QCoreApplication.translate("ImportShopReceiptDlg", u"Lines that have a category already keep it", None))
#endif // QT_CONFIG(tooltip)
        self.AssignCategoryBtn.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Assign Category", None))
#if QT_CONFIG(tooltip)
        self.AssignTagBtn.setToolTip(QCoreApplication.translate("ImportShopReceiptDlg", u"Lines that have a tag already keep it", None))
#endif // QT_CONFIG(tooltip)
        self.AssignTagBtn.setText(QCoreApplication.translate("ImportShopReceiptDlg", u"Assign Tag", None))
#if QT_CONFIG(tooltip)
        self.ScanView.setToolTip(QCoreApplication.translate("ImportShopReceiptDlg", u"The scan of the loaded receipt: the selected line is marked on it. A double click on an outlined row adds it as a line.", None))
#endif // QT_CONFIG(tooltip)
    # retranslateUi

