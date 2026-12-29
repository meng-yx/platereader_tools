"""Plate-map schema and colour rules.

No Dash in here on purpose: analysis scripts can `from plate_map_editor import
read_xlsx` and get the plate map without pulling in a web framework.

The state passed around is plain JSON-able dict, so it drops straight into a
dcc.Store:

    {
      "format": "plate-map", "version": 1,
      "rows": 8, "cols": 12,
      "components": [{"group": .., "name": .., "unit": .., "stock": ..,
                      "stock_unit": .., "hue": 0..7}],
      "treatment": rows x cols free-text labels/None,
      "treatments": [{"label": .., "slot": 0..7}],
      "layers": {"<group>": {"conc": rows x cols floats/None,
                             "comp": rows x cols component-names/None,
                             "formula": rows x cols "=A1/2" strings/None}},
    }

Model: one *layer* per component group. A well holds at most one component per
group, plus that component's concentration - which is why a single 8x12 grid can
show a whole group at once, with hue = which component and tint = how much.

`treatment` is a plate-wide layer: one free-text label per well, belonging to no
component group. Its colours come from a paler palette in a different hue order,
so a treatment map never reads like a component map.

`conc` always holds the *computed* number, so colours, exports and analysis code
never have to think about formulas; `formula` remembers what was typed, so a
formula survives a save/open cycle and keeps recalculating.

`stock` is the concentration of the source reagent, not of any well: it is
carried through the workbook so downstream code can work out dilution factors
and transfer volumes. `stock_unit` may be blank, meaning "same unit as the
plate values".
"""

from __future__ import annotations

import math
import re
import string
from typing import Any, Dict, List, Optional, Tuple

FORMAT_NAME = "plate-map"
FORMAT_VERSION = 2   # v2: formulas are stored in plate wells, not A1 cells

PLATE_SIZES = {6: (2, 3), 12: (3, 4), 24: (4, 6), 48: (6, 8), 96: (8, 12), 384: (16, 24)}
ROW_LABELS = string.ascii_uppercase

# Categorical hues, in slot order, handed out across the whole map (see
# next_hue). The first five clear the all-pairs CVD and normal-vision
# separation gates on a light surface, so up to five components are
# distinguishable by colour alone; past that the printed number, the component
# view and the legend carry the identity.
PALETTE = [
    "#2a78d6",  # blue
    "#eda100",  # yellow
    "#e87ba4",  # magenta
    "#008300",  # green
    "#4a3aa7",  # violet
    "#1baf7a",  # aqua
    "#eb6834",  # orange
    "#e34948",  # red
]
TINT_STEPS = 10      # concentration is binned into this many visible shades
MIN_TINT = 0.18      # a nonzero value never renders as near-white

# Treatments reuse the same eight hues in a deliberately different order, always
# at one pale strength: a treatment map should not read like a component map at
# a glance. The opening four (aqua, red, violet, orange -> mint, pink, lavender,
# peach) avoid the components' opening four, and are far enough apart in hue to
# stay separable once washed out. The label is written in every cell, so these
# are backgrounds behind readable text rather than a colour-only encoding.
TREATMENT_HUE_ORDER = (5, 7, 4, 6, 3, 0, 2, 1)
TREATMENT_TINT = 0.22


# --------------------------------------------------------------------------- #
# colour
# --------------------------------------------------------------------------- #
def _rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(rgb: Tuple[float, float, float]) -> str:
    return "#%02x%02x%02x" % tuple(int(round(max(0, min(255, c)))) for c in rgb)


def tint_step(value: Optional[float], vmax: Optional[float]) -> int:
    """Bin a concentration into 0 (white) .. TINT_STEPS (full colour)."""
    if value is None:
        return 0
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0
    if v <= 0:
        return 0
    if not vmax or vmax <= 0:
        return TINT_STEPS
    return max(1, math.ceil(min(v / vmax, 1.0) * TINT_STEPS))


def mix_white(hex_color: str, t: float) -> str:
    """`t` of the colour over white: 0 is white, 1 is the colour itself."""
    r, g, b = _rgb(hex_color)
    return _hex((255 + (r - 255) * t, 255 + (g - 255) * t, 255 + (b - 255) * t))


