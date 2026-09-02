"""Fixtures that build their own data.

`data/` is gitignored, so nothing here may depend on it: CI checks out a tree
with no Spark exports and no plate maps in it. Everything these tests read is
written by these fixtures, which has the side benefit of pinning the *format*
rather than one lab's files — including the three things real exports do that
the reader has to survive.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from openpyxl import Workbook

ROWS, COLS = 8, 12                 # a 96-well plate
AREA = "A1-D4"                     # ... of which only this corner was measured
INDUCTION = 10                     # how much brighter a drug well is than its control


def well_value(row: int, col: int, factor: int = 1) -> int:
    """A well's counts: a row-dependent level, times induction in the drug columns.

    Row-to-row variation is deliberate — it is what makes a *matched* control
    worth having, and a test that lacks it cannot tell correct pairing from
    dividing by the plate mean.
    """
    level = 100 * (row + 1) + col
    return level * (INDUCTION if col % 2 == 0 else 1) * factor


def _write_result_sheet(ws, *, start: str, area: str = AREA, integration: int = 200,
                        values=None, junk_column: int | None = None,
                        overflow_well: tuple[int, int] | None = None):
    """One Spark 'Result sheet': metadata rows, then a '<>' grid, then End Time."""
    meta = [
        ("Method name: luminescence (Modified)", None),
        ("Application: SparkControl", "V3.1"),
        ("Date:", "2026-08-31"),
        ("Plate", "[GRE384sw] - Greiner 384 Flat White"),
        ("Name", "GRE384sw"),
        ("Plate area", area),
        ("Mode", "Luminescence"),
        ("Name", "Label 1"),
        ("Integration time [ms]", integration),
        ("Output", "Counts / s"),
        ("Part of Plate", area),
        ("Start Time", start),
        ("Temperature [°C]", 23.3),
    ]
    row = 1
    for key, value in meta:
        ws.cell(row, 1, key)
        if value is not None:
            ws.cell(row, 5, value)          # Spark pads the value out to column E
        row += 1

    row += 1
    ws.cell(row, 1, "<>")
    for c in range(1, COLS + 1):
        ws.cell(row, c + 1, c)
    header = row
    for r in range(ROWS):
        ws.cell(header + 1 + r, 1, "ABCDEFGH"[r])
        for c in range(1, 5):               # only the measured corner gets values
            value = values[r][c - 1] if values else well_value(r, c)
            if overflow_well == (r, c):
                ws.cell(header + 1 + r, c + 1, "OVER")
            else:
                ws.cell(header + 1 + r, c + 1, value)
        if junk_column is not None:
            # what a hand-pasted ratio column looks like: inside the grid, but
            # outside Part of Plate, in a column that was never measured
            ws.cell(header + 1 + r, junk_column + 1, 1.5)
    ws.cell(header + ROWS + 2, 1, "End Time")
    ws.cell(header + ROWS + 2, 5, start)


@pytest.fixture
def spark_export(tmp_path) -> Path:
    """A workbook with two reads, a pasted ratio column, and a hand-made sheet."""
    wb = Workbook()
    first = wb.active
    first.title = "Result sheet (1)"
    _write_result_sheet(first, start="2026-08-31 13:23:51", junk_column=6)
    _write_result_sheet(wb.create_sheet("Result sheet (2)"),
                        start="2026-08-31 13:34:51", integration=400,
                        values=[[well_value(r, c, factor=2) for c in range(1, 5)]
                                for r in range(ROWS)])
    # somebody's own copy of the numbers: a '<>' grid with no Spark metadata
    hand = wb.create_sheet("Sheet1")
    hand.cell(1, 1, "<>")
    for c in range(1, 5):
        hand.cell(1, c + 1, c)
    for r in range(ROWS):
        hand.cell(2 + r, 1, "ABCDEFGH"[r])
        for c in range(1, 5):
            hand.cell(2 + r, c + 1, 999)
    path = tmp_path / "Luciferase_read1.xlsx"
    wb.save(path)
    return path


@pytest.fixture
def spark_reexport(tmp_path, spark_export) -> Path:
    """A later export that re-includes the first read - same start time and area."""
    wb = Workbook()
    _write_result_sheet(wb.active, start="2026-08-31 13:23:51")   # the duplicate
    wb.active.title = "Result sheet (1)"
    _write_result_sheet(wb.create_sheet("Result sheet (2)"), start="2026-08-31 14:11:40")
    path = tmp_path / "Luciferase_read2.xlsx"
    wb.save(path)
    return path


@pytest.fixture
def plate_map(tmp_path) -> Path:
    """A map for the measured corner: two lysates, drug in columns 2 and 4."""
    from plate_map_editor import new_state, write_xlsx
    from plate_map_editor.model import sync_layers

    state = new_state(96)
    state["components"] = [
        {"group": "Bait", "name": "VHL", "unit": "uM",
         "stock": 10.0, "stock_unit": "uM", "hue": 0},
        {"group": "Lysate", "name": "N-Nluc-CDO1", "unit": "%",
         "stock": 100.0, "stock_unit": "%", "hue": 1},
        {"group": "Lysate", "name": "C-Nluc-CDO1", "unit": "%",
         "stock": 100.0, "stock_unit": "%", "hue": 2},
        {"group": "Drug", "name": "Cpd8", "unit": "uM",
         "stock": 1000.0, "stock_unit": "uM", "hue": 3},
    ]
    sync_layers(state)
    for r in range(ROWS):
        for c in range(4):
            state["treatment"][r][c] = "lysate titration"
            state["layers"]["Bait"]["comp"][r][c] = "VHL"
            state["layers"]["Bait"]["conc"][r][c] = 0.5
            state["layers"]["Lysate"]["comp"][r][c] = (
                "N-Nluc-CDO1" if c < 2 else "C-Nluc-CDO1")
            state["layers"]["Lysate"]["conc"][r][c] = 100.0 / 2 ** (r // 2)
            if c % 2 == 1:                       # columns 2 and 4 carry the drug
                state["layers"]["Drug"]["comp"][r][c] = "Cpd8"
                state["layers"]["Drug"]["conc"][r][c] = 10.0
    sync_layers(state)
    path = tmp_path / "plate_map.xlsx"
    write_xlsx(state, path)
    return path
