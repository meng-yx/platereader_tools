"""Saving: in place when we know where, by dialog or download when we do not."""

from __future__ import annotations

import datetime as dt
import json
import socket
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("dash")

from plate_map_editor import app as app_module
from plate_map_editor import dialogs

REPO = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- #
# the pieces
# --------------------------------------------------------------------------- #
def test_default_filename_is_dated():
    assert app_module.default_filename(dt.date(2026, 9, 2)) == "platemap_260902.xlsx"
    assert app_module.default_filename(dt.date(2027, 12, 31)) == "platemap_271231.xlsx"


def test_default_filename_uses_today_by_default():
    assert app_module.default_filename() == \
        f"platemap_{dt.date.today():%y%m%d}.xlsx"


def test_folder_of():
    assert app_module._folder_of(None) is None
    assert app_module._folder_of("") is None
    assert app_module._folder_of(str(REPO / "examples" / "x.xlsx")) == str(REPO / "examples")
    # a path whose folder is gone should not send a dialog somewhere that is not there
    assert app_module._folder_of("/no/such/folder/x.xlsx") is None


def test_the_filename_box_is_gone():
    """It was made redundant by the dialog; its callback state went with it."""
    from dash import _callback

    for cb in _callback.GLOBAL_CALLBACK_MAP.values():
        for item in cb["inputs"] + cb["state"]:
            assert item["id"] != "filename"


# --------------------------------------------------------------------------- #
# the dialog wrapper, without ever opening a window
# --------------------------------------------------------------------------- #
class _Finished:
    def __init__(self, stdout="", returncode=0):
        self.stdout, self.returncode = stdout, returncode


def test_ask_save_path_forces_an_xlsx_suffix(monkeypatch):
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: _Finished("/tmp/map"))
    assert dialogs.ask_save_path("x.xlsx") == Path("/tmp/map.xlsx")


def test_ask_save_path_keeps_an_xlsx_suffix(monkeypatch):
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: _Finished("/tmp/map.xlsx\n"))
    assert dialogs.ask_save_path("x.xlsx") == Path("/tmp/map.xlsx")


@pytest.mark.parametrize("outcome", [
    _Finished(""),                                    # Cancel: empty output
    _Finished("/tmp/x.xlsx", returncode=2),           # no toolkit
    _Finished("/tmp/x.xlsx", returncode=3),           # no display
])
def test_a_dialog_that_cannot_answer_returns_none(monkeypatch, outcome):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: outcome)
    assert dialogs.ask_save_path("x.xlsx") is None
    assert dialogs.ask_open_path() is None


@pytest.mark.parametrize("boom", [
    subprocess.TimeoutExpired(cmd="tk", timeout=1),
    OSError("no such executable"),
])
def test_a_dialog_that_hangs_or_fails_returns_none(monkeypatch, boom):
    def explode(*a, **k):
        raise boom
    monkeypatch.setattr(subprocess, "run", explode)
    assert dialogs.ask_save_path("x.xlsx") is None


def test_the_child_script_is_valid_python():
    import ast

    ast.parse(dialogs._SCRIPT)


# --------------------------------------------------------------------------- #
# the whole route, through a running server
# --------------------------------------------------------------------------- #
LAUNCHER = textwrap.dedent('''
    import os, sys
    from pathlib import Path
    sys.path.insert(0, {src!r})
    import plate_map_editor.app as A

    A.NATIVE_DIALOGS = os.environ["NATIVE"] == "1"
    stub = os.environ.get("STUB")
    A.dialogs.ask_save_path = lambda default_name, **kw: Path(stub) if stub else None
    A.create_app().run(host="127.0.0.1", port=int(sys.argv[1]), debug=False)
''')


