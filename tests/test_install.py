"""The package installs and imports the way the docs say it does."""

import importlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def _child_env():
    """Give a subprocess the same packages this process can import.

    Locates them rather than assuming an install, so these tests mean the same
    thing on a plain checkout (pythonpath=src) and on an installed package,
    which is what CI exercises.
    """
    import plate_map_editor

    env = dict(os.environ)
    root = str(Path(plate_map_editor.__file__).resolve().parent.parent)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [root, env.get("PYTHONPATH")]))
    return env


def test_plate_map_editor_imports_without_dash():
    """model/xlsx must stay Dash-free: analysis code depends on it."""
    out = subprocess.run(
        [sys.executable, "-c",
         "import sys; import plate_map_editor;"
         " assert 'dash' not in sys.modules, sorted(m for m in sys.modules if 'dash' in m);"
         " print(plate_map_editor.__version__)"],
        capture_output=True, text=True, env=_child_env())
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip()


def test_tecan_spark_imports_without_matplotlib():
    """plots is served lazily, so a headless script never pays for matplotlib."""
    out = subprocess.run(
        [sys.executable, "-c",
         "import sys; import tecan_spark;"
         " assert 'matplotlib' not in sys.modules;"
         " print(tecan_spark.__version__)"],
        capture_output=True, text=True, env=_child_env())
    assert out.returncode == 0, out.stderr


def test_plots_submodule_is_reachable_both_ways():
    """`from tecan_spark import plots` used to recurse until the stack blew."""
    pytest.importorskip("matplotlib")
    from tecan_spark import plots as via_from
    import tecan_spark
    assert via_from is tecan_spark.plots
    assert importlib.import_module("tecan_spark.plots") is via_from


@pytest.mark.parametrize("name", ["plate_map_editor", "tecan_spark"])
def test_public_api_is_importable(name):
    module = importlib.import_module(name)
    for symbol in module.__all__:
        if symbol in ("create_app", "main") and importlib.util.find_spec("dash") is None:
            continue
        assert getattr(module, symbol) is not None, f"{name}.{symbol}"


def test_console_script_is_installed():
    script = shutil.which("plate-map-editor")
    if script is None:
        pytest.skip("console script only exists after a non-editable-aware install")
    out = subprocess.run([script, "--help"], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert "--port" in out.stdout
