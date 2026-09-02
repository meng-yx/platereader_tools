"""Reading and writing the plate-map .xlsx.

The on-disk format is documented in the block comment below and in the README.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, Optional

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .model import (
    FORMAT_NAME,
    as_formula,
    FORMAT_VERSION,
    PALETTE,
    ROW_LABELS,
    TINT_STEPS,
    components_in,
    empty_layer,
    find_component,
    groups,
    ink_for,
    max_conc,
    next_hue,
    swap_refs,
    sync_layers,
    tint_hex,
    treatment_hex,
    tint_step,
    to_long,
    to_number,
    to_text,
)

RESERVED_SHEETS = {"meta", "components", "groups", "treatment", "wells_long"}
BLOCK_CONC = "concentration"
BLOCK_COMP = "component"
BLOCK_FORMULA = "formula"

# --------------------------------------------------------------------------- #
# .xlsx  -  the on-disk format
# --------------------------------------------------------------------------- #
# Workbook layout (v1)
#
#   meta          key/value: format, version, plate size, timestamp
#   components    one row per component: group | component | unit |
#                 stock_concentration | stock_unit | hue | color
#                 (columns are located by header name, not position, so the
#                 sheet survives being reordered or extended by hand)
#   groups        group -> worksheet name (groups may contain characters Excel
#                 forbids in a sheet name, so the mapping is written down)
#   <group>       one sheet per component group, holding two plate-shaped
#                 blocks, each labelled in column A:
#                     block | concentration     8x12 numbers, tinted
#                     block | component         8x12 component names
#                     block | formula           8x12 formula text, written only
#                                               when the layer has any. The
#                                               concentration block always holds
#                                               computed numbers, so a reader
#                                               that ignores this block still
#                                               gets the right values.
#                 Both carry A..H row labels and 1..12 column headers, so the
#                 sheet reads like a plate. The reader locates blocks by
#                 scanning column A for "block", not by fixed row numbers, so
#                 notes can be added above without breaking it.
#   treatment     the plate-wide free-text layer: one "block | treatment" grid,
#                 followed by a small "label | slot | color" table that pins each
#                 label to its colour so a map's colours are stable
#   wells_long    generated tidy view (one row per filled well). Ignored on
#                 read - edit the group and treatment sheets, not this one.

_BOLD = Font(bold=True)
_MUTED = Font(color="808080")
_THIN = Side(style="thin", color="D9D9D9")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_CENTER = Alignment(horizontal="center", vertical="center")


def _sheet_name(group: str, taken: set) -> str:
    clean = re.sub(r"[\[\]\:\*\?\/\\]", "-", group).strip() or "group"
    clean = clean[:31]
    name, i = clean, 2
    while name.lower() in taken or name.lower() in RESERVED_SHEETS:
        suffix = f"_{i}"
        name = clean[: 31 - len(suffix)] + suffix
        i += 1
    taken.add(name.lower())
    return name


def _write_block(ws, top: int, kind: str, state: Dict[str, Any], group: str) -> int:
    """Write one plate-shaped block; returns the first free row after it."""
    rows, cols = state["rows"], state["cols"]
    layer = state["layers"].get(group) or empty_layer(rows, cols)
    hues = {c["name"]: c["hue"] for c in components_in(state, group)}
    maxes = {name: max_conc(state, group, name) for name in hues}

    ws.cell(top, 1, "block").font = _BOLD
    ws.cell(top, 2, kind).font = _BOLD
    if kind == BLOCK_FORMULA:
        ws.cell(top, 3, "as typed in the editor, in plate wells (=A11 is the well "
                        "in row A, column 11); the concentration block above "
                        "holds the computed values").font = _MUTED

    header = top + 1
    for c in range(cols):
        cell = ws.cell(header, c + 2, c + 1)
        cell.font, cell.alignment = _BOLD, _CENTER
    for r in range(rows):
        label = ws.cell(header + 1 + r, 1, ROW_LABELS[r])
        label.font, label.alignment = _BOLD, _CENTER
        for c in range(cols):
            name = layer["comp"][r][c]
            if kind == BLOCK_CONC:
                value = layer["conc"][r][c]
            elif kind == BLOCK_COMP:
                value = name
            else:
                # written with a leading apostrophe-free literal: openpyxl would
                # store "=A1/2" as a live Excel formula, and the block's A1 is
                # not the sheet's A1, so it is kept as text on purpose
                value = layer["formula"][r][c]
            cell = ws.cell(header + 1 + r, c + 2)
            cell.value = value
            if kind == BLOCK_FORMULA and value is not None:
                # openpyxl would otherwise store "=A1/2" as a live Excel
                # formula, and this block's A1 is not the sheet's A1
                cell.data_type = "s"
            cell.alignment, cell.border = _CENTER, _BORDER
            if name in hues:
                step = TINT_STEPS if kind == BLOCK_COMP else tint_step(
                    layer["conc"][r][c], maxes.get(name)
                )
                if step > 0:
                    rgb = tint_hex(hues[name], step).lstrip("#").upper()
                    cell.fill = PatternFill("solid", fgColor=rgb)
                    if ink_for(tint_hex(hues[name], step)) == "#ffffff":
                        cell.font = Font(color="FFFFFF")
    return header + rows + 2


def write_xlsx(state: Dict[str, Any], target) -> None:
    """Write the workbook to a path or a file-like object."""
    state = sync_layers(state)
    rows, cols = state["rows"], state["cols"]
    wb = Workbook()

    meta = wb.active
    meta.title = "meta"
    meta_rows = [
        ("key", "value"),
        ("format", FORMAT_NAME),
        ("version", FORMAT_VERSION),
        ("plate_rows", rows),
        ("plate_cols", cols),
        ("n_wells", rows * cols),
        ("created_utc", dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")),
        ("generator", "plate_map_editor"),
        ("note", "Edit the group sheets (blocks labelled 'concentration' and "
                 "'component'). 'wells_long' is generated on export and ignored "
                 "on import."),
    ]
    for i, (k, v) in enumerate(meta_rows, start=1):
        meta.cell(i, 1, k).font = _BOLD
        meta.cell(i, 2, v)
    meta.column_dimensions["A"].width = 14
    meta.column_dimensions["B"].width = 70

    comp_ws = wb.create_sheet("components")
    comp_ws.append(["group", "component", "unit", "stock_concentration", "stock_unit",
                    "hue", "color"])
    for cell in comp_ws[1]:
        cell.font = _BOLD
    for comp in state["components"]:
        comp_ws.append(
            [comp["group"], comp["name"], comp.get("unit"), comp.get("stock"),
             comp.get("stock_unit") or comp.get("unit"),
             comp["hue"], PALETTE[comp["hue"] % len(PALETTE)]]
        )
        swatch = comp_ws.cell(comp_ws.max_row, 7)
        swatch.fill = PatternFill(
            "solid", fgColor=PALETTE[comp["hue"] % len(PALETTE)].lstrip("#").upper()
        )
        swatch.font = Font(color="FFFFFF")
    for col, width in zip("ABCDEFG", (22, 22, 10, 20, 12, 6, 10)):
        comp_ws.column_dimensions[col].width = width
    comp_ws.freeze_panes = "A2"

    groups_ws = wb.create_sheet("groups")
    groups_ws.append(["group", "sheet", "n_components", "wells_used"])
    for cell in groups_ws[1]:
        cell.font = _BOLD
    groups_ws.column_dimensions["A"].width = 24
    groups_ws.column_dimensions["B"].width = 24
    groups_ws.column_dimensions["C"].width = 14
    groups_ws.column_dimensions["D"].width = 12

    taken: set = set()
    for group in groups(state):
        name = _sheet_name(group, taken)
        ws = wb.create_sheet(name)
        layer = state["layers"].get(group) or empty_layer(rows, cols)
        used = sum(1 for r in range(rows) for c in range(cols) if layer["comp"][r][c])
        groups_ws.append([group, name, len(components_in(state, group)), used])

        ws.cell(1, 1, "group").font = _BOLD
        ws.cell(1, 2, group)
        units = ", ".join(
            f"{c['name']}: {c.get('unit') or '-'}" for c in components_in(state, group)
        )
        ws.cell(2, 1, "units").font = _BOLD
        ws.cell(2, 2, units).font = _MUTED
        nxt = _write_block(ws, 4, BLOCK_CONC, state, group)
        nxt = _write_block(ws, nxt, BLOCK_COMP, state, group)
        if any(cell for row in layer["formula"] for cell in row):
            _write_block(ws, nxt, BLOCK_FORMULA, state, group)
        ws.column_dimensions["A"].width = 6
        for c in range(cols):
            ws.column_dimensions[get_column_letter(c + 2)].width = 11

    if any(cell for row in state["treatment"] for cell in row):
        tr_ws = wb.create_sheet("treatment")
        tr_ws.cell(1, 1, "layer").font = _BOLD
        tr_ws.cell(1, 2, "treatment")
        tr_ws.cell(2, 2, "free text, one label per well; not tied to a component "
                         "group").font = _MUTED
        slots = {t["label"]: t["slot"] for t in state["treatments"]}
        tr_ws.cell(4, 1, "block").font = _BOLD
        tr_ws.cell(4, 2, "treatment").font = _BOLD
        for c in range(cols):
            head = tr_ws.cell(5, c + 2, c + 1)
            head.font, head.alignment = _BOLD, _CENTER
        for r in range(rows):
            label_cell = tr_ws.cell(6 + r, 1, ROW_LABELS[r])
            label_cell.font, label_cell.alignment = _BOLD, _CENTER
            for c in range(cols):
                label = state["treatment"][r][c]
                cell = tr_ws.cell(6 + r, c + 2, label)
                cell.alignment, cell.border = _CENTER, _BORDER
                if label in slots:
                    cell.fill = PatternFill(
                        "solid",
                        fgColor=treatment_hex(slots[label]).lstrip("#").upper(),
                    )
        table_top = 6 + rows + 1
        for i, header in enumerate(("label", "slot", "color")):
            tr_ws.cell(table_top, i + 1, header).font = _BOLD
        for i, entry in enumerate(state["treatments"], start=1):
            tr_ws.cell(table_top + i, 1, entry["label"])
            tr_ws.cell(table_top + i, 2, entry["slot"])
            swatch = tr_ws.cell(table_top + i, 3, treatment_hex(entry["slot"]))
            swatch.fill = PatternFill(
                "solid", fgColor=treatment_hex(entry["slot"]).lstrip("#").upper()
            )
        tr_ws.column_dimensions["A"].width = 18
        for c in range(cols):
            tr_ws.column_dimensions[get_column_letter(c + 2)].width = 13

    long_ws = wb.create_sheet("wells_long")
    headers = ["well", "row", "col", "group", "treatment", "component",
               "concentration", "unit",
               "stock_concentration", "stock_unit", "formula"]
    long_ws.append(headers)
    for cell in long_ws[1]:
        cell.font = _BOLD
    for row in to_long(state):
        long_ws.append([row[h] for h in headers])
    for col, width in zip("ABCDEFGHIJK", (8, 6, 6, 22, 20, 22, 16, 10, 20, 12, 16)):
        long_ws.column_dimensions[col].width = width
    long_ws.freeze_panes = "A2"

    wb.save(target)


def read_xlsx(source) -> Dict[str, Any]:
    """Read a workbook written by write_xlsx (or hand-edited to match it)."""
    wb = load_workbook(source, data_only=True)

    meta: Dict[str, Any] = {}
    if "meta" in wb.sheetnames:
        for row in wb["meta"].iter_rows(values_only=True):
            if row and row[0]:
                meta[str(row[0]).strip()] = row[1] if len(row) > 1 else None
    file_version = int(to_number(meta.get("version")) or 1)
    rows = int(to_number(meta.get("plate_rows")) or 8)
    cols = int(to_number(meta.get("plate_cols")) or 12)

    state = {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "rows": rows,
        "cols": cols,
        "components": [],
        "layers": {},
    }

    if "components" not in wb.sheetnames:
        raise ValueError("not a plate-map workbook: no 'components' sheet")
    comp_ws = wb["components"]
    header = [
        (to_text(v) or "").lower()
        for v in next(comp_ws.iter_rows(min_row=1, max_row=1, values_only=True))
    ]

    def col_of(*names):
        for n in names:
            if n in header:
                return header.index(n)
        return None

    idx = {
        "group": col_of("group"),
        "name": col_of("component", "name"),
        "unit": col_of("unit"),
        "stock": col_of("stock_concentration", "stock", "default_concentration"),
        "stock_unit": col_of("stock_unit"),
        "hue": col_of("hue"),
        "color": col_of("color", "colour"),
    }
    if idx["group"] is None or idx["name"] is None:
        raise ValueError("'components' sheet needs 'group' and 'component' columns")

    def field(row, key):
        i = idx[key]
        return row[i] if i is not None and i < len(row) else None

    for row in comp_ws.iter_rows(min_row=2, values_only=True):
        row = list(row)
        group, name = to_text(field(row, "group")), to_text(field(row, "name"))
        if not group or not name:
            continue
        hue = to_number(field(row, "hue"))
        if hue is None:
            color = (to_text(field(row, "color")) or "").lower()
            hue = PALETTE.index(color) if color in PALETTE else next_hue(state)
        state["components"].append(
            {
                "group": group,
                "name": name,
                "unit": to_text(field(row, "unit")) or "",
                "stock": to_number(field(row, "stock")),
                "stock_unit": to_text(field(row, "stock_unit")) or "",
                "hue": int(hue) % len(PALETTE),
            }
        )
    sync_layers(state)

    sheet_of: Dict[str, str] = {}
    if "groups" in wb.sheetnames:
        for row in wb["groups"].iter_rows(min_row=2, values_only=True):
            if row and to_text(row[0]) and len(row) > 1 and to_text(row[1]):
                sheet_of[to_text(row[0])] = to_text(row[1])
    for group in groups(state):
        if group not in sheet_of:                      # fall back to name match
            for sheet in wb.sheetnames:
                if sheet.lower() not in RESERVED_SHEETS and sheet == group[:31]:
                    sheet_of[group] = sheet

    for group in groups(state):
        sheet = sheet_of.get(group)
        if not sheet or sheet not in wb.sheetnames:
            continue
        ws = wb[sheet]
        layer = state["layers"][group]
        for row_idx in range(1, ws.max_row + 1):
            if to_text(ws.cell(row_idx, 1).value) != "block":
                continue
            kind = (to_text(ws.cell(row_idx, 2).value) or "").lower()
            if kind not in (BLOCK_CONC, BLOCK_COMP, BLOCK_FORMULA):
                continue
            first = row_idx + 2                        # skip the 1..N header row
            for r in range(rows):
                label = to_text(ws.cell(first + r, 1).value)
                if label and label.upper() != ROW_LABELS[r]:
                    raise ValueError(
                        f"sheet '{sheet}': expected row label {ROW_LABELS[r]} at "
                        f"row {first + r}, found {label!r}"
                    )
                for c in range(cols):
                    value = ws.cell(first + r, c + 2).value
                    if kind == BLOCK_CONC:
                        layer["conc"][r][c] = to_number(value)
                    elif kind == BLOCK_COMP:
                        layer["comp"][r][c] = to_text(value)
                    else:
                        text = to_text(value)
                        layer["formula"][r][c] = text if as_formula(text) else None

    if "treatment" in wb.sheetnames:
        tr_ws = wb["treatment"]
        known: Dict[str, int] = {}
        for row_idx in range(1, tr_ws.max_row + 1):
            head = (to_text(tr_ws.cell(row_idx, 1).value) or "").lower()
            if head == "block" and (to_text(tr_ws.cell(row_idx, 2).value) or
                                    "").lower() == "treatment":
                first = row_idx + 2
                for r in range(rows):
                    for c in range(cols):
                        state["treatment"][r][c] = to_text(
                            tr_ws.cell(first + r, c + 2).value
                        )
            elif head == "label":                    # the colour table
                for offset in range(1, tr_ws.max_row - row_idx + 1):
                    label = to_text(tr_ws.cell(row_idx + offset, 1).value)
                    slot = to_number(tr_ws.cell(row_idx + offset, 2).value)
                    if label and slot is not None:
                        known[label] = int(slot)
        state["treatments"] = [{"label": k, "slot": v} for k, v in known.items()]

    if file_version < 2:
        # v1 wrote formulas in the engine's own A1 cells; v2 writes plate wells
        for layer in state["layers"].values():
            for r in range(rows):
                for c in range(cols):
                    layer["formula"][r][c] = swap_refs(layer["formula"][r][c])

    # A hand-edited file may name a component the components sheet never listed.
    for group in list(state["layers"]):
        layer = state["layers"][group]
        for r in range(rows):
            for c in range(cols):
                name = layer["comp"][r][c]
                if name and not find_component(state, group, name):
                    state["components"].append(
                        {"group": group, "name": name, "unit": "", "stock": None,
                         "stock_unit": "", "hue": next_hue(state)}
                    )
    return sync_layers(state)
