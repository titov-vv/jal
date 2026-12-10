# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'icon_picker_dlg.ui'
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
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QDialog,
    QDialogButtonBox, QHBoxLayout, QLabel, QListView,
    QListWidget, QListWidgetItem, QPushButton, QSizePolicy,
    QSpacerItem, QVBoxLayout, QWidget)

class Ui_IconPickerDialog(object):
    def setupUi(self, IconPickerDialog):
        if not IconPickerDialog.objectName():
            IconPickerDialog.setObjectName(u"IconPickerDialog")
        IconPickerDialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        IconPickerDialog.resize(640, 400)
        self.DialogLayout = QVBoxLayout(IconPickerDialog)
        self.DialogLayout.setObjectName(u"DialogLayout")
        self.GalleryLabel = QLabel(IconPickerDialog)
        self.GalleryLabel.setObjectName(u"GalleryLabel")

        self.DialogLayout.addWidget(self.GalleryLabel)

        self.IconsList = QListWidget(IconPickerDialog)
        self.IconsList.setObjectName(u"IconsList")
        self.IconsList.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.IconsList.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.IconsList.setMovement(QListView.Movement.Static)
        self.IconsList.setResizeMode(QListView.ResizeMode.Adjust)
        self.IconsList.setFlow(QListView.Flow.LeftToRight)
        self.IconsList.setProperty(u"isWrapping", True)
        self.IconsList.setUniformItemSizes(True)

        self.DialogLayout.addWidget(self.IconsList)

        self.SourcesLayout = QHBoxLayout()
        self.SourcesLayout.setObjectName(u"SourcesLayout")
        self.FromFileBtn = QPushButton(IconPickerDialog)
        self.FromFileBtn.setObjectName(u"FromFileBtn")

        self.SourcesLayout.addWidget(self.FromFileBtn)

        self.FromClipboardBtn = QPushButton(IconPickerDialog)
        self.FromClipboardBtn.setObjectName(u"FromClipboardBtn")

        self.SourcesLayout.addWidget(self.FromClipboardBtn)

        self.DownloadBtn = QPushButton(IconPickerDialog)
        self.DownloadBtn.setObjectName(u"DownloadBtn")

        self.SourcesLayout.addWidget(self.DownloadBtn)

        self.SourcesSpacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.SourcesLayout.addItem(self.SourcesSpacer)

        self.NoIconBtn = QPushButton(IconPickerDialog)
        self.NoIconBtn.setObjectName(u"NoIconBtn")

        self.SourcesLayout.addWidget(self.NoIconBtn)

        self.RemoveBtn = QPushButton(IconPickerDialog)
        self.RemoveBtn.setObjectName(u"RemoveBtn")

        self.SourcesLayout.addWidget(self.RemoveBtn)


        self.DialogLayout.addLayout(self.SourcesLayout)

        self.DialogButtonBox = QDialogButtonBox(IconPickerDialog)
        self.DialogButtonBox.setObjectName(u"DialogButtonBox")
        self.DialogButtonBox.setOrientation(Qt.Orientation.Horizontal)
        self.DialogButtonBox.setStandardButtons(QDialogButtonBox.StandardButton.Cancel|QDialogButtonBox.StandardButton.Ok)

        self.DialogLayout.addWidget(self.DialogButtonBox)

#if QT_CONFIG(shortcut)
        self.GalleryLabel.setBuddy(self.IconsList)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.IconsList, self.FromFileBtn)
        QWidget.setTabOrder(self.FromFileBtn, self.FromClipboardBtn)
        QWidget.setTabOrder(self.FromClipboardBtn, self.DownloadBtn)
        QWidget.setTabOrder(self.DownloadBtn, self.NoIconBtn)
        QWidget.setTabOrder(self.NoIconBtn, self.RemoveBtn)

        self.retranslateUi(IconPickerDialog)
        self.DialogButtonBox.rejected.connect(IconPickerDialog.reject)

        QMetaObject.connectSlotsByName(IconPickerDialog)
    # setupUi

    def retranslateUi(self, IconPickerDialog):
        IconPickerDialog.setWindowTitle(QCoreApplication.translate("IconPickerDialog", u"Icon", None))
        self.GalleryLabel.setText(QCoreApplication.translate("IconPickerDialog", u"&Already used in JAL:", None))
        self.FromFileBtn.setText(QCoreApplication.translate("IconPickerDialog", u"From a &file...", None))
        self.FromClipboardBtn.setText(QCoreApplication.translate("IconPickerDialog", u"From the &clipboard", None))
        self.DownloadBtn.setText(QCoreApplication.translate("IconPickerDialog", u"&Download again", None))
        self.NoIconBtn.setText(QCoreApplication.translate("IconPickerDialog", u"&No icon", None))
        self.RemoveBtn.setText(QCoreApplication.translate("IconPickerDialog", u"&Remove", None))
    # retranslateUi

