import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import subprocess
import sys
import zipfile

import pytest
from PySide6.QtCore import QBuffer, QEventLoop, QProcess, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from tests.fixtures import project_root, data_path, prepare_db
from jal.db.settings import JalSettings
from jal.optional_packages import OptionalPackage
from jal.data_import import receipt_ocr
from jal.data_import.receipt_ocr import ReceiptOcr, SECOND_READING_SETTING
from jal.data_import.receipt_ocr_worker import fragment

# A worker that answers at once: 'bad' files fail and a 'crash' file ends it
WORKER = """
import json, sys
for line in sys.stdin:
    request = json.loads(line)
    if "crash" in request["file"]:
        sys.exit(3)
    if "bad" in request["file"]:
        print(json.dumps({"file": request["file"], "error": "no image"}), flush=True)
    else:
        print(json.dumps({"file": request["file"], "engine": "test/1",
                          "fragments": [{"page": x, "text": y} for x, y in request["pages"]]}), flush=True)
"""


@pytest.fixture
def ocr(prepare_db, tmp_path, monkeypatch):
    path = tmp_path / "worker.py"
    path.write_text(WORKER)
    monkeypatch.setattr(ReceiptOcr, "WORKER", str(path))
    ocr = ReceiptOcr()
    ocr.answers = []
    ocr.read.connect(lambda file, reading: ocr.answers.append((file, reading)))
    ocr.failed.connect(lambda file, reason: ocr.answers.append((file, reason)))
    yield ocr
    ocr.stop()


def _wait(ocr, count):
    loop = QEventLoop()
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if len(ocr.answers) >= count else None)
    timer.start(10)
    QTimer.singleShot(10000, loop.quit)
    loop.exec()
    assert len(ocr.answers) == count


def test_second_reading_takes_the_packages_and_the_setting(prepare_db, monkeypatch):
    monkeypatch.setattr(OptionalPackage, "state", lambda self: OptionalPackage.INSTALLED)
    assert ReceiptOcr.enabled()                                  # on, unless the user turns it off
    JalSettings().setValue(SECOND_READING_SETTING, False)
    assert not ReceiptOcr.enabled()
    JalSettings().setValue(SECOND_READING_SETTING, True)
    monkeypatch.setattr(OptionalPackage, "state", lambda self: "missing")
    assert not ReceiptOcr.enabled()


def test_receipts_are_read_one_after_another(ocr):
    for name in ("a", "bad", "c", "c"):                          # one that waits isn't added again
        ocr.add(name, [(1, "scan-1.jpg")])
    _wait(ocr, 3)
    reading = {"engine": "test/1", "fragments": [{"page": 1, "text": "scan-1.jpg"}]}
    assert ocr.answers == [("a", reading), ("bad", "no image"), ("c", reading)]
    assert not ocr.is_busy()
    ocr.add("d", [])                                             # while the process is ending
    _wait(ocr, 4)
    assert ocr.answers[-1] == ("d", {"engine": "test/1", "fragments": []})


def test_crash_drops_what_waits(ocr):
    for name in ("a", "crash", "c"):
        ocr.add(name, [])
    _wait(ocr, 3)
    assert [x[0] for x in ocr.answers] == ["a", "crash", "c"] and ocr.answers[2][1] == "exit code 3"
    ocr.add("d", [])                                             # a later receipt gets a new process
    _wait(ocr, 4)
    assert ocr.answers[-1][1]["engine"] == "test/1"


def test_process_that_cant_start(ocr, monkeypatch):
    monkeypatch.setattr(sys, "executable", "/nonexistent/python")
    ocr.add("a", [])
    _wait(ocr, 1)
    assert "can't be started" in ocr.answers[0][1] and not ocr.is_busy()


# Windows reports it from within start(), other systems later
def test_process_that_fails_at_once(ocr, monkeypatch):
    class FailsAtOnce(QProcess):
        def start(self, *args):
            self.errorOccurred.emit(QProcess.FailedToStart)

    monkeypatch.setattr(receipt_ocr, "QProcess", FailsAtOnce)
    ocr.add("a", [])
    assert "can't be started" in ocr.answers[0][1] and not ocr.is_busy()


def test_stop_forgets_the_queue(ocr):
    ocr.add("a", [])
    ocr.stop()
    assert not ocr.is_busy() and ocr.answers == []
    ocr.add("b", [])
    _wait(ocr, 1)
    assert ocr.answers[0][0] == "b"


def test_fragment_has_the_boxes_of_its_words():
    line = fragment(2, [[100.4, 50], [300.4, 54], [300, 94], [100, 90]], "LEITE  1,99", 0.98765)
    assert line == {"page": 2, "text": "LEITE  1,99", "bbox": [100, 50, 200, 44],
                    "corners": [100, 50, 300, 54, 300, 94, 100, 90],
                    "words": [{"text": "LEITE", "confidence": 0.988, "bbox": [100, 50, 91, 44]},
                              {"text": "1,99", "confidence": 0.988, "bbox": [228, 50, 73, 44]}]}


# The real engine reads a page drawn here; its answer comes alone on the standard output
def test_worker_reads_an_image(prepare_db, tmp_path):
    pytest.importorskip("rapidocr", exc_type=ImportError)
    pytest.importorskip("onnxruntime", exc_type=ImportError)
    image = QImage(900, 500, QImage.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    font = QFont("DejaVu Sans Mono")
    font.setPixelSize(48)
    painter.setFont(font)
    painter.drawText(40, 120, "BANANA MADEIRA   1,99")
    painter.drawText(40, 240, "TOTAL            1,99")
    painter.end()
    buffer = QBuffer()
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "PNG")
    path = str(tmp_path / "a.jalr")
    with zipfile.ZipFile(path, 'w') as container:
        container.writestr("scan-1.png", bytes(buffer.data()))
    requests = [{"file": path, "pages": [[1, "scan-1.png"]]}, {"file": path, "pages": [[1, "scan-2.png"]]}]
    result = subprocess.run([sys.executable, "-P", ReceiptOcr.WORKER], capture_output=True, text=True, timeout=120,
                            input="".join(json.dumps(x) + "\n" for x in requests))
    answers = [json.loads(x) for x in result.stdout.splitlines()]
    assert len(answers) == 2 and "scan-2.png" in answers[1]["error"]
    words = [w["text"] for x in answers[0]["fragments"] for w in x["words"]]
    assert "BANANA" in words and words.count("1,99") == 2 and answers[0]["engine"].startswith("rapidocr/")
