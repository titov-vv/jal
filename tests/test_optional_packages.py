import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys

import pytest
from PySide6.QtGui import QGuiApplication

from tests.fixtures import project_root, data_path, prepare_db
import jal.data_import.receipt_ocr
import jal.data_import.receipt_pdf
import jal.data_import.receipt_receive_dlg
from jal.optional_packages import OptionalPackage, OptionalPackages
from jal.widgets.preferences_dialog import PackagesWidget, PreferencesDialog


@pytest.fixture
def packages(tmp_path, monkeypatch):
    (tmp_path / "jal_present.py").write_text("")
    (tmp_path / "jal_without_library.py").write_text("raise ImportError('Unable to find the shared library')")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(OptionalPackages, "_packages", [])
    for package in (OptionalPackage("present", "One thing", "jal_present"),
                    OptionalPackage("absent", "Another thing", "jal_absent.submodule"),
                    OptionalPackage("broken", "The third", "jal_without_library", library="zbar")):
        OptionalPackages.register(package)


def test_what_packages_there_are(packages):
    assert [(x.name, x.state()) for x in OptionalPackages.all()] == [
        ("absent", OptionalPackage.MISSING), ("broken", OptionalPackage.NO_LIBRARY), ("present", OptionalPackage.INSTALLED)]
    OptionalPackages.register(OptionalPackage("present", "Twice", "jal_present"))
    assert len(OptionalPackages.all()) == 3


def test_command_installs_what_is_missing(packages, monkeypatch):
    monkeypatch.setattr(sys, "executable", "/opt/python")
    assert OptionalPackages.install_command() == "/opt/python -m pip install absent"
    monkeypatch.setattr(sys, "executable", "C:\\Program Files\\python.exe")
    assert OptionalPackages.install_command() == '"C:\\Program Files\\python.exe" -m pip install absent'
    monkeypatch.setattr(OptionalPackages, "_packages", [OptionalPackage("present", "", "jal_present")])
    assert OptionalPackages.install_command() == ''


def test_packages_are_shown_in_preferences(prepare_db, packages, monkeypatch):
    dialog = PreferencesDialog()
    widget = dialog.findChild(PackagesWidget)
    rows = [[widget.list.topLevelItem(i).text(x) for x in range(3)] for i in range(widget.list.topLevelItemCount())]
    assert rows == [["absent", "Another thing", "not installed"],
                    ["broken", "The third", "installed, but the system library 'zbar' is missing"],
                    ["present", "One thing", "installed"]]
    widget.copy.click()
    assert QGuiApplication.clipboard().text() == OptionalPackages.install_command() == widget.command.text()
    assert dialog.ui.PagesList.item(dialog.ui.PagesList.count() - 1).text() == "Optional packages"
    dialog.accept()                                             # there is nothing to store
    monkeypatch.setattr(OptionalPackages, "_packages", [OptionalPackage("present", "", "jal_present")])
    widget = PackagesWidget()
    assert widget.command.isHidden() and widget.copy.isHidden() and widget.hint.isHidden()


# Every package that a module of jal does without is on the list
def test_packages_of_receipts_are_registered():
    assert {x.name for x in OptionalPackages.all()} >= {"pypdf", "pyzbar", "rapidocr", "onnxruntime", "asyncssh",
                                                          "segno"}
