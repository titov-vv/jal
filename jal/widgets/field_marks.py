from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QWidget
from jal.widgets.reference_selector import ReferenceSelectorWidget
from jal.widgets.theme import Theme, Meaning

INVALID = "jal_invalid"   # dynamic property of a marked field


# Paints a field of an editor as holding an invalid value, or takes the mark away
def mark_invalid(widget: QWidget, invalid: bool = True) -> None:
    widget.setProperty(INVALID, invalid)
    if isinstance(widget, ReferenceSelectorWidget):
        widget.set_invalid(invalid)
        return
    palette = QPalette()   # empty: every role is inherited again
    if invalid:
        color = Theme.fill(Meaning.NEGATIVE)
        palette.setColor(QPalette.Base, color)     # text fields, date editors
        palette.setColor(QPalette.Button, color)   # a combo box that isn't editable
    widget.setPalette(palette)


def is_marked(widget: QWidget) -> bool:
    return bool(widget.property(INVALID))
