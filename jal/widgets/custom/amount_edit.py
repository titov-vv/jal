from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QLineEdit, QStyle, QStyleOptionFrame, QStylePainter, QToolTip
from jal.db.helpers import delocalize_decimal, reads_as_decimal


# ----------------------------------------------------------------------------------------------------------------------
# A field for an amount, a quantity or a price. A number too long for it is shown from its first digit and ends with
# '…' until the field is edited, and is given in full in the tooltip. text() always holds every digit.
class AmountEdit(QLineEdit):
    TEXT_MARGIN = 2   # QLineEdit draws its text this far from the contents rectangle

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

    # The number in the field (0 if it is empty), None if its text isn't a number
    def number(self):
        return delocalize_decimal(self.text()) if reads_as_decimal(self.text()) else None

    # Qt leaves the cursor behind the last digit of a new text and scrolls to it. This isn't done on textChanged, as
    # that comes from typing too, where a moved cursor would put the next digit in a wrong place
    def setText(self, text):
        super().setText(text)
        if not self.hasFocus():
            self.setCursorPosition(0)

    def _text_rect(self):
        option = QStyleOptionFrame()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SE_LineEditContents, option, self)
        return rect.marginsRemoved(self.textMargins()).adjusted(self.TEXT_MARGIN, 0, -self.TEXT_MARGIN, 0)

    def is_cut(self) -> bool:
        return self.fontMetrics().horizontalAdvance(self.text()) > self._text_rect().width()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if self.hasSelectedText() and self.selectedText() == self.text():   # entered by a key: selected from the end,
            self.end(False)                                                 # so that the first digits stay in view
            self.cursorBackward(True, len(self.text()))

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() not in (Qt.PopupFocusReason, Qt.ActiveWindowFocusReason):   # these come back to the same place
            self.setCursorPosition(0)

    def paintEvent(self, event):
        super().paintEvent(event)   # always, as it also scrolls the text to the cursor
        if self.hasFocus() or not self.is_cut():
            return
        option = QStyleOptionFrame()
        self.initStyleOption(option)
        rect = self._text_rect()
        painter = QStylePainter(self)
        painter.drawPrimitive(QStyle.PE_PanelLineEdit, option)
        painter.drawItemText(rect, int(self.alignment()), option.palette, self.isEnabled(),
                             self.fontMetrics().elidedText(self.text(), Qt.ElideRight, rect.width()), QPalette.Text)

    def event(self, event):
        if event.type() == QEvent.ToolTip and self.is_cut():
            QToolTip.showText(event.globalPos(), '\n'.join(x for x in (self.text(), self.toolTip()) if x), self)
            return True
        return super().event(event)