def tint_hex(hue: int, step: int) -> str:
    """White -> full hue. step 0 is white, step TINT_STEPS is the pure hue."""
    if step <= 0:
        return "#ffffff"
    return mix_white(PALETTE[hue % len(PALETTE)],
                     MIN_TINT + (1.0 - MIN_TINT) * (step / TINT_STEPS))


def treatment_hex(slot: int) -> str:
    """The pale fill for treatment slot `slot`."""
    hue = TREATMENT_HUE_ORDER[slot % len(TREATMENT_HUE_ORDER)]
    return mix_white(PALETTE[hue], TREATMENT_TINT)


def ink_for(bg_hex: str) -> str:
    """Body text that stays readable on top of a tint."""
    r, g, b = (c / 255 for c in _rgb(bg_hex))
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#111111" if lum > 0.5 else "#ffffff"


def color_css() -> str:
    """Static stylesheet: one class per (hue, tint step).

    Pre-generating these means the grid never needs a custom cell renderer -
    Handsontable keeps its own numeric formatting, dropdown arrows and selection
    highlight, and Python only has to hand it a class name per cell.
    """
    out = [
        "/* generated by plate_format.color_css() - do not edit by hand */",
        ".pm-cell { text-align: center; }",
    ]
    for hue in range(len(PALETTE)):
        for step in range(TINT_STEPS + 1):
            bg = tint_hex(hue, step)
            out.append(
                f".pm-h{hue}-t{step} {{ background: {bg} !important;"
                f" color: {ink_for(bg)} !important; }}"
            )
    for slot in range(len(TREATMENT_HUE_ORDER)):
        bg = treatment_hex(slot)
        out.append(
            f".pm-tr{slot} {{ background: {bg} !important;"
            f" color: {ink_for(bg)} !important; }}"
        )
    for hue, base in enumerate(PALETTE):
        out.append(
            f".pm-h{hue}-e {{ background: #fff !important;"
            f" box-shadow: inset 0 -3px 0 {base}; }}"
        )
        out.append(f".pm-swatch-{hue} {{ background: {base}; }}")
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- #
# state helpers
# --------------------------------------------------------------------------- #
LAYER_GRIDS = ("conc", "comp", "formula")


def empty_layer(rows: int, cols: int) -> Dict[str, list]:
    return {key: [[None] * cols for _ in range(rows)] for key in LAYER_GRIDS}


def new_state(n_wells: int = 96) -> Dict[str, Any]:
    rows, cols = PLATE_SIZES[n_wells]
    return {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "rows": rows,
        "cols": cols,
        "components": [],
        "treatment": [[None] * cols for _ in range(rows)],
        "treatments": [],
        "layers": {},
    }


def groups(state: Dict[str, Any]) -> List[str]:
    """Groups in first-seen order (component order defines group order)."""
    seen: List[str] = []
    for c in state["components"]:
        if c["group"] not in seen:
            seen.append(c["group"])
    return seen


def components_in(state: Dict[str, Any], group: Optional[str]) -> List[Dict[str, Any]]:
    return [c for c in state["components"] if c["group"] == group]


def find_component(state: Dict[str, Any], group: str, name: str) -> Optional[Dict[str, Any]]:
    for c in state["components"]:
        if c["group"] == group and c["name"] == name:
            return c
    return None


def next_hue(state: Dict[str, Any]) -> int:
    """The next free hue, counted across *every* component in the map.

    Rotating per group would give the first component of each group the same
    blue, so two different reagents would share a colour whenever you switched
    groups. Hues are handed out globally instead: the first unused slot, and
    once all eight are spoken for, the least-used one (lowest slot wins ties).
    """
    counts = {h: 0 for h in range(len(PALETTE))}
    for comp in state["components"]:
        counts[comp["hue"] % len(PALETTE)] += 1
    return min(counts, key=lambda h: (counts[h], h))


def next_slot(assigned: List[int]) -> int:
    """The least-used treatment colour slot; lowest index breaks ties."""
    counts = {slot: assigned.count(slot) for slot in range(len(TREATMENT_HUE_ORDER))}
    return min(counts, key=lambda slot: (counts[slot], slot))


