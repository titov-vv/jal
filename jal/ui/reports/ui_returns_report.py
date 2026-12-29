# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'returns_report.ui'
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
    QFrame, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QSizePolicy, QSpacerItem, QSplitter,
    QTableView, QVBoxLayout, QWidget)

from jal.widgets.account_select import CurrencyComboBox
from jal.widgets.custom.date_range_selector import DateRangeSelector
from jal.widgets.custom.valuation_note import ValuationNote
from jal.widgets.net_worth_chart import ReturnsChart

class Ui_ReturnsReportWidget(object):
    def setupUi(self, ReturnsReportWidget):
        if not ReturnsReportWidget.objectName():
            ReturnsReportWidget.setObjectName(u"ReturnsReportWidget")
        ReturnsReportWidget.resize(1100, 650)
        self.reportLayout = QVBoxLayout(ReturnsReportWidget)
        self.reportLayout.setObjectName(u"reportLayout")
        self.ReportParamsFrame = QFrame(ReturnsReportWidget)
        self.ReportParamsFrame.setObjectName(u"ReportParamsFrame")
        self.ReportParamsFrame.setFrameShape(QFrame.Shape.StyledPanel)
        self.paramsLayout = QVBoxLayout(self.ReportParamsFrame)
        self.paramsLayout.setObjectName(u"paramsLayout")
        self.rangeLayout = QHBoxLayout()
        self.rangeLayout.setObjectName(u"rangeLayout")
        self.ReportRange = DateRangeSelector(self.ReportParamsFrame)
        self.ReportRange.setObjectName(u"ReportRange")
        self.ReportRange.setProperty(u"ItemsList", u"all;YTD;this_year;last_year;years3")

        self.rangeLayout.addWidget(self.ReportRange)

        self.CurrencyLbl = QLabel(self.ReportParamsFrame)
        self.CurrencyLbl.setObjectName(u"CurrencyLbl")

        self.rangeLayout.addWidget(self.CurrencyLbl)

        self.CurrencyCombo = CurrencyComboBox(self.ReportParamsFrame)
        self.CurrencyCombo.setObjectName(u"CurrencyCombo")

        self.rangeLayout.addWidget(self.CurrencyCombo)

        self.RangeSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.rangeLayout.addItem(self.RangeSpacer)

        self.SaveChartButton = QPushButton(self.ReportParamsFrame)
        self.SaveChartButton.setObjectName(u"SaveChartButton")

        self.rangeLayout.addWidget(self.SaveChartButton)

        self.SaveButton = QPushButton(self.ReportParamsFrame)
        self.SaveButton.setObjectName(u"SaveButton")

        self.rangeLayout.addWidget(self.SaveButton)


        self.paramsLayout.addLayout(self.rangeLayout)

        self.groupLayout = QHBoxLayout()
        self.groupLayout.setObjectName(u"groupLayout")
        self.GroupLbl = QLabel(self.ReportParamsFrame)
        self.GroupLbl.setObjectName(u"GroupLbl")

        self.groupLayout.addWidget(self.GroupLbl)

        self.GroupCombo = QComboBox(self.ReportParamsFrame)
        self.GroupCombo.setObjectName(u"GroupCombo")

        self.groupLayout.addWidget(self.GroupCombo)

        self.CountLbl = QLabel(self.ReportParamsFrame)
        self.CountLbl.setObjectName(u"CountLbl")

        self.groupLayout.addWidget(self.CountLbl)

        self.CountCombo = QComboBox(self.ReportParamsFrame)
        self.CountCombo.setObjectName(u"CountCombo")

        self.groupLayout.addWidget(self.CountCombo)

        self.BeforeTaxesCheck = QCheckBox(self.ReportParamsFrame)
        self.BeforeTaxesCheck.setObjectName(u"BeforeTaxesCheck")

        self.groupLayout.addWidget(self.BeforeTaxesCheck)

        self.GroupSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.groupLayout.addItem(self.GroupSpacer)


        self.paramsLayout.addLayout(self.groupLayout)


        self.reportLayout.addWidget(self.ReportParamsFrame)

        self.HeadlineLbl = QLabel(ReturnsReportWidget)
        self.HeadlineLbl.setObjectName(u"HeadlineLbl")
        font = QFont()
        font.setBold(True)
        self.HeadlineLbl.setFont(font)
        self.HeadlineLbl.setWordWrap(True)

        self.reportLayout.addWidget(self.HeadlineLbl)

        self.SummaryLbl = QLabel(ReturnsReportWidget)
        self.SummaryLbl.setObjectName(u"SummaryLbl")
        self.SummaryLbl.setWordWrap(True)

        self.reportLayout.addWidget(self.SummaryLbl)

        self.ReportSplitter = QSplitter(ReturnsReportWidget)
        self.ReportSplitter.setObjectName(u"ReportSplitter")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(1)
        sizePolicy.setHeightForWidth(self.ReportSplitter.sizePolicy().hasHeightForWidth())
        self.ReportSplitter.setSizePolicy(sizePolicy)
        self.ReportSplitter.setOrientation(Qt.Orientation.Vertical)
        self.ReportSplitter.setChildrenCollapsible(False)
        self.ChartView = ReturnsChart(self.ReportSplitter)
        self.ChartView.setObjectName(u"ChartView")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(3)
        sizePolicy1.setHeightForWidth(self.ChartView.sizePolicy().hasHeightForWidth())
        self.ChartView.setSizePolicy(sizePolicy1)
        self.ChartView.setMinimumSize(QSize(0, 240))
        self.ChartView.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ReportSplitter.addWidget(self.ChartView)
        self.ReportTableView = QTableView(self.ReportSplitter)
        self.ReportTableView.setObjectName(u"ReportTableView")
        sizePolicy2 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy2.setHorizontalStretch(0)
        sizePolicy2.setVerticalStretch(2)
        sizePolicy2.setHeightForWidth(self.ReportTableView.sizePolicy().hasHeightForWidth())
        self.ReportTableView.setSizePolicy(sizePolicy2)
        self.ReportTableView.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ReportTableView.setAlternatingRowColors(True)
        self.ReportTableView.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.ReportTableView.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.ReportTableView.setGridStyle(Qt.PenStyle.DotLine)
        self.ReportTableView.setWordWrap(False)
        self.ReportSplitter.addWidget(self.ReportTableView)
        self.ReportTableView.verticalHeader().setVisible(False)
        self.ReportTableView.verticalHeader().setMinimumSectionSize(20)

        self.reportLayout.addWidget(self.ReportSplitter)

        self.ValuationNoteLbl = ValuationNote(ReturnsReportWidget)
        self.ValuationNoteLbl.setObjectName(u"ValuationNoteLbl")
        self.ValuationNoteLbl.setVisible(False)
        self.ValuationNoteLbl.setWordWrap(True)

        self.reportLayout.addWidget(self.ValuationNoteLbl)

