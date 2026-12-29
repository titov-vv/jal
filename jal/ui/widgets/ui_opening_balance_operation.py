# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'opening_balance_operation.ui'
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
from PySide6.QtWidgets import (QApplication, QComboBox, QDateEdit, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QSpacerItem, QWidget)

from jal.widgets.account_select import AccountCurrencyLabel
from jal.widgets.reference_selector import ReferenceSelectorWidget

class Ui_OpeningBalanceOperation(object):
    def setupUi(self, OpeningBalanceOperation):
        if not OpeningBalanceOperation.objectName():
            OpeningBalanceOperation.setObjectName(u"OpeningBalanceOperation")
        OpeningBalanceOperation.resize(968, 219)
        self.layout = QGridLayout(OpeningBalanceOperation)
        self.layout.setObjectName(u"layout")
        self.main_label = QLabel(OpeningBalanceOperation)
        self.main_label.setObjectName(u"main_label")
        font = QFont()
        font.setBold(True)
        self.main_label.setFont(font)

        self.layout.addWidget(self.main_label, 0, 0, 1, 1)

        self.tax_box = QHBoxLayout()
        self.tax_box.setObjectName(u"tax_box")
        self.tax_spacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.tax_box.addItem(self.tax_spacer)

        self.tax_icon = QLabel(OpeningBalanceOperation)
        self.tax_icon.setObjectName(u"tax_icon")

        self.tax_box.addWidget(self.tax_icon)

        self.tax_decisions = QLineEdit(OpeningBalanceOperation)
        self.tax_decisions.setObjectName(u"tax_decisions")
        self.tax_decisions.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tax_decisions.setReadOnly(True)

        self.tax_box.addWidget(self.tax_decisions)


        self.layout.addLayout(self.tax_box, 0, 1, 1, 6)

        self.commit_button = QPushButton(OpeningBalanceOperation)
        self.commit_button.setObjectName(u"commit_button")
        self.commit_button.setEnabled(False)

        self.layout.addWidget(self.commit_button, 0, 7, 1, 1)

        self.revert_button = QPushButton(OpeningBalanceOperation)
        self.revert_button.setObjectName(u"revert_button")
        self.revert_button.setEnabled(False)
        self.revert_button.setAcceptDrops(False)

        self.layout.addWidget(self.revert_button, 0, 8, 1, 1)

        self.date_label = QLabel(OpeningBalanceOperation)
        self.date_label.setObjectName(u"date_label")
        self.date_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.date_label, 1, 0, 1, 1)

        self.timestamp_editor = QDateEdit(OpeningBalanceOperation)
        self.timestamp_editor.setObjectName(u"timestamp_editor")
        self.timestamp_editor.setMinimumDate(QDate(1970, 1, 1))
        self.timestamp_editor.setMaximumTime(QTime(23, 59, 59))
        self.timestamp_editor.setCalendarPopup(True)
        self.timestamp_editor.setTimeSpec(Qt.TimeSpec.UTC)

        self.layout.addWidget(self.timestamp_editor, 1, 1, 1, 1)

        self.type_label = QLabel(OpeningBalanceOperation)
        self.type_label.setObjectName(u"type_label")
        self.type_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.type_label, 1, 4, 1, 1)

        self.type = QComboBox(OpeningBalanceOperation)
        self.type.setObjectName(u"type")

        self.layout.addWidget(self.type, 1, 5, 1, 1)

        self.account_label = QLabel(OpeningBalanceOperation)
        self.account_label.setObjectName(u"account_label")
        self.account_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.account_label, 2, 0, 1, 1)

        self.account_widget = ReferenceSelectorWidget(OpeningBalanceOperation)
        self.account_widget.setObjectName(u"account_widget")

        self.layout.addWidget(self.account_widget, 2, 1, 1, 2)

        self.typeGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.layout.addItem(self.typeGroupSpacer, 2, 3, 1, 1)

        self.amount_label = QLabel(OpeningBalanceOperation)
        self.amount_label.setObjectName(u"amount_label")
        self.amount_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.amount_label, 2, 4, 1, 1)

        self.amountBox = QHBoxLayout()
        self.amountBox.setSpacing(3)
        self.amountBox.setObjectName(u"amountBox")
        self.amountBox.setContentsMargins(0, 0, 0, 0)
        self.amount_edit = QLineEdit(OpeningBalanceOperation)
        self.amount_edit.setObjectName(u"amount_edit")
        self.amount_edit.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.amountBox.addWidget(self.amount_edit)

        self.amount_currency = AccountCurrencyLabel(OpeningBalanceOperation)
        self.amount_currency.setObjectName(u"amount_currency")

        self.amountBox.addWidget(self.amount_currency)


        self.layout.addLayout(self.amountBox, 2, 5, 1, 1)

        self.horizontal_spacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.layout.addItem(self.horizontal_spacer, 2, 6, 1, 1)

        self.symbol_label = QLabel(OpeningBalanceOperation)
        self.symbol_label.setObjectName(u"symbol_label")
        self.symbol_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.symbol_label, 3, 0, 1, 1)

        self.symbol_widget = ReferenceSelectorWidget(OpeningBalanceOperation)
        self.symbol_widget.setObjectName(u"symbol_widget")

        self.layout.addWidget(self.symbol_widget, 3, 1, 1, 2)

        self.price_label = QLabel(OpeningBalanceOperation)
        self.price_label.setObjectName(u"price_label")
        self.price_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.price_label, 3, 4, 1, 1)

        self.priceBox = QHBoxLayout()
        self.priceBox.setSpacing(3)
        self.priceBox.setObjectName(u"priceBox")
        self.priceBox.setContentsMargins(0, 0, 0, 0)
        self.price_edit = QLineEdit(OpeningBalanceOperation)
        self.price_edit.setObjectName(u"price_edit")
        self.price_edit.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.priceBox.addWidget(self.price_edit)

        self.price_currency = AccountCurrencyLabel(OpeningBalanceOperation)
        self.price_currency.setObjectName(u"price_currency")

        self.priceBox.addWidget(self.price_currency)


        self.layout.addLayout(self.priceBox, 3, 5, 1, 1)

        self.note_label = QLabel(OpeningBalanceOperation)
        self.note_label.setObjectName(u"note_label")
        self.note_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.note_label, 4, 0, 1, 1)

        self.note = QLineEdit(OpeningBalanceOperation)
        self.note.setObjectName(u"note")

        self.layout.addWidget(self.note, 4, 1, 1, 5)

        self.vertical_spacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.layout.addItem(self.vertical_spacer, 5, 0, 1, 1)

        self.layout.setColumnStretch(2, 3)
        self.layout.setColumnStretch(5, 2)
        self.layout.setColumnStretch(6, 1)
