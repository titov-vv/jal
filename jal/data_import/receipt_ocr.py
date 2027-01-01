import json
import logging
import os
import sys
from PySide6.QtCore import QObject, QProcess, QT_TRANSLATE_NOOP, Signal
from jal.db.settings import JalSettings
from jal.db.settings_registry import SettingDescriptor, SettingsRegistry, SettingType
from jal.optional_packages import OptionalPackage, OptionalPackages

SECOND_READING_SETTING = "ReceiptSecondReading"

SettingsRegistry.register(SettingDescriptor(
    key=SECOND_READING_SETTING,
    page=QT_TRANSLATE_NOOP("Preferences", "Import"),
    label=QT_TRANSLATE_NOOP("Preferences", "Read receipt scans a second time"),
    type=SettingType.Boolean,
    default=True,
    tooltip=QT_TRANSLATE_NOOP("Preferences",
                              "The text of a scan is read on this computer too, while the receipt window is open, and "
                              "the reading that adds up is used. It needs the packages 'rapidocr' and 'onnxruntime'.")))
_OCR = [OptionalPackage("rapidocr", QT_TRANSLATE_NOOP("Preferences", "Second reading of receipt scans"), "rapidocr"),
        OptionalPackage("onnxruntime", QT_TRANSLATE_NOOP("Preferences", "Second reading of receipt scans"), "onnxruntime")]
for _package in _OCR:
    OptionalPackages.register(_package)


# ----------------------------------------------------------------------------------------------------------------------
# Reads the images of receipts one after another in a process of its own, which ends with the last of them
class ReceiptOcr(QObject):
    read = Signal(str, dict)       # path of the receipt, its reading {'engine', 'fragments'}
    failed = Signal(str, str)      # path of the receipt, what was wrong

    WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "receipt_ocr_worker.py")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._queue = []           # requests to the worker, the first one is in work
        self._process = None
        self._closing = False      # the process was told that no more requests come

    # True if the user wants the second reading and what it needs is installed
    @staticmethod
    def enabled() -> bool:
        return JalSettings().getBool(SECOND_READING_SETTING, True) and ReceiptOcr.is_installed()

    @staticmethod
    def is_installed() -> bool:
        return all(x.state() == OptionalPackage.INSTALLED for x in _OCR)

    # 'pages' is a list of (page, name of the image in the file)
    def add(self, path: str, pages: list):
        if any(x["file"] == path for x in self._queue):
            return
        self._queue.append({"file": path, "pages": [list(x) for x in pages]})
        if self._process is None:
            self._start()
        elif len(self._queue) == 1 and not self._closing:
            self._ask()

    def is_busy(self) -> bool:
        return bool(self._queue)

    # True if the receipt is still to be read
    def waits(self, path: str) -> bool:
        return any(x["file"] == path for x in self._queue)

    # The receipt goes next after the one in work
    def hurry(self, path: str):
        self._queue[1:] = sorted(self._queue[1:], key=lambda x: x["file"] != path)

    # Drops what is not read yet
    def stop(self):
        self._queue = []
        if self._process is not None:
            process, self._process = self._process, None
            process.blockSignals(True)
            process.kill()
            process.waitForFinished()
            process.deleteLater()

    def _start(self):
        self._closing = False
        process = self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ForwardedErrorChannel)
        self._process.readyReadStandardOutput.connect(self._on_answer)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)
        self._process.start(sys.executable, ["-P", self.WORKER])     # the folder of the script isn't searched for modules
        if self._process is process:      # Windows reports a failed start at once, and _on_error() has dropped it then
            self._ask()

    def _ask(self):
        self._process.write((json.dumps(self._queue[0]) + "\n").encode('utf-8'))

    def _on_answer(self):
        while self._process is not None and self._process.canReadLine():
            answer = json.loads(bytes(self._process.readLine().data()).decode('utf-8'))
            if not self._queue or answer["file"] != self._queue[0]["file"]:
                continue
            self._queue.pop(0)
            if self._queue:
                self._ask()
            else:
                self._closing = True
                self._process.closeWriteChannel()     # the process ends itself
            if "error" in answer:
                self.failed.emit(answer["file"], answer["error"])
            else:
                self.read.emit(answer["file"], {"engine": answer["engine"], "fragments": answer["fragments"]})

    # Receipts that came while the process was ending go to a new one; after a crash nothing is asked again
    def _on_finished(self, exit_code: int, status):
        self._process.deleteLater()
        self._process = None
        if status != QProcess.NormalExit or exit_code != 0:
            self._drop_all(f"exit code {exit_code}")
        elif self._queue:
            self._start()

    def _on_error(self, error):
        if error == QProcess.FailedToStart:           # no finished() comes then
            self._process.deleteLater()
            self._process = None
            self._drop_all("the process can't be started")

    def _drop_all(self, reason: str):
        dropped, self._queue = self._queue, []
        logging.warning(self.tr("Second reading of receipts has failed") + f": {reason}")
        for request in dropped:
            self.failed.emit(request["file"], reason)
