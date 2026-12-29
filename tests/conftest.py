import pytest

from jal.db.db import JalDB


# Every test has a database folder of its own, so none can open a real ledger, and gets errors as exceptions.
# It has a MonkeyPatch of its own, as a test may undo the shared one.
@pytest.fixture(autouse=True)
def isolated_jal(tmp_path):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(JalDB, 'db_folder', str(tmp_path))
        patch.setattr(JalDB, 'raise_errors', True)
        yield
