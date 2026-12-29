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
    QDoubleSpinBox, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QPushButton, QSizePolicy, QSpacerItem,
    QSplitter, QStackedWidget, QTableView, QVBoxLayout,
    QWidget)

from jal.widgets.account_select import CurrencyComboBox
from jal.widgets.custom.date_range_selector import DateRangeSelector
from jal.widgets.custom.valuation_note import ValuationNote
from jal.widgets.net_worth_chart import (ReturnStepsChart, ReturnsChart)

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

        self.DepositLbl = QLabel(self.ReportParamsFrame)
        self.DepositLbl.setObjectName(u"DepositLbl")

        self.rangeLayout.addWidget(self.DepositLbl)

        self.DepositSpin = QDoubleSpinBox(self.ReportParamsFrame)
        self.DepositSpin.setObjectName(u"DepositSpin")
        self.DepositSpin.setKeyboardTracking(False)
        self.DepositSpin.setSuffix(u" %")
        self.DepositSpin.setMaximum(100.000000000000000)
        self.DepositSpin.setSingleStep(0.500000000000000)

        self.rangeLayout.addWidget(self.DepositSpin)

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
        self.WholeButton = QPushButton(self.ReportParamsFrame)
        self.WholeButton.setObjectName(u"WholeButton")
        self.WholeButton.setCheckable(True)
        self.WholeButton.setChecked(True)
        self.WholeButton.setAutoExclusive(True)

        self.groupLayout.addWidget(self.WholeButton)

        self.StepsButton = QPushButton(self.ReportParamsFrame)
        self.StepsButton.setObjectName(u"StepsButton")
        self.StepsButton.setCheckable(True)
        self.StepsButton.setChecked(False)
        self.StepsButton.setAutoExclusive(True)

        self.groupLayout.addWidget(self.StepsButton)

        self.StepLbl = QLabel(self.ReportParamsFrame)
        self.StepLbl.setObjectName(u"StepLbl")

        self.groupLayout.addWidget(self.StepLbl)

        self.StepCombo = QComboBox(self.ReportParamsFrame)
        self.StepCombo.setObjectName(u"StepCombo")
        self.StepCombo.setEnabled(False)

        self.groupLayout.addWidget(self.StepCombo)

        self.GroupLbl = QLabel(self.ReportParamsFrame)
        self.GroupLbl.setObjectName(u"GroupLbl")

        self.groupLayout.addWidget(self.GroupLbl)

        self.GroupCombo = QComboBox(self.ReportParamsFrame)
        self.GroupCombo.setObjectName(u"GroupCombo")

        self.groupLayout.addWidget(self.GroupCombo)

        self.ShowLbl = QLabel(self.ReportParamsFrame)
        self.ShowLbl.setObjectName(u"ShowLbl")

        self.groupLayout.addWidget(self.ShowLbl)

        self.ShowCombo = QComboBox(self.ReportParamsFrame)
        self.ShowCombo.setObjectName(u"ShowCombo")

        self.groupLayout.addWidget(self.ShowCombo)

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

        self.DepositSummaryLbl = QLabel(ReturnsReportWidget)
        self.DepositSummaryLbl.setObjectName(u"DepositSummaryLbl")
        self.DepositSummaryLbl.setVisible(False)
        self.DepositSummaryLbl.setTextFormat(Qt.TextFormat.RichText)
        self.DepositSummaryLbl.setWordWrap(True)

        self.reportLayout.addWidget(self.DepositSummaryLbl)

        self.ReportSplitter = QSplitter(ReturnsReportWidget)
        self.ReportSplitter.setObjectName(u"ReportSplitter")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(1)
        sizePolicy.setHeightForWidth(self.ReportSplitter.sizePolicy().hasHeightForWidth())
        self.ReportSplitter.setSizePolicy(sizePolicy)
        self.ReportSplitter.setOrientation(Qt.Orientation.Vertical)
        self.ReportSplitter.setChildrenCollapsible(False)
        self.ChartStack = QStackedWidget(self.ReportSplitter)
        self.ChartStack.setObjectName(u"ChartStack")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(3)
        sizePolicy1.setHeightForWidth(self.ChartStack.sizePolicy().hasHeightForWidth())
        self.ChartStack.setSizePolicy(sizePolicy1)
        self.ChartStack.setMinimumSize(QSize(0, 240))
        self.ChartView = ReturnsChart()
        self.ChartView.setObjectName(u"ChartView")
        self.ChartView.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ChartStack.addWidget(self.ChartView)
        self.StepsChartView = ReturnStepsChart()
        self.StepsChartView.setObjectName(u"StepsChartView")
        self.StepsChartView.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ChartStack.addWidget(self.StepsChartView)
        self.ReportSplitter.addWidget(self.ChartStack)
        self.TableStack = QStackedWidget(self.ReportSplitter)
        self.TableStack.setObjectName(u"TableStack")
        sizePolicy2 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sizePolicy2.setHorizontalStretch(0)
        sizePolicy2.setVerticalStretch(2)
        sizePolicy2.setHeightForWidth(self.TableStack.sizePolicy().hasHeightForWidth())
        self.TableStack.setSizePolicy(sizePolicy2)
        self.ReportTableView = QTableView()
        self.ReportTableView.setObjectName(u"ReportTableView")
        self.ReportTableView.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ReportTableView.setAlternatingRowColors(True)
        self.ReportTableView.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.ReportTableView.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.ReportTableView.setGridStyle(Qt.PenStyle.DotLine)
        self.ReportTableView.setWordWrap(False)
        self.TableStack.addWidget(self.ReportTableView)
        self.ReportTableView.verticalHeader().setVisible(False)
        self.ReportTableView.verticalHeader().setMinimumSectionSize(20)
        self.StepsTableView = QTableView()
        self.StepsTableView.setObjectName(u"StepsTableView")
        self.StepsTableView.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.StepsTableView.setAlternatingRowColors(True)
        self.StepsTableView.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.StepsTableView.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.StepsTableView.setGridStyle(Qt.PenStyle.DotLine)
        self.StepsTableView.setWordWrap(False)
        self.TableStack.addWidget(self.StepsTableView)
        self.StepsTableView.verticalHeader().setVisible(False)
        self.StepsTableView.verticalHeader().setMinimumSectionSize(20)
        self.ReportSplitter.addWidget(self.TableStack)

        self.reportLayout.addWidget(self.ReportSplitter)

        self.ValuationNoteLbl = ValuationNote(ReturnsReportWidget)
        self.ValuationNoteLbl.setObjectName(u"ValuationNoteLbl")
        self.ValuationNoteLbl.setVisible(False)
        self.ValuationNoteLbl.setWordWrap(True)

        self.reportLayout.addWidget(self.ValuationNoteLbl)