def _download(result):
    """What the browser was handed, if anything.

    A `no_update` output is left out of the response altogether rather than sent
    as null, so "no download" and "a download" differ by the key existing.
    """
    return result.get("download", {}).get("data")


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def editor(tmp_path):
    """A running editor whose save dialog is stubbed, and a way to click Save."""
    from dash import _callback
    import plate_map_editor.app  # noqa: F401 - registers the callbacks

    key = next(k for k in _callback.GLOBAL_CALLBACK_MAP if k.startswith("..download.data"))
    script = tmp_path / "serve.py"
    script.write_text(LAUNCHER.format(src=str(REPO / "src")))

    def start(*, native: bool, stub: Path | None = None):
        port = _free_port()
        env = {**__import__("os").environ,
               "NATIVE": "1" if native else "0",
               "PYTHONPATH": str(REPO / "src")}
        if stub is not None:
            env["STUB"] = str(stub)
        process = subprocess.Popen([sys.executable, str(script), str(port)],
                                   env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)
        started.append(process)
        deadline = time.time() + 90
        while time.time() < deadline:
            if process.poll() is not None:
                pytest.fail(f"server exited:\n{process.stdout.read()}")
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).close()
                break
            except (urllib.error.URLError, ConnectionError, socket.timeout):
                time.sleep(0.4)
        else:
            pytest.fail("server never came up")

        def click(button, path):
            from plate_map_editor import new_state
            body = {
                "output": key,
                "outputs": [{"id": "download", "property": "data"},
                            {"id": "msg", "property": "children"},
                            {"id": "store-path", "property": "data"}],
                "inputs": [{"id": "save-btn", "property": "n_clicks",
                            "value": 1 if button == "save" else 0},
                           {"id": "save-as-btn", "property": "n_clicks",
                            "value": 1 if button == "save as" else 0}],
                "changedPropIds": [
                    f"{'save-btn' if button == 'save' else 'save-as-btn'}.n_clicks"],
                "state": [{"id": "store-plate", "property": "data", "value": new_state(96)},
                          {"id": "store-path", "property": "data",
                           "value": None if path is None else str(path)}],
            }
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/_dash-update-component",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read())["response"]

        return click

    started: list = []
    yield start
    for process in started:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.mark.slow
def test_save_writes_in_place_without_asking(editor, tmp_path):
    target = tmp_path / "opened.xlsx"
    click = editor(native=True, stub=tmp_path / "should_not_be_used.xlsx")
    result = click("save", target)

    assert target.exists(), "Save did not write the file it was given"
    assert _download(result) is None
    assert str(target) in result["msg"]["children"]
    assert result["store-path"]["data"] == str(target)
    assert not (tmp_path / "should_not_be_used.xlsx").exists(), \
        "Save opened a dialog even though it knew the path"

    from plate_map_editor import read_xlsx
    assert read_xlsx(target)["rows"] == 8          # a real workbook, not a stub


@pytest.mark.slow
def test_save_on_a_new_map_asks(editor, tmp_path):
    chosen = tmp_path / "chosen.xlsx"
    click = editor(native=True, stub=chosen)
    result = click("save", None)

    assert chosen.exists()
    assert result["store-path"]["data"] == str(chosen)   # and is remembered


@pytest.mark.slow
def test_save_as_asks_even_when_the_path_is_known(editor, tmp_path):
    opened, chosen = tmp_path / "opened.xlsx", tmp_path / "chosen.xlsx"
    click = editor(native=True, stub=chosen)
    result = click("save as", opened)

    assert chosen.exists()
    assert not opened.exists(), "Save as overwrote the original instead of asking"
    assert result["store-path"]["data"] == str(chosen)


@pytest.mark.slow
def test_a_cancelled_dialog_changes_nothing(editor, tmp_path):
    click = editor(native=True, stub=None)             # the stub returns None
    result = click("save as", None)

    assert "cancel" in result["msg"]["children"].lower()
    assert _download(result) is None
    assert list(tmp_path.glob("*.xlsx")) == []


@pytest.mark.slow
def test_without_native_dialogs_the_browser_gets_a_dated_download(editor):
    click = editor(native=False)
    result = click("save", None)

    assert _download(result)["filename"] == app_module.default_filename()


@pytest.mark.slow
def test_even_served_remotely_a_known_path_is_written_in_place(editor, tmp_path):
    """The path can only have come from a native open, so honour it."""
    target = tmp_path / "opened.xlsx"
    click = editor(native=False)
    click("save", target)
    assert target.exists()
