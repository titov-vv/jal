# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'what_changed_report.ui'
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
    QSizePolicy, QSpacerItem, QSplitter, QStackedWidget,
    QTableView, QVBoxLayout, QWidget)

from jal.widgets.account_select import CurrencyComboBox
from jal.widgets.custom.date_range_selector import DateRangeSelector
from jal.widgets.custom.valuation_note import ValuationNote
from jal.widgets.net_worth_chart import (ChangesChart, ReasonsChart)
from jal.widgets.reference_selector import ReferenceSelectorWidget

class Ui_WhatChangedReportWidget(object):
    def setupUi(self, WhatChangedReportWidget):
        if not WhatChangedReportWidget.objectName():
            WhatChangedReportWidget.setObjectName(u"WhatChangedReportWidget")
        WhatChangedReportWidget.resize(1100, 650)
        self.reportLayout = QVBoxLayout(WhatChangedReportWidget)
        self.reportLayout.setObjectName(u"reportLayout")
        self.ReportParamsFrame = QFrame(WhatChangedReportWidget)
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

        self.HeadlineLbl = QLabel(WhatChangedReportWidget)
        self.HeadlineLbl.setObjectName(u"HeadlineLbl")
        font = QFont()
        font.setBold(True)
        self.HeadlineLbl.setFont(font)
        self.HeadlineLbl.setWordWrap(True)

        self.reportLayout.addWidget(self.HeadlineLbl)

        self.SummaryLbl = QLabel(WhatChangedReportWidget)
        self.SummaryLbl.setObjectName(u"SummaryLbl")
        self.SummaryLbl.setWordWrap(True)

        self.reportLayout.addWidget(self.SummaryLbl)

        self.ReportSplitter = QSplitter(WhatChangedReportWidget)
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
        self.ChartStack.setMinimumSize(QSize(0, 280))
        self.ReasonsView = ReasonsChart()
        self.ReasonsView.setObjectName(u"ReasonsView")
        self.ReasonsView.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ChartStack.addWidget(self.ReasonsView)
        self.StepsView = ChangesChart()
        self.StepsView.setObjectName(u"StepsView")
        self.StepsView.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ChartStack.addWidget(self.StepsView)
        self.ReportSplitter.addWidget(self.ChartStack)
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

        self.ValuationNoteLbl = ValuationNote(WhatChangedReportWidget)
        self.ValuationNoteLbl.setObjectName(u"ValuationNoteLbl")
        self.ValuationNoteLbl.setVisible(False)
        self.ValuationNoteLbl.setWordWrap(True)

        self.reportLayout.addWidget(self.ValuationNoteLbl)

#if QT_CONFIG(shortcut)
        self.StepLbl.setBuddy(self.StepCombo)
        self.CurrencyLbl.setBuddy(self.CurrencyCombo)
        self.ReportAccountLbl.setBuddy(self.ReportAccountEdit)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.ReportRange, self.StepCombo)
        QWidget.setTabOrder(self.StepCombo, self.CurrencyCombo)
        QWidget.setTabOrder(self.CurrencyCombo, self.SaveChartButton)
        QWidget.setTabOrder(self.SaveChartButton, self.SaveButton)
        QWidget.setTabOrder(self.SaveButton, self.WholeButton)
        QWidget.setTabOrder(self.WholeButton, self.StepsButton)
        QWidget.setTabOrder(self.StepsButton, self.ReportAccountEdit)
        QWidget.setTabOrder(self.ReportAccountEdit, self.ReportTableView)

        self.retranslateUi(WhatChangedReportWidget)

        self.ChartStack.setCurrentIndex(0)


        QMetaObject.connectSlotsByName(WhatChangedReportWidget)
    # setupUi

    def retranslateUi(self, WhatChangedReportWidget):
        WhatChangedReportWidget.setWindowTitle(QCoreApplication.translate("WhatChangedReportWidget", u"What changed", None))
        self.StepLbl.setText(QCoreApplication.translate("WhatChangedReportWidget", u"St&ep:", None))
        self.CurrencyLbl.setText(QCoreApplication.translate("WhatChangedReportWidget", u"&Currency:", None))
        self.SaveChartButton.setText(QCoreApplication.translate("WhatChangedReportWidget", u"Save chart...", None))
        self.SaveButton.setText(QCoreApplication.translate("WhatChangedReportWidget", u"Save...", None))
        self.WholeButton.setText(QCoreApplication.translate("WhatChangedReportWidget", u"Whole period", None))
        self.StepsButton.setText(QCoreApplication.translate("WhatChangedReportWidget", u"By step", None))
        self.ReportAccountLbl.setText(QCoreApplication.translate("WhatChangedReportWidget", u"&Account:", None))
    # retranslateUi

