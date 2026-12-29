# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'conversion_operation.ui'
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
from PySide6.QtWidgets import (QApplication, QDateTimeEdit, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QSizePolicy,
    QSpacerItem, QWidget)

from jal.widgets.fee_widget import FeeWidget
from jal.widgets.reference_selector import ReferenceSelectorWidget

class Ui_ConversionOperation(object):
    def setupUi(self, ConversionOperation):
        if not ConversionOperation.objectName():
            ConversionOperation.setObjectName(u"ConversionOperation")
        ConversionOperation.resize(1013, 248)
        self.layout = QGridLayout(ConversionOperation)
        self.layout.setObjectName(u"layout")
        self.main_label = QLabel(ConversionOperation)
        self.main_label.setObjectName(u"main_label")
        font = QFont()
        font.setBold(True)
        self.main_label.setFont(font)

        self.layout.addWidget(self.main_label, 0, 0, 1, 1)

        self.tax_box = QHBoxLayout()
        self.tax_box.setObjectName(u"tax_box")
        self.tax_spacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.tax_box.addItem(self.tax_spacer)

        self.tax_icon = QLabel(ConversionOperation)
        self.tax_icon.setObjectName(u"tax_icon")

        self.tax_box.addWidget(self.tax_icon)

        self.tax_decisions = QLineEdit(ConversionOperation)
        self.tax_decisions.setObjectName(u"tax_decisions")
        self.tax_decisions.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tax_decisions.setReadOnly(True)

        self.tax_box.addWidget(self.tax_decisions)


        self.layout.addLayout(self.tax_box, 0, 1, 1, 7)

        self.commit_button = QPushButton(ConversionOperation)
        self.commit_button.setObjectName(u"commit_button")
        self.commit_button.setEnabled(False)

        self.layout.addWidget(self.commit_button, 0, 8, 1, 1)

        self.revert_button = QPushButton(ConversionOperation)
        self.revert_button.setObjectName(u"revert_button")
        self.revert_button.setEnabled(False)
        self.revert_button.setAcceptDrops(False)

        self.layout.addWidget(self.revert_button, 0, 9, 1, 1)

        self.date_label = QLabel(ConversionOperation)
        self.date_label.setObjectName(u"date_label")
        self.date_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.date_label, 1, 0, 1, 1)

        self.timestamp = QDateTimeEdit(ConversionOperation)
        self.timestamp.setObjectName(u"timestamp")
        self.timestamp.setCalendarPopup(True)
        self.timestamp.setTimeSpec(Qt.TimeSpec.UTC)

        self.layout.addWidget(self.timestamp, 1, 1, 1, 1)

        self.account_label = QLabel(ConversionOperation)
        self.account_label.setObjectName(u"account_label")
        self.account_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.account_label, 1, 2, 1, 1)

        self.account_widget = ReferenceSelectorWidget(ConversionOperation)
        self.account_widget.setObjectName(u"account_widget")

        self.layout.addWidget(self.account_widget, 1, 3, 1, 1)

        self.tx_hash_label = QLabel(ConversionOperation)
        self.tx_hash_label.setObjectName(u"tx_hash_label")
        self.tx_hash_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.tx_hash_label, 1, 5, 1, 1)

        self.tx_hash = QLineEdit(ConversionOperation)
        self.tx_hash.setObjectName(u"tx_hash")

        self.layout.addWidget(self.tx_hash, 1, 6, 1, 1)

        self.converted_label = QLabel(ConversionOperation)
        self.converted_label.setObjectName(u"converted_label")
        self.converted_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.converted_label, 2, 0, 1, 1)

        self.outQtyBox = QHBoxLayout()
        self.outQtyBox.setSpacing(3)
        self.outQtyBox.setObjectName(u"outQtyBox")
        self.outQtyBox.setContentsMargins(0, 0, 0, 0)
        self.out_qty = QLineEdit(ConversionOperation)
        self.out_qty.setObjectName(u"out_qty")
        self.out_qty.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.outQtyBox.addWidget(self.out_qty)

        self.out_symbol_widget = ReferenceSelectorWidget(ConversionOperation)
        self.out_symbol_widget.setObjectName(u"out_symbol_widget")

        self.outQtyBox.addWidget(self.out_symbol_widget)


        self.layout.addLayout(self.outQtyBox, 2, 1, 1, 3)

        self.received_label = QLabel(ConversionOperation)
        self.received_label.setObjectName(u"received_label")
        self.received_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.received_label, 3, 0, 1, 1)

        self.inQtyBox = QHBoxLayout()
        self.inQtyBox.setSpacing(3)
        self.inQtyBox.setObjectName(u"inQtyBox")
        self.inQtyBox.setContentsMargins(0, 0, 0, 0)
        self.in_qty = QLineEdit(ConversionOperation)
        self.in_qty.setObjectName(u"in_qty")
        self.in_qty.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.inQtyBox.addWidget(self.in_qty)

        self.in_symbol_widget = ReferenceSelectorWidget(ConversionOperation)
        self.in_symbol_widget.setObjectName(u"in_symbol_widget")

        self.inQtyBox.addWidget(self.in_symbol_widget)


        self.layout.addLayout(self.inQtyBox, 3, 1, 1, 3)

        self.basis_hint = QLabel(ConversionOperation)
        self.basis_hint.setObjectName(u"basis_hint")
        self.basis_hint.setAlignment(Qt.AlignmentFlag.AlignLeading|Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.basis_hint, 3, 5, 1, 2)

        self.fee_label = QLabel(ConversionOperation)
        self.fee_label.setObjectName(u"fee_label")
        self.fee_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.fee_label, 4, 0, 1, 1)

        self.note_label = QLabel(ConversionOperation)
        self.note_label.setObjectName(u"note_label")
        self.note_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.note_label, 5, 0, 1, 1)

        self.note = QLineEdit(ConversionOperation)
        self.note.setObjectName(u"note")

        self.layout.addWidget(self.note, 5, 1, 1, 6)

        self.vertical_spacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.layout.addItem(self.vertical_spacer, 6, 0, 1, 1)

        self.txHashGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.layout.addItem(self.txHashGroupSpacer, 1, 4, 1, 1)

        self.fee_widget = FeeWidget(ConversionOperation)
        self.fee_widget.setObjectName(u"fee_widget")

        self.layout.addWidget(self.fee_widget, 4, 1, 1, 6)

