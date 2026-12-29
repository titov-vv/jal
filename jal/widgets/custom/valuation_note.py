from PySide6.QtWidgets import QLabel
from jal.db.valuation import ValuationGaps
from jal.db.display_format import ts2d


# ----------------------------------------------------------------------------------------------------------------------
# The line under a table that says what its totals are short of. It is hidden when there is nothing to say.
class ValuationNote(QLabel):
    MAX_NAMES = 5    # the rest is counted, and listed in the tooltip

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setVisible(False)

    def showGaps(self, gaps: ValuationGaps) -> None:
        missing, old = gaps.missing(), gaps.old()
        text, details = [], []
        if missing:
            text.append(self.tr("No price or rate, counted as zero: ") + self._names(missing))
            details += [self.tr("{}: no price or rate").format(x) for x in missing]
        if old:
            text.append(self.tr("Price is over {} days old: ").format(gaps.MAX_AGE // 86400) + self._names([x[0] for x in old]))
            details += [self.tr("{}: last price of {}").format(name, ts2d(timestamp)) for name, timestamp in old]
            details.append(self.tr("An asset no longer traded isn't listed here if its attribute \"don't load quotes\" is set"))
        self.setText("⚠ " + ". ".join(text) if text else '')
        self.setToolTip('\n'.join(details))
        self.setVisible(bool(text))

    def _names(self, names: list) -> str:
        shown = ', '.join(names[:self.MAX_NAMES])
        rest = len(names) - self.MAX_NAMES
        return shown + self.tr(" and {} more").format(rest) if rest > 0 else shown