def sync_treatments(state: Dict[str, Any]) -> Dict[str, Any]:
    """Resize the treatment grid and keep one colour slot per label in use.

    Labels keep the slot they were first given, so colours do not shuffle as the
    plate is filled in; a label that no longer appears anywhere gives its slot
    back, because there are only eight.
    """
    rows, cols = state["rows"], state["cols"]
    grid = state.get("treatment") or []
    grid = [list(r[:cols]) + [None] * max(0, cols - len(r)) for r in grid[:rows]]
    grid += [[None] * cols for _ in range(rows - len(grid))]
    state["treatment"] = grid

    known = {t["label"]: t["slot"] for t in state.get("treatments", [])}
    in_use: List[str] = []
    for r in range(rows):
        for c in range(cols):
            label = grid[r][c]
            if label and label not in in_use:
                in_use.append(label)

    registry: List[Dict[str, Any]] = []
    assigned: List[int] = []
    for label in in_use:
        slot = known.get(label)
        if slot is None:
            slot = next_slot(assigned)
        slot = int(slot) % len(TREATMENT_HUE_ORDER)
        registry.append({"label": label, "slot": slot})
        assigned.append(slot)
    state["treatments"] = registry
    return state


def treatment_slot(state: Dict[str, Any], label: Optional[str]) -> Optional[int]:
    for entry in state.get("treatments", []):
        if entry["label"] == label:
            return entry["slot"]
    return None


def count_treatment_wells(state: Dict[str, Any], label: str) -> int:
    return sum(
        1
        for r in range(state["rows"])
        for c in range(state["cols"])
        if state["treatment"][r][c] == label
    )


def sync_layers(state: Dict[str, Any]) -> Dict[str, Any]:
    """Create/resize layers to match the component list and plate size."""
    rows, cols = state["rows"], state["cols"]
    wanted = groups(state)
    for g in wanted:
        layer = state["layers"].get(g)
        if layer is None:
            state["layers"][g] = empty_layer(rows, cols)
            continue
        for key in LAYER_GRIDS:
            grid = layer.setdefault(key, [[None] * cols for _ in range(rows)])
            grid = [list(r[:cols]) + [None] * max(0, cols - len(r)) for r in grid[:rows]]
            grid += [[None] * cols for _ in range(rows - len(grid))]
            layer[key] = grid
        names = {c["name"] for c in components_in(state, g)}
        for r in range(rows):
            for c in range(cols):
                if layer["comp"][r][c] not in names:      # component was deleted
                    for key in LAYER_GRIDS:
                        layer[key][r][c] = None
    for g in list(state["layers"]):
        if g not in wanted:
            del state["layers"][g]
    return sync_treatments(state)


def edit_component(
    state: Dict[str, Any],
    group: str,
    name: str,
    *,
    to_group: str,
    to_name: str,
    unit: Any = "",
    stock: Any = None,
    stock_unit: Any = "",
) -> int:
    """Rewrite one component in place, carrying its wells with it.

    Editing a component is not editing a row in a list: the plate refers to a
    component by *name inside a group*, so a rename has to rewrite every well
    that names it, and a change of group has to move those wells into the other
    group's layer. Doing either by hand and then calling `sync_layers` silently
    empties the wells, because sync drops anything a group no longer knows.

    Returns the number of wells given up, which is only ever nonzero when the
    component changes group and the well already holds a component of the group
    it is moving into - a well holds at most one component per group, so there
    is nowhere for the second one to land.

    Raises KeyError if there is no such component, and ValueError if the new
    group and name are already taken by a different one.
    """
    comp = find_component(state, group, name)
    if comp is None:
        raise KeyError(f"no component {name!r} in group {group!r}")

    to_group, to_name = (to_group or "").strip(), (to_name or "").strip()
    if not to_group or not to_name:
        raise ValueError("a component needs a group and a name")
    clash = find_component(state, to_group, to_name)
    if clash is not None and clash is not comp:
        raise ValueError(f"'{to_name}' already exists in '{to_group}'")

    rows, cols = state["rows"], state["cols"]
    source = state["layers"].get(group)
    blocked = 0

    if to_group != group:
        target = state["layers"].setdefault(to_group, empty_layer(rows, cols))
        for r in range(rows):
            for c in range(cols):
                if source is None or source["comp"][r][c] != name:
                    continue
                if target["comp"][r][c] is None:
                    target["comp"][r][c] = to_name
                    target["conc"][r][c] = source["conc"][r][c]
                    target["formula"][r][c] = source["formula"][r][c]
                else:
                    blocked += 1            # that well is spoken for in the new group
                for key in LAYER_GRIDS:
                    source[key][r][c] = None
    elif to_name != name and source is not None:
        for r in range(rows):
            for c in range(cols):
                if source["comp"][r][c] == name:
                    source["comp"][r][c] = to_name

    comp["group"], comp["name"] = to_group, to_name
    comp["unit"] = to_text(unit) or ""
    comp["stock"] = to_number(stock)
    comp["stock_unit"] = to_text(stock_unit) or ""
    sync_layers(state)
    return blocked