#if QT_CONFIG(shortcut)
        self.date_label.setBuddy(self.timestamp)
        self.account_label.setBuddy(self.account_widget)
        self.tx_hash_label.setBuddy(self.tx_hash)
        self.converted_label.setBuddy(self.out_qty)
        self.received_label.setBuddy(self.in_qty)
        self.fee_label.setBuddy(self.fee_widget)
        self.note_label.setBuddy(self.note)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.timestamp, self.account_widget)
        QWidget.setTabOrder(self.account_widget, self.tx_hash)
        QWidget.setTabOrder(self.tx_hash, self.out_qty)
        QWidget.setTabOrder(self.out_qty, self.out_symbol_widget)
        QWidget.setTabOrder(self.out_symbol_widget, self.in_qty)
        QWidget.setTabOrder(self.in_qty, self.in_symbol_widget)
        QWidget.setTabOrder(self.in_symbol_widget, self.fee_widget)
        QWidget.setTabOrder(self.fee_widget, self.note)
        QWidget.setTabOrder(self.note, self.commit_button)
        QWidget.setTabOrder(self.commit_button, self.revert_button)

        self.retranslateUi(ConversionOperation)

        QMetaObject.connectSlotsByName(ConversionOperation)
    # setupUi

    def retranslateUi(self, ConversionOperation):
        ConversionOperation.setWindowTitle(QCoreApplication.translate("ConversionOperation", u"Form", None))
#if QT_CONFIG(tooltip)
        self.main_label.setToolTip(QCoreApplication.translate("ConversionOperation", u"One asset becoming another, its cost carried over and no profit booked: a deposit into a protocol and back", None))
#endif // QT_CONFIG(tooltip)
        self.main_label.setText(QCoreApplication.translate("ConversionOperation", u"Wrapping", None))
#if QT_CONFIG(tooltip)
        self.tax_icon.setToolTip(QCoreApplication.translate("ConversionOperation", u"Tax treatment", None))
#endif // QT_CONFIG(tooltip)
#if QT_CONFIG(tooltip)
        self.commit_button.setToolTip(QCoreApplication.translate("ConversionOperation", u"Commit changes", None))
#endif // QT_CONFIG(tooltip)
        self.commit_button.setText("")
#if QT_CONFIG(tooltip)
        self.revert_button.setToolTip(QCoreApplication.translate("ConversionOperation", u"Cancel changes", None))
#endif // QT_CONFIG(tooltip)
        self.revert_button.setText("")
        self.date_label.setText(QCoreApplication.translate("ConversionOperation", u"D&ate/Time", None))
        self.timestamp.setDisplayFormat(QCoreApplication.translate("ConversionOperation", u"dd/MM/yyyy hh:mm:ss", None))
        self.account_label.setText(QCoreApplication.translate("ConversionOperation", u"A&ccount", None))
        self.tx_hash_label.setText(QCoreApplication.translate("ConversionOperation", u"T&x hash", None))
        self.converted_label.setText(QCoreApplication.translate("ConversionOperation", u"C&onverted", None))
        self.received_label.setText(QCoreApplication.translate("ConversionOperation", u"R&eceived", None))
        self.basis_hint.setText(QCoreApplication.translate("ConversionOperation", u"Cost basis is carried over - no profit or loss is realized", None))
        self.fee_label.setText(QCoreApplication.translate("ConversionOperation", u"&Fee", None))
        self.note_label.setText(QCoreApplication.translate("ConversionOperation", u"&Note", None))
    # retranslateUi

