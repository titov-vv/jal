# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'reference_data_dlg.ui'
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
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QCheckBox,
    QComboBox, QDateEdit, QDialog, QDialogButtonBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QSpacerItem, QSpinBox,
    QTableView, QTreeView, QVBoxLayout, QWidget)

class Ui_ReferenceDataDialog(object):
    def setupUi(self, ReferenceDataDialog):
        if not ReferenceDataDialog.objectName():
            ReferenceDataDialog.setObjectName(u"ReferenceDataDialog")
        ReferenceDataDialog.resize(869, 300)
        self.verticalLayout = QVBoxLayout(ReferenceDataDialog)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.EditFrame = QWidget(ReferenceDataDialog)
        self.EditFrame.setObjectName(u"EditFrame")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.EditFrame.sizePolicy().hasHeightForWidth())
        self.EditFrame.setSizePolicy(sizePolicy)
        self.edit_layout = QHBoxLayout(self.EditFrame)
        self.edit_layout.setObjectName(u"edit_layout")
        self.edit_layout.setContentsMargins(0, 0, 0, 0)
        self.GroupLbl = QLabel(self.EditFrame)
        self.GroupLbl.setObjectName(u"GroupLbl")

        self.edit_layout.addWidget(self.GroupLbl)

        self.GroupCombo = QComboBox(self.EditFrame)
        self.GroupCombo.setObjectName(u"GroupCombo")

        self.edit_layout.addWidget(self.GroupCombo)

        self.Toggle = QCheckBox(self.EditFrame)
        self.Toggle.setObjectName(u"Toggle")
        self.Toggle.setChecked(False)

        self.edit_layout.addWidget(self.Toggle)

        self.horizontalSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.edit_layout.addItem(self.horizontalSpacer)

        self.AddBtn = QPushButton(self.EditFrame)
        self.AddBtn.setObjectName(u"AddBtn")

        self.edit_layout.addWidget(self.AddBtn)

        self.AddChildBtn = QPushButton(self.EditFrame)
        self.AddChildBtn.setObjectName(u"AddChildBtn")

        self.edit_layout.addWidget(self.AddChildBtn)

        self.EditBtn = QPushButton(self.EditFrame)
        self.EditBtn.setObjectName(u"EditBtn")

        self.edit_layout.addWidget(self.EditBtn)

        self.RemoveBtn = QPushButton(self.EditFrame)
        self.RemoveBtn.setObjectName(u"RemoveBtn")

        self.edit_layout.addWidget(self.RemoveBtn)

        self.CommitBtn = QPushButton(self.EditFrame)
        self.CommitBtn.setObjectName(u"CommitBtn")
        self.CommitBtn.setEnabled(False)

        self.edit_layout.addWidget(self.CommitBtn)

        self.RevertBtn = QPushButton(self.EditFrame)
        self.RevertBtn.setObjectName(u"RevertBtn")
        self.RevertBtn.setEnabled(False)

        self.edit_layout.addWidget(self.RevertBtn)


        self.verticalLayout.addWidget(self.EditFrame)

        self.SearchFrame = QWidget(ReferenceDataDialog)
        self.SearchFrame.setObjectName(u"SearchFrame")
        self.search_layout = QHBoxLayout(self.SearchFrame)
        self.search_layout.setObjectName(u"search_layout")
        self.search_layout.setContentsMargins(0, 0, 0, 0)
        self.SearchLbl = QLabel(self.SearchFrame)
        self.SearchLbl.setObjectName(u"SearchLbl")

        self.search_layout.addWidget(self.SearchLbl)

        self.SearchString = QLineEdit(self.SearchFrame)
        self.SearchString.setObjectName(u"SearchString")

        self.search_layout.addWidget(self.SearchString)


        self.verticalLayout.addWidget(self.SearchFrame)

        self.RareFrame = QWidget(ReferenceDataDialog)
        self.RareFrame.setObjectName(u"RareFrame")
        self.rare_layout = QHBoxLayout(self.RareFrame)
        self.rare_layout.setObjectName(u"rare_layout")
        self.rare_layout.setContentsMargins(0, 0, 0, 0)
        self.RareCheck = QCheckBox(self.RareFrame)
        self.RareCheck.setObjectName(u"RareCheck")

        self.rare_layout.addWidget(self.RareCheck)

        self.RareCount = QSpinBox(self.RareFrame)
        self.RareCount.setObjectName(u"RareCount")
        self.RareCount.setMaximum(999)
        self.RareCount.setValue(3)

        self.rare_layout.addWidget(self.RareCount)

        self.RareSinceLbl = QLabel(self.RareFrame)
        self.RareSinceLbl.setObjectName(u"RareSinceLbl")

        self.rare_layout.addWidget(self.RareSinceLbl)

        self.RareSince = QDateEdit(self.RareFrame)
        self.RareSince.setObjectName(u"RareSince")
        self.RareSince.setCalendarPopup(True)

        self.rare_layout.addWidget(self.RareSince)

        self.RareSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.rare_layout.addItem(self.RareSpacer)


        self.verticalLayout.addWidget(self.RareFrame)

        self.DataView = QTableView(ReferenceDataDialog)
        self.DataView.setObjectName(u"DataView")
        self.DataView.setEditTriggers(QAbstractItemView.EditTrigger.AnyKeyPressed|QAbstractItemView.EditTrigger.EditKeyPressed|QAbstractItemView.EditTrigger.SelectedClicked)
        self.DataView.setAlternatingRowColors(True)
        self.DataView.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.DataView.verticalHeader().setVisible(True)
        self.DataView.verticalHeader().setMinimumSectionSize(20)

        self.verticalLayout.addWidget(self.DataView)

        self.TreeView = QTreeView(ReferenceDataDialog)
        self.TreeView.setObjectName(u"TreeView")
        self.TreeView.setEditTriggers(QAbstractItemView.EditTrigger.AnyKeyPressed|QAbstractItemView.EditTrigger.EditKeyPressed|QAbstractItemView.EditTrigger.SelectedClicked)
        self.TreeView.setTabKeyNavigation(True)
        self.TreeView.setAlternatingRowColors(True)
        self.TreeView.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.TreeView.setExpandsOnDoubleClick(False)
        self.TreeView.header().setStretchLastSection(False)

        self.verticalLayout.addWidget(self.TreeView)

        self.DialogButtonBox = QDialogButtonBox(ReferenceDataDialog)
        self.DialogButtonBox.setObjectName(u"DialogButtonBox")
        self.DialogButtonBox.setOrientation(Qt.Orientation.Horizontal)
        self.DialogButtonBox.setStandardButtons(QDialogButtonBox.StandardButton.Close)

        self.verticalLayout.addWidget(self.DialogButtonBox)