#if QT_CONFIG(shortcut)
        self.CurrencyLbl.setBuddy(self.CurrencyCombo)
        self.GroupLbl.setBuddy(self.GroupCombo)
        self.CountLbl.setBuddy(self.CountCombo)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.ReportRange, self.CurrencyCombo)
        QWidget.setTabOrder(self.CurrencyCombo, self.SaveChartButton)
        QWidget.setTabOrder(self.SaveChartButton, self.SaveButton)
        QWidget.setTabOrder(self.SaveButton, self.GroupCombo)
        QWidget.setTabOrder(self.GroupCombo, self.CountCombo)
        QWidget.setTabOrder(self.CountCombo, self.BeforeTaxesCheck)
        QWidget.setTabOrder(self.BeforeTaxesCheck, self.ReportTableView)

        self.retranslateUi(ReturnsReportWidget)

        QMetaObject.connectSlotsByName(ReturnsReportWidget)
    # setupUi

    def retranslateUi(self, ReturnsReportWidget):
        ReturnsReportWidget.setWindowTitle(QCoreApplication.translate("ReturnsReportWidget", u"Returns", None))
        self.CurrencyLbl.setText(QCoreApplication.translate("ReturnsReportWidget", u"&Currency:", None))
        self.SaveChartButton.setText(QCoreApplication.translate("ReturnsReportWidget", u"Save chart...", None))
        self.SaveButton.setText(QCoreApplication.translate("ReturnsReportWidget", u"Save...", None))
        self.GroupLbl.setText(QCoreApplication.translate("ReturnsReportWidget", u"&Group by:", None))
        self.CountLbl.setText(QCoreApplication.translate("ReturnsReportWidget", u"C&ount:", None))
#if QT_CONFIG(tooltip)
        self.BeforeTaxesCheck.setToolTip(QCoreApplication.translate("ReturnsReportWidget", u"Leaves out taxes, as if they were spent outside: to compare with figures that don't have them", None))
#endif // QT_CONFIG(tooltip)
        self.BeforeTaxesCheck.setText(QCoreApplication.translate("ReturnsReportWidget", u"&Before taxes", None))
    # retranslateUi