#if QT_CONFIG(shortcut)
        self.date_label.setBuddy(self.timestamp_editor)
        self.type_label.setBuddy(self.type)
        self.account_label.setBuddy(self.account_widget)
        self.amount_label.setBuddy(self.amount_edit)
        self.symbol_label.setBuddy(self.symbol_widget)
        self.price_label.setBuddy(self.price_edit)
        self.note_label.setBuddy(self.note)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.timestamp_editor, self.type)
        QWidget.setTabOrder(self.type, self.account_widget)
        QWidget.setTabOrder(self.account_widget, self.symbol_widget)
        QWidget.setTabOrder(self.symbol_widget, self.amount_edit)
        QWidget.setTabOrder(self.amount_edit, self.price_edit)
        QWidget.setTabOrder(self.price_edit, self.note)
        QWidget.setTabOrder(self.note, self.commit_button)
        QWidget.setTabOrder(self.commit_button, self.revert_button)

        self.retranslateUi(OpeningBalanceOperation)

        QMetaObject.connectSlotsByName(OpeningBalanceOperation)
    # setupUi

    def retranslateUi(self, OpeningBalanceOperation):
        OpeningBalanceOperation.setWindowTitle(QCoreApplication.translate("OpeningBalanceOperation", u"Form", None))
#if QT_CONFIG(tooltip)
        self.main_label.setToolTip(QCoreApplication.translate("OpeningBalanceOperation", u"What you already owned when you began with JAL: money, or shares with their cost", None))
#endif // QT_CONFIG(tooltip)
        self.main_label.setText(QCoreApplication.translate("OpeningBalanceOperation", u"Opening Balance", None))
#if QT_CONFIG(tooltip)
        self.tax_icon.setToolTip(QCoreApplication.translate("OpeningBalanceOperation", u"Tax treatment", None))
#endif // QT_CONFIG(tooltip)
#if QT_CONFIG(tooltip)
        self.commit_button.setToolTip(QCoreApplication.translate("OpeningBalanceOperation", u"Commit changes", None))
#endif // QT_CONFIG(tooltip)
        self.commit_button.setText("")
#if QT_CONFIG(tooltip)
        self.revert_button.setToolTip(QCoreApplication.translate("OpeningBalanceOperation", u"Cancel changes", None))
#endif // QT_CONFIG(tooltip)
        self.revert_button.setText("")
        self.date_label.setText(QCoreApplication.translate("OpeningBalanceOperation", u"D&ate", None))
        self.timestamp_editor.setDisplayFormat(QCoreApplication.translate("OpeningBalanceOperation", u"dd/MM/yyyy", None))
        self.type_label.setText(QCoreApplication.translate("OpeningBalanceOperation", u"T&ype", None))
        self.account_label.setText(QCoreApplication.translate("OpeningBalanceOperation", u"A&ccount", None))
        self.amount_label.setText(QCoreApplication.translate("OpeningBalanceOperation", u"&Balance", None))
        self.amount_currency.setText(QCoreApplication.translate("OpeningBalanceOperation", u"CUR", None))
        self.symbol_label.setText(QCoreApplication.translate("OpeningBalanceOperation", u"Ass&et", None))
        self.price_label.setText(QCoreApplication.translate("OpeningBalanceOperation", u"Cost per &unit", None))
        self.price_currency.setText(QCoreApplication.translate("OpeningBalanceOperation", u"CUR", None))
        self.note_label.setText(QCoreApplication.translate("OpeningBalanceOperation", u"&Note", None))
    # retranslateUi

