"""Native file dialogs, run in the server process.

A browser will not tell a page where a file came from and will not let it write
back there: `dcc.Upload` hands over the bytes and a bare filename, and a download
lands wherever the browser has been told to put downloads. That is the right
sandbox for a web app and the wrong one for a local editor, where "save the file
I opened" is the ordinary thing to want.

When the server *is* the machine in front of the user - which is what
`python app.py` means - a real file dialog can be opened server-side, and the
app then knows a genuine path. That is all this module does.

Tk runs in a **subprocess**: on macOS a GUI toolkit must own the main thread of
its process, and a Dash callback never does. The subprocess also contains the
damage - a toolkit that fails to start takes itself down, not the editor.

Every entry point returns None instead of raising when there is no usable GUI,
when the toolkit is missing, or when the user presses Cancel, so callers can fall
back to a browser download. Nothing here is safe to enable on a shared
deployment: the dialog would open on the *server's* desktop, so `app.py` only
turns it on for a local launch.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Optional

# Runs in a child process. argv: kind, title, initial_dir, initial_file.
_SCRIPT = r"""
import sys

try:
    import tkinter as tk
    from tkinter import filedialog
except Exception:
    sys.exit(2)                       # no toolkit: the caller falls back

kind, title, initial_dir, initial_file = sys.argv[1:5]
try:
    root = tk.Tk()
except Exception:
    sys.exit(3)                       # no display
root.withdraw()
# without this the dialog can open behind the browser window
root.attributes("-topmost", True)
root.update()

options = {
    "title": title,
    "defaultextension": ".xlsx",
    "filetypes": [("Excel workbook", "*.xlsx"), ("All files", "*.*")],
}
if initial_dir:
    options["initialdir"] = initial_dir

if kind == "save":
    if initial_file:
        options["initialfile"] = initial_file
    chosen = filedialog.asksaveasfilename(**options)
else:
    chosen = filedialog.askopenfilename(**options)

root.destroy()
sys.stdout.write(chosen or "")
"""

DEFAULT_TIMEOUT = 600.0               # a dialog left open should not wedge a callback


def available() -> bool:
    """Is a file dialog worth attempting in this process?

    Only answers the cheap question - whether Tk imports here. Whether a display
    exists is settled by actually trying, because the answer differs between
    macOS, X11 and a headless server in ways that are not worth predicting.
    """
    try:
        import tkinter  # noqa: F401
    except Exception:
        return False
    return True


def _ask(kind: str, title: str, initial_dir: Optional[str],
         initial_file: str, timeout: float) -> Optional[Path]:
    try:
        finished = subprocess.run(
            [sys.executable, "-c", _SCRIPT, kind, title,
             str(initial_dir or ""), initial_file],
            capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if finished.returncode != 0:
        return None
    chosen = finished.stdout.strip()
    return Path(chosen) if chosen else None       # empty output means Cancel


def ask_save_path(default_name: str, *, initial_dir=None,
                  timeout: float = DEFAULT_TIMEOUT) -> Optional[Path]:
    """Where to write a workbook, or None if the user cancelled.

    The returned path always ends in `.xlsx`: the dialog's own default extension
    only applies on some platforms, so it is enforced here too.
    """
    chosen = _ask("save", "Save plate map as", initial_dir, default_name, timeout)
    if chosen is None:
        return None
    return chosen if chosen.suffix.lower() == ".xlsx" else chosen.with_suffix(".xlsx")


def ask_open_path(*, initial_dir=None,
                  timeout: float = DEFAULT_TIMEOUT) -> Optional[Path]:
    """Which workbook to open, or None if the user cancelled."""
    return _ask("open", "Open plate map", initial_dir, "", timeout)