def max_conc(state: Dict[str, Any], group: str, name: str) -> Optional[float]:
    """Largest value of one component anywhere on this plate - the colour scale."""
    layer = state["layers"].get(group)
    if not layer:
        return None
    vals = [
        float(layer["conc"][r][c])
        for r in range(state["rows"])
        for c in range(state["cols"])
        if layer["comp"][r][c] == name and layer["conc"][r][c] is not None
    ]
    return max(vals) if vals else None


def count_wells(state: Dict[str, Any], group: Optional[str], name: str) -> int:
    """How many wells this component occupies, values or not."""
    layer = state["layers"].get(group)
    if not layer:
        return 0
    return sum(
        1
        for r in range(state["rows"])
        for c in range(state["cols"])
        if layer["comp"][r][c] == name
    )


def cell_classes(state: Dict[str, Any], group: Optional[str], view: str) -> Dict[str, str]:
    """{"row,col": css-class} for the grid. view is 'conc', 'comp' or 'treatment'."""
    out: Dict[str, str] = {}
    if view == "treatment":
        for r in range(state["rows"]):
            for c in range(state["cols"]):
                slot = treatment_slot(state, state["treatment"][r][c])
                if slot is not None:
                    out[f"{r},{c}"] = f"pm-cell pm-tr{slot}"
        return out
    if not group or group not in state["layers"]:
        return out
    layer = state["layers"][group]
    hues = {c["name"]: c["hue"] for c in components_in(state, group)}
    maxes = {name: max_conc(state, group, name) for name in hues}
    for r in range(state["rows"]):
        for c in range(state["cols"]):
            name = layer["comp"][r][c]
            if name is None or name not in hues:
                continue
            if view == "comp":
                out[f"{r},{c}"] = f"pm-cell pm-h{hues[name]}-t{TINT_STEPS}"
            elif layer["conc"][r][c] is None:
                # assigned to a component but no value yet - flagged with a
                # coloured underline so the assignment is never invisible
                out[f"{r},{c}"] = f"pm-cell pm-h{hues[name]}-e"
            else:
                step = tint_step(layer["conc"][r][c], maxes.get(name))
                out[f"{r},{c}"] = f"pm-cell pm-h{hues[name]}-t{step}"
    return out


def grid_for_view(state: Dict[str, Any], group: Optional[str], view: str) -> List[list]:
    """What the browser should show: formulas where they exist, values elsewhere.

    Handsontable holds the formula text and its engine computes the number; we
    keep both, and hand back the formula so it goes on recalculating.
    """
    rows, cols = state["rows"], state["cols"]
    if view == "treatment":
        return [list(row) for row in state["treatment"]]
    layer = state["layers"].get(group) or empty_layer(rows, cols)
    if view != "conc":
        return [list(row) for row in layer["comp"]]
    return [
        [
            # the grid speaks the engine's dialect; we store the plate's
            swap_refs(layer["formula"][r][c]) if layer["formula"][r][c]
            else layer["conc"][r][c]
            for c in range(cols)
        ]
        for r in range(rows)
    ]


