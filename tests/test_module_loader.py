import importlib

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from jal.data_import import receipt
from jal.data_import.statements import Statements
from jal.module_loader import provided_classes
from jal.net.chain_fetchers.fetchers import ChainFetchers
from jal.reports.reports import Reports


# A package with a good module, one of shared code, one that lacks a dependency and one that names a missing class
@pytest.fixture
def package(tmp_path, monkeypatch):
    folder = tmp_path / "loader_probe"
    folder.mkdir()
    for name, text in {'__init__': "", 'good': "PROVIDES = 'Good'\nclass Good: pass\n", 'shared': "x = 1\n",
                       'broken': "import no_such_library\n", 'misnamed': "PROVIDES = 'Missing'\n",
                       'later': "PROVIDES = 'Later'\nclass Later: pass\n"}.items():
        (folder / f"{name}.py").write_text(text)
    monkeypatch.syspath_prepend(str(tmp_path))
    return "loader_probe"


def test_a_module_that_fails_is_reported_and_skipped(project_root, package, caplog):
    loaded = [(module.__name__, provided.__name__) for module, provided in provided_classes(package, "PROVIDES")]
    assert loaded == [("loader_probe.good", "Good"), ("loader_probe.later", "Later")]
    errors = [x.getMessage() for x in caplog.records if x.levelname == "ERROR"]
    assert len(errors) == 2
    assert "loader_probe.broken" in errors[0] and "no_such_library" in errors[0]
    assert "loader_probe.misnamed.Missing" in errors[1]


# JAL starts without the part that can't be imported
@pytest.mark.parametrize("load, broken", [
    (lambda: [x['module'].__name__ for x in Reports(None, None).items], "jal.reports.tag"),
    (lambda: [x['module'].__name__ for x in Statements(None).items], "jal.data_import.broker_statements.vtb"),
    (lambda: [x['module'].__name__ for x in ChainFetchers(None).items], "jal.net.chain_fetchers.near"),
    (lambda: [x.__module__ for x in receipt._load_profiles().values()], "jal.data_import.shop_receipts.lidl")
], ids=["reports", "statements", "fetchers", "receipts"])
def test_one_broken_module_costs_only_itself(prepare_db, monkeypatch, caplog, load, broken):
    everything = load()
    assert broken in everything
    original = importlib.import_module

    def failing(name, *args):
        if name == broken:
            raise ImportError("a missing library")
        return original(name, *args)
    monkeypatch.setattr(importlib, 'import_module', failing)
    assert load() == [x for x in everything if x != broken]
    assert f"{broken} (a missing library)" in caplog.text