#if QT_CONFIG(shortcut)
        self.CurrencyLbl.setBuddy(self.CurrencyCombo)
        self.DepositLbl.setBuddy(self.DepositSpin)
        self.StepLbl.setBuddy(self.StepCombo)
        self.GroupLbl.setBuddy(self.GroupCombo)
        self.ShowLbl.setBuddy(self.ShowCombo)
        self.CountLbl.setBuddy(self.CountCombo)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.ReportRange, self.CurrencyCombo)
        QWidget.setTabOrder(self.CurrencyCombo, self.DepositSpin)
        QWidget.setTabOrder(self.DepositSpin, self.SaveChartButton)
        QWidget.setTabOrder(self.SaveChartButton, self.SaveButton)
        QWidget.setTabOrder(self.SaveButton, self.WholeButton)
        QWidget.setTabOrder(self.WholeButton, self.StepsButton)
        QWidget.setTabOrder(self.StepsButton, self.StepCombo)
        QWidget.setTabOrder(self.StepCombo, self.GroupCombo)
        QWidget.setTabOrder(self.GroupCombo, self.ShowCombo)
        QWidget.setTabOrder(self.ShowCombo, self.CountCombo)
        QWidget.setTabOrder(self.CountCombo, self.BeforeTaxesCheck)
        QWidget.setTabOrder(self.BeforeTaxesCheck, self.ReportTableView)
        QWidget.setTabOrder(self.ReportTableView, self.StepsTableView)

        self.retranslateUi(ReturnsReportWidget)

        self.ChartStack.setCurrentIndex(0)
        self.TableStack.setCurrentIndex(0)


        QMetaObject.connectSlotsByName(ReturnsReportWidget)
    # setupUi

    def retranslateUi(self, ReturnsReportWidget):
        ReturnsReportWidget.setWindowTitle(QCoreApplication.translate("ReturnsReportWidget", u"Returns", None))
        self.CurrencyLbl.setText(QCoreApplication.translate("ReturnsReportWidget", u"&Currency:", None))
        self.DepositLbl.setText(QCoreApplication.translate("ReturnsReportWidget", u"Com&pare with deposit:", None))
#if QT_CONFIG(tooltip)
        self.DepositSpin.setToolTip(QCoreApplication.translate("ReturnsReportWidget", u"Yearly rate of a deposit in the chosen currency that takes the same money on the same days", None))
#endif // QT_CONFIG(tooltip)
        self.DepositSpin.setSpecialValueText(QCoreApplication.translate("ReturnsReportWidget", u"No", None))
        self.SaveChartButton.setText(QCoreApplication.translate("ReturnsReportWidget", u"Save chart...", None))
        self.SaveButton.setText(QCoreApplication.translate("ReturnsReportWidget", u"Save...", None))
        self.WholeButton.setText(QCoreApplication.translate("ReturnsReportWidget", u"Whole period", None))
        self.StepsButton.setText(QCoreApplication.translate("ReturnsReportWidget", u"By step", None))
        self.StepLbl.setText(QCoreApplication.translate("ReturnsReportWidget", u"St&ep:", None))
        self.GroupLbl.setText(QCoreApplication.translate("ReturnsReportWidget", u"&Group by:", None))
        self.ShowLbl.setText(QCoreApplication.translate("ReturnsReportWidget", u"Sho&w:", None))
        self.CountLbl.setText(QCoreApplication.translate("ReturnsReportWidget", u"C&ount:", None))
#if QT_CONFIG(tooltip)
        self.BeforeTaxesCheck.setToolTip(QCoreApplication.translate("ReturnsReportWidget", u"Leaves out taxes, as if they were spent outside: to compare with figures that don't have them", None))
#endif // QT_CONFIG(tooltip)
        self.BeforeTaxesCheck.setText(QCoreApplication.translate("ReturnsReportWidget", u"&Before taxes", None))
    # retranslateUi