def cell_matches(shown: Any, ours: Any, view: str) -> bool:
    """Does a cell the browser is showing already equal what we hold?"""
    if view != "conc":
        return to_text(shown) == ours
    if isinstance(ours, str):                    # a formula: compare the text
        return to_text(shown) == ours
    if as_formula(shown) is not None:            # a formula we no longer hold: it
        return False                             # reads as None, but is not blank
    return to_number(shown) == ours


# A1 notation is (column letter)(row number); a plate well is (row letter)(column
# number) - the two are transposed. Users type plate wells, so every reference
# is swapped on its way to the formula engine and back. The swap is its own
# inverse: A11 (plate row A, column 11) <-> K1 (engine column K, row 1).
_REF = re.compile(r"(^|[^A-Za-z0-9$])(\$?)([A-Za-z])(\$?)(\d{1,2})(?![A-Za-z0-9])")
_QUOTED = re.compile(r'("[^"]*")')


def _swap_ref(match: "re.Match") -> str:
    prefix, dollar_letter, letter, dollar_number, number = match.groups()
    n = int(number)
    index = ord(letter.upper()) - ord("A")
    if not (1 <= n <= 26) or not (0 <= index <= 25):
        return match.group(0)                    # out of plate range: leave it be
    return (f"{prefix}{dollar_number}{chr(ord('A') + n - 1)}"
            f"{dollar_letter}{index + 1}")


def swap_refs(formula: Optional[str]) -> Optional[str]:
    """Translate a formula between plate wells and spreadsheet cells.

    `=A11/2` (the well in row A, column 11) becomes `=K1/2` for the engine, and
    the same call turns it back. Function names (`=LOG10(A1)`) and quoted text
    are left alone.
    """
    if not isinstance(formula, str) or not formula.startswith("="):
        return formula
    parts = _QUOTED.split(formula)
    for i in range(0, len(parts), 2):            # odd indexes are quoted strings
        parts[i] = _REF.sub(_swap_ref, parts[i])
    return "".join(parts)


def as_formula(value: Any) -> Optional[str]:
    """The formula text of a cell, or None if it holds a plain value."""
    if isinstance(value, str) and value.strip().startswith("="):
        return value.strip()
    return None


def well_id(r: int, c: int) -> str:
    return f"{ROW_LABELS[r]}{c + 1}"


def to_long(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Tidy one-row-per-filled-well view, for analysis code and the xlsx.

    One row per (group, well); a well that only carries a treatment label still
    gets a row, with no group or component.
    """
    rows = []
    seen_wells = set()
    for g in groups(state):
        layer = state["layers"].get(g)
        if not layer:
            continue
        for r in range(state["rows"]):
            for c in range(state["cols"]):
                name, conc = layer["comp"][r][c], layer["conc"][r][c]
                formula = layer["formula"][r][c]
                if name is None and conc is None and formula is None:
                    continue
                comp = find_component(state, g, name) if name else None
                seen_wells.add((r, c))
                rows.append(
                    {
                        "well": well_id(r, c),
                        "row": ROW_LABELS[r],
                        "col": c + 1,
                        "group": g,
                        "treatment": state["treatment"][r][c],
                        "component": name,
                        "concentration": conc,
                        "unit": comp["unit"] if comp else None,
                        "formula": formula,
                        "stock_concentration": comp.get("stock") if comp else None,
                        "stock_unit": (comp.get("stock_unit") or comp.get("unit"))
                        if comp else None,
                    }
                )
    for r in range(state["rows"]):
        for c in range(state["cols"]):
            label = state["treatment"][r][c]
            if label and (r, c) not in seen_wells:
                rows.append(
                    {
                        "well": well_id(r, c),
                        "row": ROW_LABELS[r],
                        "col": c + 1,
                        "group": None,
                        "treatment": label,
                        "component": None,
                        "concentration": None,
                        "unit": None,
                        "formula": None,
                        "stock_concentration": None,
                        "stock_unit": None,
                    }
                )
    return rows


def to_number(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def to_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    return s or None
