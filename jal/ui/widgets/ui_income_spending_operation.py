# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'income_spending_operation.ui'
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
    QHeaderView, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QSpacerItem, QWidget)

from jal.widgets.account_select import (AccountCurrencyLabel, OptionalCurrencyComboBox)
from jal.widgets.custom.tableview_with_footer import TableViewWithFooter
from jal.widgets.reference_selector import ReferenceSelectorWidget

class Ui_IncomeSpendingOperation(object):
    def setupUi(self, IncomeSpendingOperation):
        if not IncomeSpendingOperation.objectName():
            IncomeSpendingOperation.setObjectName(u"IncomeSpendingOperation")
        IncomeSpendingOperation.resize(968, 231)
        self.layout = QGridLayout(IncomeSpendingOperation)
        self.layout.setObjectName(u"layout")
        self.note = QLineEdit(IncomeSpendingOperation)
        self.note.setObjectName(u"note")

        self.layout.addWidget(self.note, 2, 10, 1, 1)

        self.number_label = QLabel(IncomeSpendingOperation)
        self.number_label.setObjectName(u"number_label")

        self.layout.addWidget(self.number_label, 0, 8, 1, 1)

        self.number = QLineEdit(IncomeSpendingOperation)
        self.number.setObjectName(u"number")
        self.number.setReadOnly(True)

        self.layout.addWidget(self.number, 0, 10, 1, 1)

        self.account_label = QLabel(IncomeSpendingOperation)
        self.account_label.setObjectName(u"account_label")

        self.layout.addWidget(self.account_label, 1, 5, 1, 1)

        self.date_label = QLabel(IncomeSpendingOperation)
        self.date_label.setObjectName(u"date_label")

        self.layout.addWidget(self.date_label, 1, 0, 1, 1)

        self.add_button = QPushButton(IncomeSpendingOperation)
        self.add_button.setObjectName(u"add_button")

        self.layout.addWidget(self.add_button, 2, 1, 1, 1)

        self.del_button = QPushButton(IncomeSpendingOperation)
        self.del_button.setObjectName(u"del_button")

        self.layout.addWidget(self.del_button, 2, 3, 1, 1)

        self.copy_button = QPushButton(IncomeSpendingOperation)
        self.copy_button.setObjectName(u"copy_button")

        self.layout.addWidget(self.copy_button, 2, 2, 1, 1)

        self.accountCurrencyBox = QHBoxLayout()
        self.accountCurrencyBox.setSpacing(3)
        self.accountCurrencyBox.setObjectName(u"accountCurrencyBox")
        self.accountCurrencyBox.setContentsMargins(0, 0, 0, 0)
        self.account_widget = ReferenceSelectorWidget(IncomeSpendingOperation)
        self.account_widget.setObjectName(u"account_widget")

        self.accountCurrencyBox.addWidget(self.account_widget)

        self.currency = AccountCurrencyLabel(IncomeSpendingOperation)
        self.currency.setObjectName(u"currency")

        self.accountCurrencyBox.addWidget(self.currency)


        self.layout.addLayout(self.accountCurrencyBox, 1, 6, 1, 1)

        self.note_label = QLabel(IncomeSpendingOperation)
        self.note_label.setObjectName(u"note_label")

        self.layout.addWidget(self.note_label, 2, 8, 1, 1)

        self.tax_box = QHBoxLayout()
        self.tax_box.setObjectName(u"tax_box")
        self.tax_spacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.tax_box.addItem(self.tax_spacer)

        self.tax_icon = QLabel(IncomeSpendingOperation)
        self.tax_icon.setObjectName(u"tax_icon")

        self.tax_box.addWidget(self.tax_icon)

        self.tax_decisions = QLineEdit(IncomeSpendingOperation)
        self.tax_decisions.setObjectName(u"tax_decisions")
        self.tax_decisions.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tax_decisions.setReadOnly(True)

        self.tax_box.addWidget(self.tax_decisions)


        self.layout.addLayout(self.tax_box, 0, 1, 1, 7)

        self.commit_button = QPushButton(IncomeSpendingOperation)
        self.commit_button.setObjectName(u"commit_button")
        self.commit_button.setEnabled(False)

        self.layout.addWidget(self.commit_button, 0, 12, 1, 1)

        self.peer_label = QLabel(IncomeSpendingOperation)
        self.peer_label.setObjectName(u"peer_label")

        self.layout.addWidget(self.peer_label, 2, 5, 1, 1)

        self.timestamp_editor = QDateTimeEdit(IncomeSpendingOperation)
        self.timestamp_editor.setObjectName(u"timestamp_editor")
        self.timestamp_editor.setCalendarPopup(True)
        self.timestamp_editor.setTimeSpec(Qt.TimeSpec.UTC)

        self.layout.addWidget(self.timestamp_editor, 1, 1, 1, 3)

        self.main_label = QLabel(IncomeSpendingOperation)
        self.main_label.setObjectName(u"main_label")
        font = QFont()
        font.setBold(True)
        self.main_label.setFont(font)

        self.layout.addWidget(self.main_label, 0, 0, 1, 1)

        self.details_label = QLabel(IncomeSpendingOperation)
        self.details_label.setObjectName(u"details_label")

        self.layout.addWidget(self.details_label, 2, 0, 1, 1)

        self.revert_button = QPushButton(IncomeSpendingOperation)
        self.revert_button.setObjectName(u"revert_button")
        self.revert_button.setEnabled(False)
        self.revert_button.setAcceptDrops(False)

        self.layout.addWidget(self.revert_button, 0, 13, 1, 1)

        self.peer_widget = ReferenceSelectorWidget(IncomeSpendingOperation)
        self.peer_widget.setObjectName(u"peer_widget")

        self.layout.addWidget(self.peer_widget, 2, 6, 1, 1)

        self.details_table = TableViewWithFooter(IncomeSpendingOperation)
        self.details_table.setObjectName(u"details_table")
        self.details_table.setAlternatingRowColors(True)
        self.details_table.verticalHeader().setVisible(False)
        self.details_table.verticalHeader().setMinimumSectionSize(20)

        self.layout.addWidget(self.details_table, 3, 0, 1, 14)

        self.horizontal_spacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.layout.addItem(self.horizontal_spacer, 2, 11, 1, 1)

        self.a_currency = OptionalCurrencyComboBox(IncomeSpendingOperation)
        self.a_currency.setObjectName(u"a_currency")

        self.layout.addWidget(self.a_currency, 1, 10, 1, 1)

        self.accountGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.layout.addItem(self.accountGroupSpacer, 1, 4, 1, 1)

        self.noteGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.layout.addItem(self.noteGroupSpacer, 2, 7, 1, 1)

        self.currencyGroupSpacer = QSpacerItem(0, 20, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)

        self.layout.addItem(self.currencyGroupSpacer, 1, 9, 1, 1)

