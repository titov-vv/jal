# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'deals_report.ui'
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
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QSizePolicy, QSpacerItem, QVBoxLayout, QWidget)

from jal.widgets.custom.date_range_selector import DateRangeSelector
from jal.widgets.custom.portfolio_combo import PortfolioCombo
from jal.widgets.custom.treeview_with_footer import TreeViewWithFooter
from jal.widgets.reference_selector import ReferenceSelectorWidget

class Ui_DealsReportWidget(object):
    def setupUi(self, DealsReportWidget):
        if not DealsReportWidget.objectName():
            DealsReportWidget.setObjectName(u"DealsReportWidget")
        DealsReportWidget.resize(821, 280)
        self.verticalLayout = QVBoxLayout(DealsReportWidget)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.ReportParamsFrame = QFrame(DealsReportWidget)
        self.ReportParamsFrame.setObjectName(u"ReportParamsFrame")
        self.ReportParamsFrame.setFrameShape(QFrame.Shape.StyledPanel)
        self.horizontalLayout = QHBoxLayout(self.ReportParamsFrame)
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.ReportRange = DateRangeSelector(self.ReportParamsFrame)
        self.ReportRange.setObjectName(u"ReportRange")
        self.ReportRange.setProperty(u"ItemsList", u"QTD;YTD;this_year;last_year")

        self.horizontalLayout.addWidget(self.ReportRange)

        self.groupGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.horizontalLayout.addItem(self.groupGroupSpacer)

        self.GroupLbl = QLabel(self.ReportParamsFrame)
        self.GroupLbl.setObjectName(u"GroupLbl")

        self.horizontalLayout.addWidget(self.GroupLbl)

        self.GroupCombo = QComboBox(self.ReportParamsFrame)
        self.GroupCombo.setObjectName(u"GroupCombo")

        self.horizontalLayout.addWidget(self.GroupCombo)

        self.accountGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.horizontalLayout.addItem(self.accountGroupSpacer)

        self.ReportAccountLbl = QLabel(self.ReportParamsFrame)
        self.ReportAccountLbl.setObjectName(u"ReportAccountLbl")

        self.horizontalLayout.addWidget(self.ReportAccountLbl)

        self.ReportAccountEdit = ReferenceSelectorWidget(self.ReportParamsFrame)
        self.ReportAccountEdit.setObjectName(u"ReportAccountEdit")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sizePolicy.setHorizontalStretch(1)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.ReportAccountEdit.sizePolicy().hasHeightForWidth())
        self.ReportAccountEdit.setSizePolicy(sizePolicy)
        self.ReportAccountEdit.setMaximumSize(QSize(400, 16777215))

        self.horizontalLayout.addWidget(self.ReportAccountEdit)

        self.portfolioSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.horizontalLayout.addItem(self.portfolioSpacer)

        self.PortfolioLbl = QLabel(self.ReportParamsFrame)
        self.PortfolioLbl.setObjectName(u"PortfolioLbl")

        self.horizontalLayout.addWidget(self.PortfolioLbl)

        self.PortfolioCombo = PortfolioCombo(self.ReportParamsFrame)
        self.PortfolioCombo.setObjectName(u"PortfolioCombo")

        self.horizontalLayout.addWidget(self.PortfolioCombo)

        self.ReportFrameSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout.addItem(self.ReportFrameSpacer)

        self.SaveButton = QPushButton(self.ReportParamsFrame)
        self.SaveButton.setObjectName(u"SaveButton")

        self.horizontalLayout.addWidget(self.SaveButton)


        self.verticalLayout.addWidget(self.ReportParamsFrame)

        self.ReportTreeView = TreeViewWithFooter(DealsReportWidget)
        self.ReportTreeView.setObjectName(u"ReportTreeView")
        self.ReportTreeView.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ReportTreeView.setAlternatingRowColors(True)
        self.ReportTreeView.header().setStretchLastSection(False)

        self.verticalLayout.addWidget(self.ReportTreeView)

#if QT_CONFIG(shortcut)
        self.GroupLbl.setBuddy(self.GroupCombo)
        self.ReportAccountLbl.setBuddy(self.ReportAccountEdit)
        self.PortfolioLbl.setBuddy(self.PortfolioCombo)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.ReportRange, self.GroupCombo)
        QWidget.setTabOrder(self.GroupCombo, self.ReportAccountEdit)
        QWidget.setTabOrder(self.ReportAccountEdit, self.PortfolioCombo)
        QWidget.setTabOrder(self.PortfolioCombo, self.SaveButton)
        QWidget.setTabOrder(self.SaveButton, self.ReportTreeView)

        self.retranslateUi(DealsReportWidget)

        QMetaObject.connectSlotsByName(DealsReportWidget)
    # setupUi

    def retranslateUi(self, DealsReportWidget):
        DealsReportWidget.setWindowTitle(QCoreApplication.translate("DealsReportWidget", u"Deals by account", None))
        self.GroupLbl.setText(QCoreApplication.translate("DealsReportWidget", u"&Group by:", None))
        self.ReportAccountLbl.setText(QCoreApplication.translate("DealsReportWidget", u"&Account:", None))
        self.PortfolioLbl.setText(QCoreApplication.translate("DealsReportWidget", u"&Portfolio:", None))
        self.SaveButton.setText(QCoreApplication.translate("DealsReportWidget", u"Save...", None))
    # retranslateUi

