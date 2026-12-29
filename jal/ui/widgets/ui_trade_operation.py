# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'trade_operation.ui'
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
from PySide6.QtWidgets import (QApplication, QDateEdit, QDateTimeEdit, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QSpacerItem, QToolButton, QWidget)

from jal.widgets.account_select import AccountCurrencyLabel
from jal.widgets.fee_widget import FeeWidget
from jal.widgets.reference_selector import ReferenceSelectorWidget

class Ui_TradeOperation(object):
    def setupUi(self, TradeOperation):
        if not TradeOperation.objectName():
            TradeOperation.setObjectName(u"TradeOperation")
        TradeOperation.resize(1146, 210)
        self.layout = QGridLayout(TradeOperation)
        self.layout.setObjectName(u"layout")
        self.account_label = QLabel(TradeOperation)
        self.account_label.setObjectName(u"account_label")
        self.account_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.account_label, 2, 0, 1, 1)

        self.tax_box = QHBoxLayout()
        self.tax_box.setObjectName(u"tax_box")
        self.main_label = QLabel(TradeOperation)
        self.main_label.setObjectName(u"main_label")
        self.main_label.setVisible(False)
        font = QFont()
        font.setBold(True)
        self.main_label.setFont(font)

        self.tax_box.addWidget(self.main_label)

        self.buy_button = QToolButton(TradeOperation)
        self.buy_button.setObjectName(u"buy_button")
        self.buy_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.buy_button.setCheckable(True)
        self.buy_button.setChecked(True)
        self.buy_button.setAutoExclusive(True)

        self.tax_box.addWidget(self.buy_button)

        self.sell_button = QToolButton(TradeOperation)
        self.sell_button.setObjectName(u"sell_button")
        self.sell_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.sell_button.setCheckable(True)
        self.sell_button.setAutoExclusive(True)

        self.tax_box.addWidget(self.sell_button)

        self.tax_spacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.tax_box.addItem(self.tax_spacer)

        self.tax_icon = QLabel(TradeOperation)
        self.tax_icon.setObjectName(u"tax_icon")

        self.tax_box.addWidget(self.tax_icon)

        self.tax_decisions = QLineEdit(TradeOperation)
        self.tax_decisions.setObjectName(u"tax_decisions")
        self.tax_decisions.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tax_decisions.setReadOnly(True)

        self.tax_box.addWidget(self.tax_decisions)


        self.layout.addLayout(self.tax_box, 0, 0, 1, 13)

        self.commit_button = QPushButton(TradeOperation)
        self.commit_button.setObjectName(u"commit_button")
        self.commit_button.setEnabled(False)

        self.layout.addWidget(self.commit_button, 0, 13, 1, 1)

        self.fee_label = QLabel(TradeOperation)
        self.fee_label.setObjectName(u"fee_label")
        self.fee_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.fee_label, 4, 0, 1, 1)

        self.revert_button = QPushButton(TradeOperation)
        self.revert_button.setObjectName(u"revert_button")
        self.revert_button.setEnabled(False)
        self.revert_button.setAcceptDrops(False)

        self.layout.addWidget(self.revert_button, 0, 14, 1, 1)

        self.timestamp_editor = QDateTimeEdit(TradeOperation)
        self.timestamp_editor.setObjectName(u"timestamp_editor")
        self.timestamp_editor.setCalendarPopup(True)
        self.timestamp_editor.setTimeSpec(Qt.TimeSpec.UTC)

        self.layout.addWidget(self.timestamp_editor, 1, 1, 1, 1)

        self.vertical_spacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.layout.addItem(self.vertical_spacer, 6, 0, 1, 1)

        self.groupSpacer2 = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.layout.addItem(self.groupSpacer2, 1, 8, 1, 1)

        self.settlement_label = QLabel(TradeOperation)
        self.settlement_label.setObjectName(u"settlement_label")

        self.layout.addWidget(self.settlement_label, 1, 3, 1, 1)

        self.comment_label = QLabel(TradeOperation)
        self.comment_label.setObjectName(u"comment_label")
        self.comment_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.comment_label, 5, 0, 1, 1)

        self.date_label = QLabel(TradeOperation)
        self.date_label.setObjectName(u"date_label")

        self.layout.addWidget(self.date_label, 1, 0, 1, 1)

        self.account_widget = ReferenceSelectorWidget(TradeOperation)
        self.account_widget.setObjectName(u"account_widget")

        self.layout.addWidget(self.account_widget, 2, 1, 1, 7)

        self.groupSpacer1 = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.layout.addItem(self.groupSpacer1, 1, 2, 1, 1)

        self.price_label = QLabel(TradeOperation)
        self.price_label.setObjectName(u"price_label")
        self.price_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.price_label, 3, 9, 1, 1)

        self.settlement_editor = QDateEdit(TradeOperation)
        self.settlement_editor.setObjectName(u"settlement_editor")
        self.settlement_editor.setCalendarPopup(True)
        self.settlement_editor.setTimeSpec(Qt.TimeSpec.UTC)

        self.layout.addWidget(self.settlement_editor, 1, 4, 1, 1)

        self.symbol_widget = ReferenceSelectorWidget(TradeOperation)
        self.symbol_widget.setObjectName(u"symbol_widget")

        self.layout.addWidget(self.symbol_widget, 3, 1, 1, 7)

        self.horizontalSpacer_2 = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.layout.addItem(self.horizontalSpacer_2, 1, 5, 1, 1)

        self.symbol_label = QLabel(TradeOperation)
        self.symbol_label.setObjectName(u"symbol_label")
        self.symbol_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.symbol_label, 3, 0, 1, 1)

        self.qty_label = QLabel(TradeOperation)
        self.qty_label.setObjectName(u"qty_label")
        self.qty_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.qty_label, 2, 9, 1, 1)

        self.priceCurrencyBox = QHBoxLayout()
        self.priceCurrencyBox.setSpacing(3)
        self.priceCurrencyBox.setObjectName(u"priceCurrencyBox")
        self.priceCurrencyBox.setContentsMargins(0, 0, 0, 0)
        self.price_edit = QLineEdit(TradeOperation)
        self.price_edit.setObjectName(u"price_edit")
        self.price_edit.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.priceCurrencyBox.addWidget(self.price_edit)

        self.currency_price = AccountCurrencyLabel(TradeOperation)
        self.currency_price.setObjectName(u"currency_price")

        self.priceCurrencyBox.addWidget(self.currency_price)


        self.layout.addLayout(self.priceCurrencyBox, 3, 10, 1, 1)

        self.total_label = QLabel(TradeOperation)
        self.total_label.setObjectName(u"total_label")
        self.total_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.total_label, 4, 9, 1, 1)

        self.totalCurrencyBox = QHBoxLayout()
        self.totalCurrencyBox.setSpacing(3)
        self.totalCurrencyBox.setObjectName(u"totalCurrencyBox")
        self.totalCurrencyBox.setContentsMargins(0, 0, 0, 0)
        self.total_edit = QLineEdit(TradeOperation)
        self.total_edit.setObjectName(u"total_edit")
        self.total_edit.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.totalCurrencyBox.addWidget(self.total_edit)

        self.currency_total = AccountCurrencyLabel(TradeOperation)
        self.currency_total.setObjectName(u"currency_total")

        self.totalCurrencyBox.addWidget(self.currency_total)


        self.layout.addLayout(self.totalCurrencyBox, 4, 10, 1, 1)

        self.total_with_fee_label = QLabel(TradeOperation)
        self.total_with_fee_label.setObjectName(u"total_with_fee_label")
        self.total_with_fee_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.total_with_fee_label, 5, 9, 1, 1)

        self.totalWithFeeCurrencyBox = QHBoxLayout()
        self.totalWithFeeCurrencyBox.setSpacing(3)
        self.totalWithFeeCurrencyBox.setObjectName(u"totalWithFeeCurrencyBox")
        self.totalWithFeeCurrencyBox.setContentsMargins(0, 0, 0, 0)
        self.total_with_fee = QLineEdit(TradeOperation)
        self.total_with_fee.setObjectName(u"total_with_fee")
        self.total_with_fee.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.total_with_fee.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)
        self.total_with_fee.setReadOnly(True)

        self.totalWithFeeCurrencyBox.addWidget(self.total_with_fee)

        self.currency_total_with_fee = AccountCurrencyLabel(TradeOperation)
        self.currency_total_with_fee.setObjectName(u"currency_total_with_fee")

        self.totalWithFeeCurrencyBox.addWidget(self.currency_total_with_fee)


        self.layout.addLayout(self.totalWithFeeCurrencyBox, 5, 10, 1, 1)

        self.qty_edit = QLineEdit(TradeOperation)
        self.qty_edit.setObjectName(u"qty_edit")
        self.qty_edit.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.qty_edit, 2, 10, 1, 1)

        self.note = QLineEdit(TradeOperation)
        self.note.setObjectName(u"note")

        self.layout.addWidget(self.note, 5, 1, 1, 7)

        self.fee_widget = FeeWidget(TradeOperation)
        self.fee_widget.setObjectName(u"fee_widget")

        self.layout.addWidget(self.fee_widget, 4, 1, 1, 7)

        self.number = QLineEdit(TradeOperation)
        self.number.setObjectName(u"number")

        self.layout.addWidget(self.number, 1, 10, 1, 1)

        self.number_label = QLabel(TradeOperation)
        self.number_label.setObjectName(u"number_label")
        self.number_label.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignTrailing|Qt.AlignmentFlag.AlignVCenter)

        self.layout.addWidget(self.number_label, 1, 9, 1, 1)

