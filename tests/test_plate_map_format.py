"""The .xlsx survives a round trip, and the hand-editing tolerances hold."""

import pytest
from openpyxl import load_workbook

from plate_map_editor import groups, new_state, read_xlsx, to_long, write_xlsx


def test_round_trip_preserves_every_well(plate_map):
    original = read_xlsx(plate_map)
    write_xlsx(original, plate_map.parent / "again.xlsx")
    again = read_xlsx(plate_map.parent / "again.xlsx")
    assert to_long(again) == to_long(original)
    assert groups(again) == groups(original)


def test_formulas_survive_and_stay_in_plate_wells(tmp_path):
    state = new_state(96)
    state["components"] = [{"group": "Drug", "name": "Kan", "unit": "ug/mL",
                            "stock": 50.0, "stock_unit": "mg/mL", "hue": 0}]
    from plate_map_editor.model import sync_layers
    sync_layers(state)
    layer = state["layers"]["Drug"]
    layer["comp"][0][0] = layer["comp"][0][1] = "Kan"
    layer["conc"][0][0], layer["conc"][0][1] = 100.0, 50.0
    layer["formula"][0][1] = "=A1/2"            # plate well A1, not spreadsheet A1
    write_xlsx(state, tmp_path / "f.xlsx")
    back = read_xlsx(tmp_path / "f.xlsx")
    assert back["layers"]["Drug"]["formula"][0][1] == "=A1/2"
    assert back["layers"]["Drug"]["conc"][0][1] == 50.0


def test_components_sheet_is_read_by_header_name(plate_map, tmp_path):
    """Columns may be reordered by hand; the reader must not care."""
    wb = load_workbook(plate_map)
    ws = wb["components"]
    rows = [[c.value for c in row] for row in ws.iter_rows()]
    order = [rows[0].index(h) for h in ("component", "group", "unit")]
    order += [i for i in range(len(rows[0])) if i not in order]
    for r, row in enumerate(rows, start=1):
        for c, i in enumerate(order, start=1):
            ws.cell(r, c, row[i])
    shuffled = tmp_path / "shuffled.xlsx"
    wb.save(shuffled)
    assert to_long(read_xlsx(shuffled)) == to_long(read_xlsx(plate_map))


def test_notes_above_a_block_do_not_shift_it(plate_map, tmp_path):
    """Blocks are found by scanning column A for 'block', not by row number."""
    wb = load_workbook(plate_map)
    ws = wb[[s for s in wb.sheetnames if s not in
             ("meta", "components", "groups", "treatment", "wells_long")][0]]
    ws.insert_rows(3, amount=2)
    ws.cell(3, 1, "a note somebody added")
    annotated = tmp_path / "annotated.xlsx"
    wb.save(annotated)
    assert to_long(read_xlsx(annotated)) == to_long(read_xlsx(plate_map))


def test_a_bad_row_label_raises_rather_than_shifting(plate_map, tmp_path):
    wb = load_workbook(plate_map)
    ws = wb[[s for s in wb.sheetnames if s not in
             ("meta", "components", "groups", "treatment", "wells_long")][0]]
    for row in ws.iter_rows(min_col=1, max_col=1):
        if row[0].value == "C":
            row[0].value = "Z"
            break
    broken = tmp_path / "broken.xlsx"
    wb.save(broken)
    with pytest.raises(ValueError, match="expected row label"):
        read_xlsx(broken)