#if QT_CONFIG(shortcut)
        self.GroupLbl.setBuddy(self.GroupCombo)
        self.SearchLbl.setBuddy(self.SearchString)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.GroupCombo, self.Toggle)
        QWidget.setTabOrder(self.Toggle, self.AddBtn)
        QWidget.setTabOrder(self.AddBtn, self.AddChildBtn)
        QWidget.setTabOrder(self.AddChildBtn, self.EditBtn)
        QWidget.setTabOrder(self.EditBtn, self.RemoveBtn)
        QWidget.setTabOrder(self.RemoveBtn, self.CommitBtn)
        QWidget.setTabOrder(self.CommitBtn, self.RevertBtn)
        QWidget.setTabOrder(self.RevertBtn, self.SearchString)
        QWidget.setTabOrder(self.SearchString, self.RareCheck)
        QWidget.setTabOrder(self.RareCheck, self.RareCount)
        QWidget.setTabOrder(self.RareCount, self.RareSince)
        QWidget.setTabOrder(self.RareSince, self.DataView)
        QWidget.setTabOrder(self.DataView, self.TreeView)
        QWidget.setTabOrder(self.TreeView, self.DialogButtonBox)

        self.retranslateUi(ReferenceDataDialog)

        QMetaObject.connectSlotsByName(ReferenceDataDialog)
    # setupUi

    def retranslateUi(self, ReferenceDataDialog):
        ReferenceDataDialog.setWindowTitle(QCoreApplication.translate("ReferenceDataDialog", u"Reference Data", None))
        self.GroupLbl.setText(QCoreApplication.translate("ReferenceDataDialog", u"&Account Type:", None))
        self.Toggle.setText(QCoreApplication.translate("ReferenceDataDialog", u"Show inactive", None))
#if QT_CONFIG(tooltip)
        self.AddBtn.setToolTip(QCoreApplication.translate("ReferenceDataDialog", u"Add new", None))
#endif // QT_CONFIG(tooltip)
        self.AddBtn.setText("")
#if QT_CONFIG(tooltip)
        self.AddChildBtn.setToolTip(QCoreApplication.translate("ReferenceDataDialog", u"Add child", None))
#endif // QT_CONFIG(tooltip)
        self.AddChildBtn.setText("")
#if QT_CONFIG(tooltip)
        self.EditBtn.setToolTip(QCoreApplication.translate("ReferenceDataDialog", u"Edit", None))
#endif // QT_CONFIG(tooltip)
        self.EditBtn.setText("")
#if QT_CONFIG(tooltip)
        self.RemoveBtn.setToolTip(QCoreApplication.translate("ReferenceDataDialog", u"Delete", None))
#endif // QT_CONFIG(tooltip)
        self.RemoveBtn.setText("")
#if QT_CONFIG(tooltip)
        self.CommitBtn.setToolTip(QCoreApplication.translate("ReferenceDataDialog", u"Save changes", None))
#endif // QT_CONFIG(tooltip)
        self.CommitBtn.setText("")
#if QT_CONFIG(tooltip)
        self.RevertBtn.setToolTip(QCoreApplication.translate("ReferenceDataDialog", u"Revert changes", None))
#endif // QT_CONFIG(tooltip)
        self.RevertBtn.setText("")
        self.SearchLbl.setText(QCoreApplication.translate("ReferenceDataDialog", u"&Search:", None))
#if QT_CONFIG(tooltip)
        self.RareCheck.setToolTip(QCoreApplication.translate("ReferenceDataDialog", u"Show only peers with few and old operations. Groups and banks of accounts aren't listed.", None))
#endif // QT_CONFIG(tooltip)
        self.RareCheck.setText(QCoreApplication.translate("ReferenceDataDialog", u"&Rarely used: at most", None))
        self.RareSinceLbl.setText(QCoreApplication.translate("ReferenceDataDialog", u"operations and none since", None))
    # retranslateUi

