from PySide6.QtWidgets import QDialog, QMessageBox, QInputDialog

from tests.fixtures import project_root
from jal.constants import AssetLocation
from jal.data_import.statement import Statement
import jal.widgets.import_questions as import_questions
from jal.widgets.import_questions import ImportDialogs


# Stands in for SelectTokenActionDialog: reports the choice it is built with
built = []      # keyword arguments of every stand-in dialog built


def _token_dialog(result, action, target):
    class Dialog:
        Merge, CreateNew, Discard = 11, 12, 13   # unlike Statement.TOKEN_* so that the mapping is tested

        def __init__(self, *args, **kwargs):
            built.append(kwargs)
            self.action = getattr(self, action)
            self.target_asset_id = target

        def exec(self):
            return result
    return Dialog


def test_token_action_maps_the_dialog_choice(monkeypatch):
    for action, expected in (('Merge', Statement.TOKEN_MERGE), ('CreateNew', Statement.TOKEN_CREATE_NEW),
                             ('Discard', Statement.TOKEN_DISCARD)):
        monkeypatch.setattr(import_questions, 'SelectTokenActionDialog', _token_dialog(QDialog.Accepted, action, 7))
        assert ImportDialogs().ask_token_action('Tether', 'USDT', 'Tron', 'T', [(7, 'USDT')], 1, set(), set()) == (expected, 7)


def test_token_action_passes_the_occupied_targets_on(monkeypatch):
    monkeypatch.setattr(import_questions, 'SelectTokenActionDialog', _token_dialog(QDialog.Accepted, 'CreateNew', 0))
    ImportDialogs().ask_token_action('Tether', 'USDT', 'Ethereum', '0x5', [(7, 'USDT')], 1, set(), {7})
    assert built[-1]['occupied'] == {7}


def test_a_closed_token_dialog_creates_a_new_asset(monkeypatch):
    monkeypatch.setattr(import_questions, 'SelectTokenActionDialog', _token_dialog(QDialog.Rejected, 'Merge', 7))
    assert ImportDialogs().ask_token_action('Tether', 'USDT', 'Tron', 'T', [(7, 'USDT')], 1, set(), set()) == \
           (Statement.TOKEN_CREATE_NEW, 0)


def test_venue_is_the_one_picked_by_name(monkeypatch):
    venues = [AssetLocation.NYSE_EXCHANGE, AssetLocation.FRA_EXCHANGE]
    names = ['NYSE', 'FRA', 'New listing']
    for picked, accepted, expected in (('FRA', True, AssetLocation.FRA_EXCHANGE),
                                       ('New listing', True, AssetLocation.UNDEFINED),
                                       ('NYSE', False, AssetLocation.UNDEFINED)):
        monkeypatch.setattr(QInputDialog, 'getItem', lambda *args, **kwargs: (picked, accepted))
        assert ImportDialogs().ask_venue('Venue', 'Where?', venues, names) == expected


def test_yes_no_questions_follow_the_answer(project_root, monkeypatch):
    dialogs = ImportDialogs()
    for answer, expected in ((QMessageBox.Yes, True), (QMessageBox.No, False)):
        monkeypatch.setattr(QMessageBox, 'question', lambda *args, **kwargs: answer)
        monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: answer)
        assert dialogs.ask_same_security('t', 'x') is expected
        assert dialogs.ask_rename('t', 'x') is expected
        assert dialogs.ask_venue_fill('t', 'x') is expected
        assert dialogs.ask_older_statement('t', 'x') is expected
