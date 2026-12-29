from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QLineEdit, QStyle, QStyleOptionFrame, QStylePainter, QToolTip


# ----------------------------------------------------------------------------------------------------------------------
# A text field that shows a text too long for it from the first character, with '…' at the end, until it is edited.
# The tooltip gives the whole text, and text() always holds it.
class ElidedEdit(QLineEdit):
    TEXT_MARGIN = 2   # QLineEdit draws its text this far from the contents rectangle

    # Qt leaves the cursor behind the last character of a new text and scrolls to it. This isn't done on textChanged,
    # as that comes from typing too, where a moved cursor would put the next character in a wrong place
    def setText(self, text):
        super().setText(text)
        self.show_start()

    def show_start(self):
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
            self.end(False)                                                 # so that the beginning stays in view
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
        painter.drawItemText(rect, int(self.alignment() | Qt.AlignVCenter), option.palette, self.isEnabled(),
                             self.fontMetrics().elidedText(self.text(), Qt.ElideRight, rect.width()), QPalette.Text)

    def event(self, event):
        if event.type() == QEvent.ToolTip and self.is_cut():
            QToolTip.showText(event.globalPos(), '\n'.join(x for x in (self.text(), self.toolTip()) if x), self)
            return True
        return super().event(event)
