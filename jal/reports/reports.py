import os
import logging
import importlib
from time import monotonic
from typing import Iterator
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from PySide6.QtCore import QObject, Signal, Slot
from jal.constants import Setup
from jal.db.settings import JalSettings, FolderFor
from jal.widgets.helpers import sort_menu_items
from jal.data_export.xlsx import XLSX


# Where a report is listed: the two sections of the Reports menu, or the Review menu (lists to work through)
class ReportSection:
    Holdings = 0     # what is held at a date
    Period = 1       # what happened over a period
    Review = 2


class Reports(QObject):
    dbUpdated = Signal()   # an operation was saved from a report window; the ledger must be rebuilt
    show_progress = Signal(bool)
    update_progress = Signal(float)
    PROGRESS_AFTER = 1.0    # seconds a calculation runs before its progress is shown
    ASK_ABOVE = 10.0        # a calculation that needs more seconds than this is confirmed by the user

    def __init__(self, parent, MdiArea):
        super().__init__()
        self.parent = parent
        self._mdi = MdiArea

        self._cancelled = False

        self.items = []
        self.loadReportsList()

    def mdi_area(self):
        return self._mdi

    def loadReportsList(self):
        reports_folder = JalSettings.path(JalSettings.PATH_APP) + Setup.REPORT_PATH
        report_modules = [filename[:-3] for filename in os.listdir(reports_folder) if filename.endswith(".py")]
        for module_name in report_modules:
            logging.debug(f"Trying to load report module: {module_name}")
            module = importlib.import_module(f"jal.reports.{module_name}")
            try:
                report_class_name = getattr(module, "JAL_REPORT_CLASS")
            except AttributeError:
                continue
            try:
                class_instance = getattr(module, report_class_name)
            except AttributeError:
                logging.error(self.tr("Report class can't be loaded: ") + report_class_name)
                continue
            report = class_instance()
            group = report.group if hasattr(report, "group") else ''
            section = report.section if hasattr(report, "section") else ReportSection.Period
            self.items.append({'group': group, 'name': report.name, 'section': section,
                               'module': module, 'window_class': report.window_class})
            logging.debug(f"Report class '{report_class_name}' providing '{report.name}' report has been loaded")
        self.items = sort_menu_items(self.items, lambda item: item['name'], group_of=lambda item: item['group'])
        self.items.sort(key=lambda item: item['section'])   # stable: the order above holds inside a section

    # method is called directly from menu, so it contains QAction that was triggered
    def show(self, action):
        report_loader = self.items[action.data()]
        module = report_loader['module']
        class_instance = getattr(module, report_loader['window_class'])
        report = class_instance(self)
        self._mdi.addWindow(report)

    def show_report(self, window_class, settings, floating=True):
        report = [x for x in self.items if x['window_class'] == window_class]
        if len(report) != 1:
            logging.warning(self.tr("Report not found for window class: ") + window_class)
            return
        report_loader = report[0]
        module = report_loader['module']
        class_instance = getattr(module, report_loader['window_class'])
        report = class_instance(self, settings)
        self._mdi.addWindow(report, floating=floating)

    @Slot()
    def on_cancel(self):
        self._cancelled = True

    # Collects what 'steps' yields into a list. A long calculation shows its progress and can be stopped, a very long
    # one is confirmed first: None is returned if the user gave it up. 'work' is the relative weight of every step.
    def calculate(self, steps: Iterator, work: list):
        results = []
        self._cancelled = False
        started, done, total, shown = monotonic(), 0, sum(work), False
        try:
            for result, weight in zip(steps, work):
                results.append(result)
                done += weight
                if not shown and monotonic() - started > self.PROGRESS_AFTER:
                    left = (monotonic() - started) * (total - done) / done
                    if left > self.ASK_ABOVE and QMessageBox.question(
                            self._mdi, self.tr("Long calculation"),
                            self.tr("This will take about {} seconds. Continue?").format(round(left))) != QMessageBox.Yes:
                        return None
                    shown = True
                    self.show_progress.emit(True)
                if shown:
                    self.update_progress.emit(100.0 * done / total)
                    QApplication.processEvents()
                    if self._cancelled:
                        return None
        finally:
            if shown:
                self.show_progress.emit(False)
        return results

    # Save report content from the model to xls-file chosen by the user
    # 'model' may be a list of (sheet name, model), saved one sheet each
    def save_report(self, name, model):
        folder = JalSettings().getRecentFolder(FolderFor.Report, '.')
        filename, filter = QFileDialog.getSaveFileName(self._mdi, self.tr("Save report to:"),
                                                       folder, self.tr("Excel files (*.xlsx)"))
        if filename:
            if filter == self.tr("Excel files (*.xlsx)") and filename[-5:] != '.xlsx':
                filename = filename + '.xlsx'
        else:
            return
        JalSettings().setRecentFolder(FolderFor.Report, filename)
        report = XLSX(filename)
        for sheet, sheet_model in (model if isinstance(model, list) else [(name, model)]):
            report.output_model(sheet, sheet_model)
        report.save()
        logging.info(self.tr("Report was saved to file ") + f"'{filename}'")

    # Save content of report chart view to png-file chosen by user
    def save_chart(self, chart_view):
        folder = JalSettings().getRecentFolder(FolderFor.Report, '.')
        filename, filter = QFileDialog.getSaveFileName(self._mdi, self.tr("Save report to:"),
                                                       folder, self.tr("PNG-image (*.png)"))
        if filename:
            if filter == self.tr("PNG-image (*.png)") and filename[-5:] != '.png':
                filename = filename + '.png'
        else:
            return
        pixmap = chart_view.grab()
        pixmap.save(filename, "PNG")
