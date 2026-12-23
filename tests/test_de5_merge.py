import json
import pytest
from PySide6.QtWidgets import QWidget

from tests.fixtures import project_root, data_path, prepare_db
from jal.data_export.ru_ndfl3 import Ru_NDFL3
from jal.widgets.tax_widget import TaxMergeDialog


def _write(path, content) -> str:
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(content, f, ensure_ascii=False)
    return str(path)


def _merge(filenames):
    return Ru_NDFL3.merge_de5(filenames)


# Foreign income lines and Russian sources of every file are kept, counters follow them; any other key is taken from the fullest file
def test_de5_files_are_merged(prepare_db, tmp_path):
    first = _write(tmp_path / "a.de5", {
        "Person": {"Name": "", "INN": ""},
        "CurrencyIncomeList": [{"IncomeSource": "Broker A", "IncomeSum": 10.0}],
        "CurrencyQuantity": 1,
        "SourseInfoList": [{"SourseName": "A"}], "SourseInfoQuantity": 1
    })
    second = _write(tmp_path / "b.de5", {
        "Person": {"Name": "Ivanov", "INN": "123"},
        "CurrencyIncomeList": [{"IncomeSource": "Broker B", "IncomeSum": 20.0},
                               {"IncomeSource": "Broker B", "IncomeSum": 5.0}],
        "CurrencyQuantity": 2,
        "SourseInfoList": [{"SourseName": "B"}, {"SourseName": "C"}], "SourseInfoQuantity": 2
    })
    merged = _merge([first, second])
    assert [x['IncomeSum'] for x in merged['CurrencyIncomeList']] == [10.0, 20.0, 5.0]
    assert merged['CurrencyQuantity'] == 3
    assert merged['Person'] == {"Name": "Ivanov", "INN": "123"}
    assert merged['SourseInfoList'] == [{"SourseName": "A"}, {"SourseName": "B"}, {"SourseName": "C"}]
    assert merged['SourseInfoQuantity'] == 3


def _source(name, amounts, inn="", oktmo="") -> dict:
    return {"INN": inn, "KPP": "", "OKTMO": oktmo, "SourseName": name, "IsPrimaryWork": False,
            "Income13List": [{"IncomeCod": "1540", "IncomeSum": x} for x in amounts], "Income15List": [],
            "IncomeSum13": round(sum(amounts), 2), "HoldSum13": 1.1}


# A Russian source met in two files has the lines of both, and its sums say so; another INN or OKTMO is another source
def test_de5_russian_sources_are_merged(prepare_db, tmp_path):
    files = [
        {"ContentSet": 1, "CurrencyIncomeList": [{"IncomeSum": 1.0}, {"IncomeSum": 2.0}], "SourseInfoList": []},
        {"ContentSet": 11, "CurrencyIncomeList": [], "SourseInfoList": [_source("Wallet", [0.1, 0.2])]},
        {"ContentSet": 11, "CurrencyIncomeList": [], "SourseInfoList": [
            _source("Wallet", [100.55]), _source("Wallet", [7.0], inn="77"), _source("Wallet", [8.0], oktmo="45")]}
    ]
    merged = _merge([_write(tmp_path / f"{i}.de5", x) for i, x in enumerate(files)])
    sources = merged['SourseInfoList']
    assert [x['IncomeSum13'] for x in sources] == [100.85, 7.0, 8.0]
    assert [x['IncomeSum'] for x in sources[0]['Income13List']] == [0.1, 0.2, 100.55]
    assert (sources[0]['HoldSum13'], sources[0]['IsPrimaryWork'], sources[0]['Income15List']) == (2.2, False, [])
    assert (merged['ContentSet'], merged['SourseInfoQuantity'], merged['CurrencyQuantity']) == (11, 3, 2)
    foreign_only = _merge([str(tmp_path / "0.de5"), str(tmp_path / "0.de5")])
    assert (foreign_only['ContentSet'], foreign_only['SourseInfoList']) == (1, [])


def test_de5_merge_refuses_what_it_cannot_read(prepare_db, tmp_path):
    broken = tmp_path / "broken.de5"
    broken.write_text("not json", encoding='utf-8')
    with pytest.raises(ValueError, match="broken.de5"):
        _merge([str(broken)])
    a_list = _write(tmp_path / "list.de5", [1, 2])
    with pytest.raises(ValueError, match="list.de5"):
        _merge([a_list])


# The dialog writes the merge of the files it lists into the file it names
def test_merge_dialog_writes_the_merged_file(prepare_db, tmp_path):
    first = _write(tmp_path / "a.de5", {"CurrencyIncomeList": [{"IncomeSum": 1.0}], "CurrencyQuantity": 1})
    second = _write(tmp_path / "b.de5", {"CurrencyIncomeList": [{"IncomeSum": 2.0}], "CurrencyQuantity": 1})
    parent = QWidget()
    dialog = TaxMergeDialog(parent)
    dialog.ui.InputFilesList.addItems([first, second])
    dialog.ui.OutputFileName.setText(str(tmp_path / "merged.de5"))
    dialog.accept()
    with open(tmp_path / "merged.de5", 'r', encoding='utf-8') as f:
        merged = json.load(f)
    assert merged['CurrencyQuantity'] == 2
