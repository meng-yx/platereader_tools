#!/usr/bin/env python3
"""Launch the plate map editor:  python app.py [--port 8050] [--debug]

Also the WSGI entry point, so a deployment can use `gunicorn app:server`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))   # no install needed

from plate_map_editor import create_app, main   # noqa: E402

app = create_app()
server = app.server

if __name__ == "__main__":
    main(app=app)
