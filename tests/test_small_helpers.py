import zipfile
from decimal import Decimal

import pytest
from PySide6.QtSql import QSqlTableModel

from tests.fixtures import project_root, data_path, prepare_db
from jal.data_export.xlsx import XLSX
from jal.models.common_models import AccountListModel, PeerTreeModel
from jal.db.db import JalDB
from jal.widgets.helpers import prepend_record


@pytest.fixture
def tags_model(prepare_db):
    model = QSqlTableModel(db=JalDB.connection())
    model.setTable("tags")
    model.setEditStrategy(QSqlTableModel.OnManualSubmit)
    model.select()
    return model


# Every value of a list may be converted, as it is for a single record
def test_a_list_is_read_with_a_cast(prepare_db):
    sql = "SELECT 7 AS a, '1.50' AS b UNION ALL SELECT 8, '2' ORDER BY a"
    assert JalDB._read_to_list(sql, cast=[str, Decimal]) == [['7', Decimal('1.50')], ['8', Decimal('2')]]
    assert JalDB._read_to_list(sql, named=True, cast=[int, Decimal])[1] == {'a': 8, 'b': Decimal('2')}
    assert JalDB._read_to_list("SELECT '3' UNION ALL SELECT '4'", cast=[int]) == [3, 4]


def test_a_record_becomes_the_first_row(tags_model):
    rows = tags_model.rowCount()
    record = tags_model.record()
    record.setValue("tag", "new")
    prepend_record(tags_model, record)
    assert tags_model.rowCount() == rows + 1 and tags_model.record(0).value("tag") == "new"


# A row that can't be added is an error in any mode of Python, not only when asserts are on
def test_a_row_that_cant_be_added_is_an_error(tags_model, monkeypatch):
    monkeypatch.setattr(tags_model, 'insertRows', lambda row, count: False)
    with pytest.raises(RuntimeError):
        prepend_record(tags_model, tags_model.record())


def test_models_report_a_row_they_cant_add(prepare_db, monkeypatch):
    for model_class in (AccountListModel, PeerTreeModel):
        model = model_class(None)
        monkeypatch.setattr(model, 'insertRows', lambda *_args: False)
        with pytest.raises(RuntimeError):
            model.addElement(model.index(0, 0))


# Equal cells share one format, different ones don't
def test_a_workbook_keeps_one_format_of_a_kind(prepare_db, tmp_path):
    report = XLSX(str(tmp_path / "report.xlsx"))
    formats = report.formats
    assert formats.text(1) is formats.text(3) and formats.number(2, tolerance=4) is formats.number(4, tolerance=4)
    kinds = [formats.text(1), formats.text(2), formats.text(1, bold=True), formats.number(1), formats.number(1, tolerance=4),
             formats.number(1, estimate=True), formats.column_footer(), formats.column_footer(estimate=True)]
    assert len({id(x) for x in kinds}) == len(kinds)
    sheet = report.workbook.add_worksheet("A")
    for row in range(5):
        sheet.write(row, 0, row, formats.number(1))
    assert report.save()
    with zipfile.ZipFile(tmp_path / "report.xlsx") as book:
        assert book.read("xl/worksheets/sheet1.xml").count(b"<v>") == 5
