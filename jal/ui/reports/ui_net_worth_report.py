# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'net_worth_report.ui'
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
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QSizePolicy, QSpacerItem, QSplitter, QTableView,
    QVBoxLayout, QWidget)

from jal.widgets.account_select import CurrencyComboBox
from jal.widgets.custom.date_range_selector import DateRangeSelector
from jal.widgets.custom.legend_filter import LegendFilter
from jal.widgets.custom.valuation_note import ValuationNote
from jal.widgets.net_worth_chart import NetWorthChart
from jal.widgets.reference_selector import ReferenceSelectorWidget

class Ui_NetWorthReportWidget(object):
    def setupUi(self, NetWorthReportWidget):
        if not NetWorthReportWidget.objectName():
            NetWorthReportWidget.setObjectName(u"NetWorthReportWidget")
        NetWorthReportWidget.resize(1100, 650)
        self.reportLayout = QVBoxLayout(NetWorthReportWidget)
        self.reportLayout.setObjectName(u"reportLayout")
        self.ReportParamsFrame = QFrame(NetWorthReportWidget)
        self.ReportParamsFrame.setObjectName(u"ReportParamsFrame")
        self.ReportParamsFrame.setFrameShape(QFrame.Shape.StyledPanel)
        self.paramsLayout = QVBoxLayout(self.ReportParamsFrame)
        self.paramsLayout.setObjectName(u"paramsLayout")
        self.rangeLayout = QHBoxLayout()
        self.rangeLayout.setObjectName(u"rangeLayout")
        self.ReportRange = DateRangeSelector(self.ReportParamsFrame)
        self.ReportRange.setObjectName(u"ReportRange")
        self.ReportRange.setProperty(u"ItemsList", u"YTD;this_year;last_year;years3;all")

        self.rangeLayout.addWidget(self.ReportRange)

        self.StepLbl = QLabel(self.ReportParamsFrame)
        self.StepLbl.setObjectName(u"StepLbl")

        self.rangeLayout.addWidget(self.StepLbl)

        self.StepCombo = QComboBox(self.ReportParamsFrame)
        self.StepCombo.setObjectName(u"StepCombo")

        self.rangeLayout.addWidget(self.StepCombo)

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

        self.ShowLbl = QLabel(self.ReportParamsFrame)
        self.ShowLbl.setObjectName(u"ShowLbl")

        self.groupLayout.addWidget(self.ShowLbl)

        self.ShowFilter = LegendFilter(self.ReportParamsFrame)
        self.ShowFilter.setObjectName(u"ShowFilter")

        self.groupLayout.addWidget(self.ShowFilter)

        self.ReportAccountLbl = QLabel(self.ReportParamsFrame)
        self.ReportAccountLbl.setObjectName(u"ReportAccountLbl")

        self.groupLayout.addWidget(self.ReportAccountLbl)

        self.ReportAccountEdit = ReferenceSelectorWidget(self.ReportParamsFrame)
        self.ReportAccountEdit.setObjectName(u"ReportAccountEdit")

        self.groupLayout.addWidget(self.ReportAccountEdit)

        self.GroupSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.groupLayout.addItem(self.GroupSpacer)


        self.paramsLayout.addLayout(self.groupLayout)


        self.reportLayout.addWidget(self.ReportParamsFrame)

        self.ReportSplitter = QSplitter(NetWorthReportWidget)
        self.ReportSplitter.setObjectName(u"ReportSplitter")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(1)
        sizePolicy.setHeightForWidth(self.ReportSplitter.sizePolicy().hasHeightForWidth())
        self.ReportSplitter.setSizePolicy(sizePolicy)
        self.ReportSplitter.setOrientation(Qt.Orientation.Vertical)
        self.ReportSplitter.setChildrenCollapsible(False)
        self.ChartView = NetWorthChart(self.ReportSplitter)
        self.ChartView.setObjectName(u"ChartView")
        self.ChartView.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(3)
        sizePolicy1.setHeightForWidth(self.ChartView.sizePolicy().hasHeightForWidth())
        self.ChartView.setSizePolicy(sizePolicy1)
        self.ChartView.setMinimumSize(QSize(0, 280))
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
        self.ReportTableView.setGridStyle(Qt.PenStyle.DotLine)
        self.ReportTableView.setWordWrap(False)
        self.ReportSplitter.addWidget(self.ReportTableView)
        self.ReportTableView.verticalHeader().setVisible(False)
        self.ReportTableView.verticalHeader().setMinimumSectionSize(20)

        self.reportLayout.addWidget(self.ReportSplitter)

        self.ValuationNoteLbl = ValuationNote(NetWorthReportWidget)
        self.ValuationNoteLbl.setObjectName(u"ValuationNoteLbl")
        self.ValuationNoteLbl.setVisible(False)
        self.ValuationNoteLbl.setWordWrap(True)

        self.reportLayout.addWidget(self.ValuationNoteLbl)

#if QT_CONFIG(shortcut)
        self.StepLbl.setBuddy(self.StepCombo)
        self.CurrencyLbl.setBuddy(self.CurrencyCombo)
        self.GroupLbl.setBuddy(self.GroupCombo)
        self.ShowLbl.setBuddy(self.ShowFilter)
        self.ReportAccountLbl.setBuddy(self.ReportAccountEdit)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.ReportRange, self.StepCombo)
        QWidget.setTabOrder(self.StepCombo, self.CurrencyCombo)
        QWidget.setTabOrder(self.CurrencyCombo, self.SaveChartButton)
        QWidget.setTabOrder(self.SaveChartButton, self.SaveButton)
        QWidget.setTabOrder(self.SaveButton, self.GroupCombo)
        QWidget.setTabOrder(self.GroupCombo, self.ShowFilter)
        QWidget.setTabOrder(self.ShowFilter, self.ReportAccountEdit)
        QWidget.setTabOrder(self.ReportAccountEdit, self.ReportTableView)

        self.retranslateUi(NetWorthReportWidget)

        QMetaObject.connectSlotsByName(NetWorthReportWidget)
    # setupUi

    def retranslateUi(self, NetWorthReportWidget):
        NetWorthReportWidget.setWindowTitle(QCoreApplication.translate("NetWorthReportWidget", u"Net worth", None))
        self.StepLbl.setText(QCoreApplication.translate("NetWorthReportWidget", u"St&ep:", None))
        self.CurrencyLbl.setText(QCoreApplication.translate("NetWorthReportWidget", u"&Currency:", None))
        self.SaveChartButton.setText(QCoreApplication.translate("NetWorthReportWidget", u"Save chart...", None))
        self.SaveButton.setText(QCoreApplication.translate("NetWorthReportWidget", u"Save...", None))
        self.GroupLbl.setText(QCoreApplication.translate("NetWorthReportWidget", u"&Group by:", None))
        self.ShowLbl.setText(QCoreApplication.translate("NetWorthReportWidget", u"Sho&w:", None))
        self.ReportAccountLbl.setText(QCoreApplication.translate("NetWorthReportWidget", u"&Account:", None))
    # retranslateUi

