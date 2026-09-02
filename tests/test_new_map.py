"""The New button: an empty plate, and no file behind it."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("dash")

REPO = Path(__file__).resolve().parent.parent


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def editor():
    """The real app, driven through the callback endpoint it serves the browser."""
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, str(REPO / "app.py"), "--port", str(port),
         "--no-native-dialogs"],
        cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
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
        process.kill()
        pytest.fail("server never came up")

    from dash import _callback
    import plate_map_editor.app  # noqa: F401 - registers the callbacks

    def click(trigger, values, *, wants):
        """Fire the callback that owns `wants` and is triggered by `trigger`."""
        for key, spec in _callback.GLOBAL_CALLBACK_MAP.items():
            if not any(i["id"] == trigger for i in spec["inputs"]):
                continue
            multi = isinstance(spec["output"], list)
            outs = spec["output"] if multi else [spec["output"]]
            if wants not in [o.component_id for o in outs]:
                continue

            def slot(item):
                value = values.get((item["id"], item["property"])) \
                    if isinstance(item["id"], str) else []
                return {"id": item["id"], "property": item["property"], "value": value}

            shaped = [{"id": o.component_id, "property": o.component_property}
                      for o in outs]
            body = {"output": key,
                    "outputs": shaped if multi else shaped[0],
                    "inputs": [slot(i) for i in spec["inputs"]],
                    "changedPropIds": [f"{trigger}.n_clicks"],
                    "state": [slot(s) for s in spec["state"]]}
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/_dash-update-component",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read())["response"]
        pytest.fail(f"no callback takes {trigger} and writes {wants}")

    yield click
    process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()


@pytest.mark.slow
def test_new_empties_the_map(editor):
    from plate_map_editor import example_state

    loaded = example_state()
    assert loaded["components"] and any(t for row in loaded["treatment"] for t in row)

    result = editor("new-btn", {("new-btn", "n_clicks"): 1,
                                ("store-plate", "data"): loaded,
                                ("view", "value"): "conc"},
                    wants="store-plate")
    state = result["store-plate"]["data"]

    assert state["components"] == []
    assert state["layers"] == {}
    assert not any(t for row in state["treatment"] for t in row)
    assert result["store-active"]["data"] is None
    assert "New empty" in result["msg"]["children"]


@pytest.mark.slow
def test_new_keeps_the_plate_geometry(editor):
    """Someone working in 96-well plates wants another 96-well plate."""
    from plate_map_editor import new_state

    for n_wells in (96, 384, 24):
        result = editor("new-btn", {("new-btn", "n_clicks"): 1,
                                    ("store-plate", "data"): new_state(n_wells),
                                    ("view", "value"): "conc"},
                        wants="store-plate")
        state = result["store-plate"]["data"]
        assert state["rows"] * state["cols"] == n_wells
        # the size dropdown is told, so it cannot drift out of step with the plate
        assert result["plate-size"]["value"] == n_wells


@pytest.mark.slow
@pytest.mark.parametrize("trigger", ["new-btn", "example-btn"])
def test_replacing_the_map_forgets_the_file(editor, trigger):
    """Otherwise Save would silently overwrite whatever was open before."""
    result = editor(trigger, {(trigger, "n_clicks"): 1}, wants="store-path")
    assert result["store-path"]["data"] is None


def test_new_button_sits_below_load_example():
    from plate_map_editor import create_app

    def buttons(node, found=None):
        found = found if found is not None else []
        if getattr(node, "id", None) in ("example-btn", "new-btn"):
            found.append(node.id)
        kids = getattr(node, "children", None)
        if kids is not None:
            for kid in (kids if isinstance(kids, (list, tuple)) else [kids]):
                buttons(kid, found)
        return found

    assert buttons(create_app().layout()) == ["example-btn", "new-btn"]
