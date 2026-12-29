import os
import ast
import sys
import subprocess
import pytest
from os.path import dirname, abspath, join

# Top-level directories inside the 'jal' package. A bare "from db.xxx import ..." resolves only when
# the 'jal' directory itself is on sys.path; run.py and the tests import "from jal.db.xxx ..." instead.
JAL_SUBMODULES = {
    'compile_ui', 'constants', 'create_pro', 'data_export', 'data_import', 'db',
    'img', 'languages', 'models', 'net', 'reports', 'run_designer', 'ui',
    'updates', 'widgets',
}

ROOT_DIR = dirname(dirname(abspath(__file__)))
JAL_DIR = join(ROOT_DIR, 'jal')
TESTS_DIR = join(ROOT_DIR, 'tests')


@pytest.mark.parametrize("top_dir", [JAL_DIR, TESTS_DIR])
def test_no_bare_submodule_imports(top_dir):
    """Every jal/*.py and tests/*.py must import jal modules via the 'jal.' prefix, so that
    the application starts correctly through run.py (jal/ is not on sys.path)."""
    offenders = []
    for cur, _dirs, files in os.walk(top_dir):
        for name in files:
            if not name.endswith('.py'):
                continue
            path = join(cur, name)
            with open(path, encoding='utf-8') as f:
                tree = ast.parse(f.read(), path)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    if node.module.split('.')[0] in JAL_SUBMODULES:
                        offenders.append(f"{path}:{node.lineno}: from {node.module} import ...")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split('.')[0] in JAL_SUBMODULES:
                            offenders.append(f"{path}:{node.lineno}: import {alias.name}")
    assert not offenders, "Imports missing 'jal.' prefix:\n" + "\n".join(offenders)


def test_application_import_chain():
    """Reproduce run.py's import with a clean path (jal/ NOT on sys.path) to catch
    imports that only resolve under the test harness."""
    env = dict(os.environ)
    env['QT_QPA_PLATFORM'] = 'offscreen'
    env['PYTHONPATH'] = ROOT_DIR  # repo root only -- deliberately not jal/
    result = subprocess.run(
        [sys.executable, '-c', 'from jal.jal import main; from jal.widgets.main_window import MainWindow'],
        cwd=ROOT_DIR, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, f"Application import chain failed:\n{result.stderr}"


# Each module of a package imported first, on an empty jal module cache: a cycle that works only in one load order fails
FIRST_IMPORT_SCRIPT = """
import importlib, pkgutil, sys, traceback
package = importlib.import_module(sys.argv[1])
names = [f"{sys.argv[1]}.{x.name}" for x in pkgutil.iter_modules(package.__path__) if not x.ispkg]
failed = []
for name in names:
    for loaded in [x for x in sys.modules if x == 'jal' or x.startswith('jal.')]:
        del sys.modules[loaded]
    try:
        importlib.import_module(name)
    except Exception:
        failed.append(f"{name}: {traceback.format_exc(limit=-1).strip()}")
print("\\n".join(failed))
sys.exit(1 if failed else 0)
"""


@pytest.mark.parametrize("package", ["jal.db", "jal.db.operations", "jal.models", "jal.widgets"])
def test_modules_import_in_any_order(package):
    env = dict(os.environ)
    env['QT_QPA_PLATFORM'] = 'offscreen'
    env['PYTHONPATH'] = ROOT_DIR
    result = subprocess.run([sys.executable, '-c', FIRST_IMPORT_SCRIPT, package], cwd=ROOT_DIR, env=env,
                            capture_output=True, text=True)
    assert result.returncode == 0, f"Modules that fail to import first:\n{result.stdout}{result.stderr}"