#if QT_CONFIG(shortcut)
        self.account_label.setBuddy(self.account_widget)
        self.fee_label.setBuddy(self.fee_widget)
        self.settlement_label.setBuddy(self.settlement_editor)
        self.comment_label.setBuddy(self.note)
        self.date_label.setBuddy(self.timestamp_editor)
        self.symbol_label.setBuddy(self.symbol_widget)
        self.qty_label.setBuddy(self.qty_edit)
        self.total_label.setBuddy(self.total_edit)
        self.number_label.setBuddy(self.number)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.timestamp_editor, self.settlement_editor)
        QWidget.setTabOrder(self.settlement_editor, self.number)
        QWidget.setTabOrder(self.number, self.account_widget)
        QWidget.setTabOrder(self.account_widget, self.symbol_widget)
        QWidget.setTabOrder(self.symbol_widget, self.buy_button)
        QWidget.setTabOrder(self.buy_button, self.sell_button)
        QWidget.setTabOrder(self.sell_button, self.qty_edit)
        QWidget.setTabOrder(self.qty_edit, self.price_edit)
        QWidget.setTabOrder(self.price_edit, self.total_edit)
        QWidget.setTabOrder(self.total_edit, self.fee_widget)
        QWidget.setTabOrder(self.fee_widget, self.note)
        QWidget.setTabOrder(self.note, self.commit_button)
        QWidget.setTabOrder(self.commit_button, self.revert_button)

        self.retranslateUi(TradeOperation)

        QMetaObject.connectSlotsByName(TradeOperation)
    # setupUi

    def retranslateUi(self, TradeOperation):
        TradeOperation.setWindowTitle(QCoreApplication.translate("TradeOperation", u"Form", None))
        self.account_label.setText(QCoreApplication.translate("TradeOperation", u"A&ccount", None))