#if QT_CONFIG(shortcut)
        self.number_label.setBuddy(self.number)
        self.account_label.setBuddy(self.account_widget)
        self.date_label.setBuddy(self.timestamp_editor)
        self.note_label.setBuddy(self.note)
        self.peer_label.setBuddy(self.peer_widget)
#endif // QT_CONFIG(shortcut)
        QWidget.setTabOrder(self.timestamp_editor, self.account_widget)
        QWidget.setTabOrder(self.account_widget, self.a_currency)
        QWidget.setTabOrder(self.a_currency, self.peer_widget)
        QWidget.setTabOrder(self.peer_widget, self.note)
        QWidget.setTabOrder(self.note, self.number)
        QWidget.setTabOrder(self.number, self.add_button)
        QWidget.setTabOrder(self.add_button, self.copy_button)
        QWidget.setTabOrder(self.copy_button, self.del_button)
        QWidget.setTabOrder(self.del_button, self.details_table)
        QWidget.setTabOrder(self.details_table, self.commit_button)
        QWidget.setTabOrder(self.commit_button, self.revert_button)

        self.retranslateUi(IncomeSpendingOperation)

        QMetaObject.connectSlotsByName(IncomeSpendingOperation)
    # setupUi

    def retranslateUi(self, IncomeSpendingOperation):
        IncomeSpendingOperation.setWindowTitle(QCoreApplication.translate("IncomeSpendingOperation", u"Form", None))
        self.number_label.setText(QCoreApplication.translate("IncomeSpendingOperation", u"#", None))
        self.account_label.setText(QCoreApplication.translate("IncomeSpendingOperation", u"&Account", None))
        self.date_label.setText(QCoreApplication.translate("IncomeSpendingOperation", u"Dat&e/Time", None))
#if QT_CONFIG(tooltip)
        self.add_button.setToolTip(QCoreApplication.translate("IncomeSpendingOperation", u"Add detail", None))
#endif // QT_CONFIG(tooltip)
        self.add_button.setText("")
#if QT_CONFIG(tooltip)
        self.del_button.setToolTip(QCoreApplication.translate("IncomeSpendingOperation", u"Remove detail", None))
#endif // QT_CONFIG(tooltip)
        self.del_button.setText("")
#if QT_CONFIG(tooltip)
        self.copy_button.setToolTip(QCoreApplication.translate("IncomeSpendingOperation", u"Copy detail", None))
#endif // QT_CONFIG(tooltip)
        self.copy_button.setText("")
        self.currency.setText(QCoreApplication.translate("IncomeSpendingOperation", u"CUR", None))
        self.note_label.setText(QCoreApplication.translate("IncomeSpendingOperation", u"&Note", None))
#if QT_CONFIG(tooltip)
        self.tax_icon.setToolTip(QCoreApplication.translate("IncomeSpendingOperation", u"Tax treatment", None))
#endif // QT_CONFIG(tooltip)
#if QT_CONFIG(tooltip)
        self.commit_button.setToolTip(QCoreApplication.translate("IncomeSpendingOperation", u"Commit changes", None))
#endif // QT_CONFIG(tooltip)
        self.commit_button.setText("")
        self.peer_label.setText(QCoreApplication.translate("IncomeSpendingOperation", u"&Peer", None))
        self.timestamp_editor.setDisplayFormat(QCoreApplication.translate("IncomeSpendingOperation", u"dd/MM/yyyy hh:mm:ss", None))
#if QT_CONFIG(tooltip)
        self.main_label.setToolTip(QCoreApplication.translate("IncomeSpendingOperation", u"Money arriving from, or going to, the outside world: a salary, a purchase, a bill", None))
#endif // QT_CONFIG(tooltip)
        self.main_label.setText(QCoreApplication.translate("IncomeSpendingOperation", u"Income / Spending", None))
        self.details_label.setText(QCoreApplication.translate("IncomeSpendingOperation", u"Details", None))
#if QT_CONFIG(tooltip)
        self.revert_button.setToolTip(QCoreApplication.translate("IncomeSpendingOperation", u"Cancel changes", None))
#endif // QT_CONFIG(tooltip)
        self.revert_button.setText("")
    # retranslateUi

