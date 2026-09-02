"""The editor builds, serves, and answers a real HTTP request."""

from __future__ import annotations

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
LAUNCHER = REPO / "app.py"
BOOT_TIMEOUT = 90          # a cold Dash import on a CI runner is not fast


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_create_app_builds_a_layout():
    from plate_map_editor import create_app

    app = create_app()
    layout = app.layout() if callable(app.layout) else app.layout
    assert layout is not None
    # the generated per-(hue, tint) classes have to reach the page, or every
    # cell renders unstyled
    assert ".pm-h0-t10" in app.index_string
    assert app.server is not None          # `gunicorn app:server` needs this


def test_create_app_without_a_formula_engine():
    """The editor is expected to work offline, minus formulas."""
    from plate_map_editor import create_app

    app = create_app(hyperformula_url=None)
    assert app.server is not None


@pytest.mark.slow
def test_the_app_serves_its_page():
    """Start it the way a person does and ask it for the page."""
    port = _free_port()
    process = subprocess.Popen(
        [sys.executable, str(LAUNCHER), "--port", str(port)],
        cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    url = f"http://127.0.0.1:{port}/"
    try:
        body = None
        deadline = time.time() + BOOT_TIMEOUT
        while time.time() < deadline:
            if process.poll() is not None:
                pytest.fail(f"app exited early ({process.returncode}):\n"
                            f"{process.stdout.read()}")
            try:
                with urllib.request.urlopen(url, timeout=5) as response:
                    assert response.status == 200
                    body = response.read().decode("utf-8", "replace")
                break
            except (urllib.error.URLError, ConnectionError, socket.timeout):
                time.sleep(0.5)
        assert body is not None, f"no response within {BOOT_TIMEOUT}s"
        assert "Plate map editor" in body
        assert ".pm-h0-t10" in body                     # the palette CSS shipped
        # Dash's own entry point is present, so this is the app and not an error page
        assert "_dash-renderer" in body or "dash_renderer" in body

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/_dash-layout",
                                    timeout=10) as response:
            assert response.status == 200
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()


def test_the_launcher_has_a_help():
    out = subprocess.run([sys.executable, str(LAUNCHER), "--help"],
                         cwd=REPO, capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr
    for flag in ("--host", "--port", "--debug"):
        assert flag in out.stdout
