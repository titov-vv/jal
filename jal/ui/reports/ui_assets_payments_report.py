# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'assets_payments_report.ui'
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
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QGridLayout,
    QHeaderView, QLabel, QPushButton, QSizePolicy,
    QSpacerItem, QVBoxLayout, QWidget)

from jal.widgets.custom.date_range_selector import DateRangeSelector
from jal.widgets.custom.portfolio_combo import PortfolioCombo
from jal.widgets.custom.tableview_with_footer import TableViewWithFooter
from jal.widgets.reference_selector import ReferenceSelectorWidget

class Ui_AssetsPaymentsReportWidget(object):
    def setupUi(self, AssetsPaymentsReportWidget):
        if not AssetsPaymentsReportWidget.objectName():
            AssetsPaymentsReportWidget.setObjectName(u"AssetsPaymentsReportWidget")
        AssetsPaymentsReportWidget.resize(769, 338)
        self.verticalLayout = QVBoxLayout(AssetsPaymentsReportWidget)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.ReportParamsFrame = QFrame(AssetsPaymentsReportWidget)
        self.ReportParamsFrame.setObjectName(u"ReportParamsFrame")
        self.ReportParamsFrame.setFrameShape(QFrame.Shape.StyledPanel)
        self.gridLayout = QGridLayout(self.ReportParamsFrame)
        self.gridLayout.setObjectName(u"gridLayout")
        self.ReportRange = DateRangeSelector(self.ReportParamsFrame)
        self.ReportRange.setObjectName(u"ReportRange")
        self.ReportRange.setProperty(u"ItemsList", u"QTD;YTD;this_year;last_year")

        self.gridLayout.addWidget(self.ReportRange, 0, 0, 1, 1)

        self.ReportFrameSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.gridLayout.addItem(self.ReportFrameSpacer, 0, 7, 1, 1)

        self.accountGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.gridLayout.addItem(self.accountGroupSpacer, 0, 1, 1, 1)

        self.ReportAccountLbl = QLabel(self.ReportParamsFrame)
        self.ReportAccountLbl.setObjectName(u"ReportAccountLbl")

        self.gridLayout.addWidget(self.ReportAccountLbl, 0, 2, 1, 1)

        self.ReportAccountEdit = ReferenceSelectorWidget(self.ReportParamsFrame)
        self.ReportAccountEdit.setObjectName(u"ReportAccountEdit")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sizePolicy.setHorizontalStretch(1)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.ReportAccountEdit.sizePolicy().hasHeightForWidth())
        self.ReportAccountEdit.setSizePolicy(sizePolicy)
        self.ReportAccountEdit.setMaximumSize(QSize(400, 16777215))

        self.gridLayout.addWidget(self.ReportAccountEdit, 0, 3, 1, 1)

        self.portfolioSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.gridLayout.addItem(self.portfolioSpacer, 0, 4, 1, 1)

        self.PortfolioLbl = QLabel(self.ReportParamsFrame)
        self.PortfolioLbl.setObjectName(u"PortfolioLbl")

        self.gridLayout.addWidget(self.PortfolioLbl, 0, 5, 1, 1)

        self.PortfolioCombo = PortfolioCombo(self.ReportParamsFrame)
        self.PortfolioCombo.setObjectName(u"PortfolioCombo")

        self.gridLayout.addWidget(self.PortfolioCombo, 0, 6, 1, 1)

        self.SaveButton = QPushButton(self.ReportParamsFrame)
        self.SaveButton.setObjectName(u"SaveButton")

        self.gridLayout.addWidget(self.SaveButton, 0, 8, 1, 1)


        self.verticalLayout.addWidget(self.ReportParamsFrame)

        self.ReportTableView = TableViewWithFooter(AssetsPaymentsReportWidget)
        self.ReportTableView.setObjectName(u"ReportTableView")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(4)
        sizePolicy1.setHeightForWidth(self.ReportTableView.sizePolicy().hasHeightForWidth())
        self.ReportTableView.setSizePolicy(sizePolicy1)
        self.ReportTableView.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ReportTableView.setAlternatingRowColors(True)
        self.ReportTableView.setGridStyle(Qt.PenStyle.DotLine)
        self.ReportTableView.setWordWrap(False)
        self.ReportTableView.verticalHeader().setVisible(False)
        self.ReportTableView.verticalHeader().setMinimumSectionSize(20)

        self.verticalLayout.addWidget(self.ReportTableView)

#if QT_CONFIG(shortcut)
        self.ReportAccountLbl.setBuddy(self.ReportAccountEdit)
        self.PortfolioLbl.setBuddy(self.PortfolioCombo)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.ReportRange, self.ReportAccountEdit)
        QWidget.setTabOrder(self.ReportAccountEdit, self.PortfolioCombo)
        QWidget.setTabOrder(self.PortfolioCombo, self.SaveButton)
        QWidget.setTabOrder(self.SaveButton, self.ReportTableView)

        self.retranslateUi(AssetsPaymentsReportWidget)

        QMetaObject.connectSlotsByName(AssetsPaymentsReportWidget)
    # setupUi

    def retranslateUi(self, AssetsPaymentsReportWidget):
        AssetsPaymentsReportWidget.setWindowTitle(QCoreApplication.translate("AssetsPaymentsReportWidget", u"Assets' payments", None))
        self.ReportAccountLbl.setText(QCoreApplication.translate("AssetsPaymentsReportWidget", u"&Account:", None))
        self.PortfolioLbl.setText(QCoreApplication.translate("AssetsPaymentsReportWidget", u"&Portfolio:", None))
        self.SaveButton.setText(QCoreApplication.translate("AssetsPaymentsReportWidget", u"Save...", None))
    # retranslateUi