#if QT_CONFIG(tooltip)
        self.main_label.setToolTip(QCoreApplication.translate("TradeOperation", u"A trade: money turns into an asset, or an asset back into money", None))
#endif // QT_CONFIG(tooltip)
        self.main_label.setText(QCoreApplication.translate("TradeOperation", u"Buy / Sell", None))
#if QT_CONFIG(tooltip)
        self.buy_button.setToolTip(QCoreApplication.translate("TradeOperation", u"The quantity is bought", None))
#endif // QT_CONFIG(tooltip)
        self.buy_button.setText(QCoreApplication.translate("TradeOperation", u"Buy", None))
#if QT_CONFIG(tooltip)
        self.sell_button.setToolTip(QCoreApplication.translate("TradeOperation", u"The quantity is sold", None))
#endif // QT_CONFIG(tooltip)
        self.sell_button.setText(QCoreApplication.translate("TradeOperation", u"Sell", None))
#if QT_CONFIG(tooltip)
        self.tax_icon.setToolTip(QCoreApplication.translate("TradeOperation", u"Tax treatment", None))
#endif // QT_CONFIG(tooltip)
#if QT_CONFIG(tooltip)
        self.commit_button.setToolTip(QCoreApplication.translate("TradeOperation", u"Commit changes", None))
#endif // QT_CONFIG(tooltip)
        self.commit_button.setText("")
        self.fee_label.setText(QCoreApplication.translate("TradeOperation", u"&Fee", None))
#if QT_CONFIG(tooltip)
        self.revert_button.setToolTip(QCoreApplication.translate("TradeOperation", u"Cancel changes", None))
#endif // QT_CONFIG(tooltip)
        self.revert_button.setText("")
        self.timestamp_editor.setDisplayFormat(QCoreApplication.translate("TradeOperation", u"dd/MM/yyyy hh:mm:ss", None))
        self.settlement_label.setText(QCoreApplication.translate("TradeOperation", u"Settle&ment", None))
        self.comment_label.setText(QCoreApplication.translate("TradeOperation", u"&Note", None))
        self.date_label.setText(QCoreApplication.translate("TradeOperation", u"D&ate/Time", None))
        self.price_label.setText(QCoreApplication.translate("TradeOperation", u"Price", None))
        self.settlement_editor.setDisplayFormat(QCoreApplication.translate("TradeOperation", u"dd/MM/yyyy", None))
        self.symbol_label.setText(QCoreApplication.translate("TradeOperation", u"Ass&et", None))
        self.qty_label.setText(QCoreApplication.translate("TradeOperation", u"&Qty", None))
        self.currency_price.setText(QCoreApplication.translate("TradeOperation", u"CUR", None))
        self.total_label.setText(QCoreApplication.translate("TradeOperation", u"T&otal", None))
#if QT_CONFIG(tooltip)
        self.total_edit.setToolTip(QCoreApplication.translate("TradeOperation", u"Quantity multiplied by price, without the fee. Type it to have the price calculated", None))
#endif // QT_CONFIG(tooltip)
        self.currency_total.setText(QCoreApplication.translate("TradeOperation", u"CUR", None))
        self.total_with_fee_label.setText(QCoreApplication.translate("TradeOperation", u"With fee", None))
#if QT_CONFIG(tooltip)
        self.total_with_fee.setToolTip(QCoreApplication.translate("TradeOperation", u"What the account pays for a purchase or receives for a sale", None))
#endif // QT_CONFIG(tooltip)
        self.currency_total_with_fee.setText(QCoreApplication.translate("TradeOperation", u"CUR", None))
        self.number_label.setText(QCoreApplication.translate("TradeOperation", u"#", None))
    # retranslateUi

