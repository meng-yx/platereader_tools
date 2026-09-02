"""Plate map editor - an Excel-like 96/384-well plate map editor for Dash.

Two ways in:

    from plate_map_editor import read_xlsx          # analysis scripts
    plate = read_xlsx("my_plate.xlsx")

    from plate_map_editor import create_app         # the editor itself
    create_app().run()
"""

from .model import (
    PALETTE,
    PLATE_SIZES,
    ROW_LABELS,
    components_in,
    edit_component,
    find_component,
    groups,
    max_conc,
    new_state,
    to_long,
    well_id,
)
from .xlsx import read_xlsx, write_xlsx

__all__ = [
    "PALETTE",
    "PLATE_SIZES",
    "ROW_LABELS",
    "components_in",
    "create_app",
    "edit_component",
    "example_state",
    "find_component",
    "groups",
    "main",
    "max_conc",
    "new_state",
    "read_xlsx",
    "to_long",
    "well_id",
    "write_xlsx",
]

__version__ = "0.1.0"


def __getattr__(name):
    # create_app/main pull in Dash; keep `import plate_map_editor` cheap for
    # scripts that only want the file format.
    if name in ("create_app", "main"):
        from . import app as _app

        return getattr(_app, name)
    if name == "example_state":
        from .example import example_state

        return example_state
    raise AttributeError(name)
