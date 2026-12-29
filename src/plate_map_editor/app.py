"""The Dash application: an Excel-like plate grid plus a component tree.

Run it with `python app.py` from the repo root, or:

    from plate_map_editor import create_app
    create_app().run()

How it hangs together
---------------------
* One *layer* per component group; the grid shows exactly one group at a time.
* A well holds at most one component of a group, plus its concentration.
* Hue = which component, tint = how much (white at 0, full hue at the largest
  value that component reaches anywhere on this plate).
* Three views: "concentration" (type numbers or Excel formulas) and "component"
  (pick names from a dropdown) show the selected group's layer; "treatment" is a
  plate-wide free-text label per well, tied to no group and coloured from a
  paler palette. Typing a number into an empty well assigns the component
  currently selected in the sidebar.
* Formulas are evaluated in the browser by HyperFormula, which Handsontable
  drives once the engine is attached (see INJECT_HYPERFORMULA). Python keeps
  both the formula text and the number it produced.
* The plate itself lives in model.py and xlsx.py, neither of which imports
  Dash - so the same reader is usable from analysis scripts.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import dash
from dash import ALL, Dash, Input, Output, State, callback, callback_context, dcc, html
from dash.exceptions import PreventUpdate
from dash_handsontable import HotTable

from . import dialogs, model
from .example import example_state
from .xlsx import read_xlsx, write_xlsx

# Saving in place needs a real path, which a browser will not give a page, so the
# editor asks the *server* for one (see dialogs.py). That is only sane when the
# server is the user's own machine: main() turns it on for a local launch, and a
# WSGI deployment - which imports create_app() and never calls main() - leaves it
# off and keeps the browser-download behaviour.
NATIVE_DIALOGS = False


def default_filename(today: Optional[dt.date] = None) -> str:
    """`platemap_260902.xlsx` - the name a brand-new map is offered."""
    return f"platemap_{(today or dt.date.today()):%y%m%d}.xlsx"

# Handsontable is free for non-commercial and evaluation use; a commercial
# deployment needs a purchased key from handsontable.com.
LICENSE = "non-commercial-and-evaluation"

# Handsontable's formula plugin needs the HyperFormula *class*, which cannot be
# expressed as a JSON prop - so the engine is loaded as a plain script and
# handed over from a hook the first time the grid renders. Drop
# hyperformula.full.min.js into the assets folder next to this file and it is
# served from there instead of the CDN (an offline machine, say); note that
# HyperFormula is GPLv3, so vendoring it into a repository has licence
# consequences that loading it at runtime does not.
HYPERFORMULA_VERSION = "2.7.1"
HYPERFORMULA_CDN = (
    f"https://cdn.jsdelivr.net/npm/hyperformula@{HYPERFORMULA_VERSION}"
    "/dist/hyperformula.full.min.js"
)
ASSETS = Path(__file__).resolve().parent / "assets"
VENDORED_HYPERFORMULA = ASSETS / "hyperformula.full.min.js"

# Runs after every render; both halves are one-shot. The grid sizes itself to
# its box (see #grid-box), and the box is resizable by dragging its corner, so
# something has to tell Handsontable when that box changes - it only watches the
# window on its own.
GRID_BOOTSTRAP = """function() {
    const hot = this;
    if (!hot.__pmResize && window.ResizeObserver) {
        hot.__pmResize = true;
        const box = hot.rootElement.closest('#grid-box') || hot.rootElement.parentElement;
        if (box) {
            new ResizeObserver(function() {
                clearTimeout(hot.__pmResizeTimer);
                // debounced, and out of the observer callback, so the browser
                // does not report a ResizeObserver loop
                hot.__pmResizeTimer = setTimeout(function() {
                    try { hot.refreshDimensions(); } catch (err) { /* destroyed */ }
                }, 40);
            }).observe(box);
        }
    }
    if (!hot.__pmFormulas && window.HyperFormula) {
        hot.__pmFormulas = true;
        // out of the render pass: updateSettings re-renders
        setTimeout(function() {
            try {
                hot.updateSettings({formulas: {engine: window.HyperFormula}});
            } catch (err) {
                console.error('plate map: could not attach HyperFormula', err);
            }
        }, 0);
    }
}"""

# The per-(hue, tint) classes are generated from the palette rather than kept in
# an assets/ file, so an installed copy of the package needs nothing on disk.
INDEX_TEMPLATE = """<!DOCTYPE html>
<html>
    <head>
        {%metas%}<title>{%title%}</title>{%favicon%}{%css%}
        <style>/*PALETTE_CSS*/</style>
    </head>
    <body>
        {%app_entry%}
        <footer>{%config%}{%scripts%}{%renderer%}</footer>
    </body>
</html>
"""

# --------------------------------------------------------------------------- #
# JS sent to the browser as strings (dash_handsontable compiles function props)
# --------------------------------------------------------------------------- #
# getData() is what the engine computed; getSourceData() is what was typed. We
# need both: the numbers drive the colours and the export, the text is what has
# to go back into the grid so the formula keeps living.
_PUSH = (
    "  window.dash_clientside.set_props('store-grid', {data: {"
    "    view: '%s', rows: this.getData(), source: this.getSourceData(),"
    "    n: Date.now()}});"
)


def sync_js(view: str) -> str:
    """Push the whole grid back to Python after any edit. `this` is the table."""
    return (
        "function(changes, source) {"
        "  if (source === 'loadData' || source === 'updateData') { return; }"
        + (_PUSH % view) +
        "}"
    )


def sync_plain_js(view: str) -> str:
    """Same, for hooks with no `source` argument (undo/redo, recalculations)."""
    return "function() {" + (_PUSH % view) + "}"


def after_update_data_js(view: str) -> str:
    """The server has just replaced the grid's data (a Fill, a Clear, a view switch).

    Two things need doing that Handsontable does not do by itself:

    * Drop the undo stack. It describes cells of the data that was replaced, and
      undoing across the swap also rolls the swap back inside HyperFormula,
      which leaves every formula on show as raw text.
    * Send the recalculated numbers back. HyperFormula reports them *during* the
      swap, when getData() still returns formula text, and `mutate` rightly
      ignores that as "not computed yet" - so without a second push, wells
      downstream of the change would keep, and save, their old concentrations.
      Hence the timeout: by then getData() is the computed grid.
    """
    push = ""
    if view == "conc":
        push = (
            "  const hot = this;"
            "  setTimeout(function() {"
            "    if (hot.isDestroyed) { return; }"
            "    window.dash_clientside.set_props('store-grid', {data: {"
            "      view: 'conc', rows: hot.getData(), source: hot.getSourceData(),"
            "      recalc: true, n: Date.now()}});"
            "  }, 0);"
        )
    return "function() {  if (this.clearUndo) { this.clearUndo(); }" + push + "}"


# Mirrors model.swap_refs: what the user types is in plate wells (row letter,
# column number); what the engine evaluates is in spreadsheet cells (column
# letter, row number). Only edits are translated - autofill, undo and paste all
# carry engine-side text already.
SWAP_FN = r"""
    var pmSwap = function (text) {
        if (typeof text !== 'string' || text.charAt(0) !== '=') { return text; }
        return text.split(/("[^"]*")/).map(function (part, i) {
            if (i % 2) { return part; }
            return part.replace(
                /(^|[^A-Za-z0-9$])(\$?)([A-Za-z])(\$?)(\d{1,2})(?![A-Za-z0-9])/g,
                function (whole, pre, dollarLetter, letter, dollarNumber, number) {
                    var n = parseInt(number, 10);
                    var idx = letter.toUpperCase().charCodeAt(0) - 65;
                    if (n < 1 || n > 26 || idx < 0 || idx > 25) { return whole; }
                    return pre + dollarNumber + String.fromCharCode(64 + n) +
                           dollarLetter + (idx + 1);
                });
        }).join('');
    };
"""


def before_change_js(view: str) -> str:
    """Typed plate references (=A11/2) -> engine references, before HyperFormula
    ever sees them. Only `edit`: autofill and undo hand back engine text."""
    if view != "conc":
        return "function() { return; }"
    return (
        "function(changes, source) {"
        "  if (source !== 'edit' || !changes) { return; }"
        + SWAP_FN +
        "  for (var i = 0; i < changes.length; i++) {"
        "    var v = changes[i][3];"
        "    if (typeof v === 'string' && v.charAt(0) === '=') {"
        "      changes[i][3] = pmSwap(v);"
        "    }"
        "  }"
        "}"
    )


def begin_edit_js(view: str) -> str:
    """...and back again, so reopening a cell shows the wells that were typed.

    Only when the editor opened *on the formula* (double click, F2, Enter).
    Typing over a cell opens it empty, and putting the formula back then would
    append the keystrokes to it: `50` over `=A2/2` became `=A2/250`.
    """
    if view != "conc":
        return "function() { return; }"
    return (
        "function(row, col) {"
        + SWAP_FN +
        "  var editor = this.getActiveEditor();"
        "  if (!editor) { return; }"
        "  var src = this.getSourceDataAtCell(row, col);"
        "  if (typeof src === 'string' && src.charAt(0) === '='"
        "      && editor.getValue() === src) {"
        "    editor.setValue(pmSwap(src));"
        "  }"
        "}"
    )


SELECT_JS = (
    "function(row, col, row2, col2) {"
    "  window.dash_clientside.set_props('store-sel',"
    "   {data: [row, col, row2, col2]});"
    "}"
)


def cells_js(classes: Dict[str, str]) -> str:
    """Per-cell class names, baked into the `cells` function prop."""
    return (
        f"function(row, col) {{ const K = {json.dumps(classes)};"
        " const p = {}; const k = K[row + ',' + col];"
        " p.className = k ? k : 'pm-cell'; return p; }"
    )


# --------------------------------------------------------------------------- #
# layout
# --------------------------------------------------------------------------- #
CARD = {"border": "1px solid #e3e3e0", "borderRadius": 6, "padding": "10px 12px",
        "marginBottom": 12, "background": "#fff"}
LABEL = {"fontSize": 11, "textTransform": "uppercase", "letterSpacing": ".04em",
         "color": "#6b6a66", "marginBottom": 4}
BTN = {"padding": "5px 10px", "border": "1px solid #cfcfca", "borderRadius": 4,
       "background": "#fff", "cursor": "pointer", "fontSize": 13}
BTN_OFF = {**BTN, "color": "#b6b5b0", "borderColor": "#e6e5e1",
           "background": "#fafaf8", "cursor": "not-allowed"}

DEFAULT_WELLS = 384

ROW_HEIGHT = 28
GRID_BOX_HEIGHT = 460          # starting height; the user can drag from there

FORMULA_HINT = ("Cells take Excel formulas, in plate wells: =A11/2 is half of "
                "well A11. =SUM(A1:A12), =B1*0.5 - drag the fill handle to "
                "carry one across a row.")
TREATMENT_HINT = ("One free-text label per well, across the whole plate - not "
                  "tied to a component group. Each distinct label gets its own "
                  "pale colour.")

def layout() -> html.Div:
    """Built per page load, so a reload always starts from an empty plate."""
    return html.Div(
    style={"display": "flex", "gap": 16, "padding": 16, "alignItems": "flex-start",
           "fontFamily": "system-ui, -apple-system, sans-serif", "background": "#faf9f7",
           "minHeight": "100vh"},
    children=[
        # ---------------- sidebar ---------------- #
        html.Div(
            style={"width": 330, "flex": "0 0 330px"},
            children=[
                html.H3("Plate map", style={"margin": "0 0 12px"}),
                html.Div(style=CARD, children=[
                    html.Div("Plate", style=LABEL),
                    dcc.Dropdown(
                        id="plate-size", clearable=False,
                        options=[{"label": f"{n}-well", "value": n} for n in sorted(model.PLATE_SIZES)],
                        value=DEFAULT_WELLS, style={"marginBottom": 8}),
                    html.Div("File", style=LABEL),
                    html.Div(id="file-path", style={"fontSize": 12, "marginBottom": 6,
                                                    "color": "#6b6a66",
                                                    "overflowWrap": "anywhere"}),
                    html.Div(style={"display": "flex", "gap": 6}, children=[
                        # both openers always exist so their callbacks resolve;
                        # only the one this launch can use is visible
                        html.Div(style={} if NATIVE_DIALOGS else {"display": "none"},
                                 children=html.Button("Open", id="open-btn", n_clicks=0,
                                                      style=BTN)),
                        html.Div(style={"display": "none"} if NATIVE_DIALOGS else {},
                                 children=dcc.Upload(
                                     id="upload",
                                     children=html.Button("Open .xlsx", style=BTN))),
                        html.Button("Save", id="save-btn", n_clicks=0, style=BTN),
                        html.Button("Save as", id="save-as-btn", n_clicks=0, style=BTN),
                    ]),
                    html.Button("Load example map", id="example-btn", n_clicks=0,
                                style={**BTN, "marginTop": 6, "width": "100%"}),
                    html.Button("New", id="new-btn", n_clicks=0,
                                style={**BTN, "marginTop": 6, "width": "100%"}),
                    dcc.Download(id="download"),
                    # the workbook this map came from, when there is one; None
                    # means "never been on disk", which is what makes Save ask
                    dcc.Store(id="store-path"),
                ]),
                html.Div(style=CARD, children=[
                    html.Div("Components", style=LABEL),
                    html.Div(id="tree"),
                    html.Hr(style={"border": "none", "borderTop": "1px solid #eee",
                                   "margin": "10px 0"}),
                    html.Div("Add / edit component", style=LABEL),
                    html.Datalist(id="group-list"),
                    dcc.Input(id="f-group", placeholder="group", list="group-list",
                              style={"width": "100%", "marginBottom": 4, "padding": 4}),
                    dcc.Input(id="f-name", placeholder="component name",
                              style={"width": "100%", "marginBottom": 4, "padding": 4}),
                    dcc.Input(id="f-unit", placeholder="unit on the plate (e.g. uM)",
                              style={"width": "100%", "marginBottom": 4, "padding": 4}),
                    html.Div(style={"display": "flex", "gap": 4}, children=[
                        dcc.Input(id="f-stock", placeholder="stock conc", type="number",
                                  style={"width": "55%", "padding": 4}),
                        dcc.Input(id="f-stock-unit", placeholder="stock unit",
                                  style={"width": "45%", "padding": 4}),
                    ]),
                    html.Div("Stock is the source reagent's concentration - it is "
                             "carried into the .xlsx for dilution maths, never "
                             "written into wells.",
                             style={"fontSize": 11, "color": "#8a8981", "margin": "4px 0 0"}),
                    html.Div(style={"display": "flex", "gap": 6, "marginTop": 6},
                             children=[
                        html.Button("Add", id="add-btn", n_clicks=0,
                                    style={**BTN, "flex": 1}),
                        # only meaningful with a component selected; `disabled`
                        # is what actually blocks the click, the style only says so
                        html.Button("Update", id="update-btn", n_clicks=0,
                                    disabled=True,
                                    style={**BTN_OFF, "flex": 1}),
                    ]),
                ]),
                html.Div(id="msg", style={"fontSize": 12, "color": "#8a5a00",
                                          "minHeight": 32, "padding": "0 2px"}),
            ],
        ),
        # ---------------- grid ---------------- #
        html.Div(
            style={"flex": 1, "minWidth": 0},
            children=[
                html.Div(style={"display": "flex", "alignItems": "baseline", "gap": 16,
                                "marginBottom": 8},
                         children=[
                             html.H3(id="grid-title", style={"margin": 0}),
                             dcc.RadioItems(
                                 id="view", value="conc", inline=True,
                                 options=[{"label": " concentration ", "value": "conc"},
                                          {"label": " component ", "value": "comp"},
                                          {"label": " treatment ", "value": "treatment"}],
                                 style={"fontSize": 13}),
                         ]),
                html.Div(style={**CARD, "padding": 8}, children=[
                    html.Div(
                        id="grid-box",
                        # drag the corner: the browser writes width/height here
                        # and the ResizeObserver in GRID_BOOTSTRAP tells the
                        # grid to follow
                        style={"height": GRID_BOX_HEIGHT, "minHeight": 160,
                               "minWidth": 320, "maxWidth": "100%",
                               "resize": "both", "overflow": "hidden"},
                        children=[
                    HotTable(
                        id="hot",
                        data=[[None] * 12 for _ in range(8)],
                        licenseKey=LICENSE,
                        rowHeaders=list(model.ROW_LABELS[:8]),
                        colHeaders=[str(i + 1) for i in range(12)],
                        colWidths=52,
                        rowHeights=ROW_HEIGHT,
                        width="100%",
                        height="100%",
                        stretchH="all",
                        outsideClickDeselects=False,
                        manualColumnResize=True,
                        cells=cells_js({}),
                        afterChange=sync_js("conc"),
                        afterUndo=sync_plain_js("conc"),
                        afterRedo=sync_plain_js("conc"),
                        afterFormulasValuesUpdate=sync_plain_js("conc"),
                        afterUpdateData=after_update_data_js("conc"),
                        beforeChange=before_change_js("conc"),
                        afterBeginEditing=begin_edit_js("conc"),
                        afterSelectionEnd=SELECT_JS,
                        afterRender=GRID_BOOTSTRAP,
                    ),
                        ],
                    ),
                ]),
                html.Div(style={**CARD, "display": "flex", "gap": 8, "alignItems": "center",
                                "flexWrap": "wrap"},
                         children=[
                             html.Span("Selection:", style={"fontSize": 12, "color": "#6b6a66"}),
                             html.Div(id="component-tools",
                                      style={"display": "flex", "gap": 8},
                                      children=[
                                          dcc.Input(id="apply-value", type="number",
                                                    placeholder="value",
                                                    style={"width": 90, "padding": 4}),
                                          html.Button("Fill with selected component",
                                                      id="apply-btn", n_clicks=0, style=BTN),
                                      ]),
                             html.Div(id="treatment-tools",
                                      style={"display": "none", "gap": 8},
                                      children=[
                                          dcc.Input(id="label-value", type="text",
                                                    placeholder="treatment label",
                                                    style={"width": 160, "padding": 4}),
                                          html.Button("Label wells", id="label-btn",
                                                      n_clicks=0, style=BTN),
                                      ]),
                             html.Button("Clear wells", id="clear-btn", n_clicks=0, style=BTN),
                             html.Span(id="sel-label", style={"fontSize": 12, "color": "#6b6a66"}),
                             html.Span(id="view-hint", children=FORMULA_HINT,
                                       style={"fontSize": 11, "color": "#8a8981",
                                              "flexBasis": "100%"}),
                         ]),
                html.Div(id="legend", style=CARD),
            ],
        ),
        dcc.Store(id="store-plate", data=model.new_state(DEFAULT_WELLS)),
        dcc.Store(id="store-active", data={"group": None, "name": None}),
        dcc.Store(id="store-grid"),
        dcc.Store(id="store-sel"),
    ],
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def active_in(state: Dict[str, Any], active: Optional[dict], group: Optional[str]):
    """The component the sidebar has selected, if it belongs to `group`."""
    if active and active.get("group") == group:
        comp = model.find_component(state, group, active.get("name"))
        if comp:
            return comp
    members = model.components_in(state, group)
    return members[0] if len(members) == 1 else None


def current_group(state: Dict[str, Any], active: Optional[dict]) -> Optional[str]:
    names = model.groups(state)
    if active and active.get("group") in names:
        return active["group"]
    return names[0] if names else None


def same_grid(client_rows, data, key: str, rows: int, cols: int) -> bool:
    """Is the browser already showing exactly this data?

    Pushing `data` back into Handsontable counts as loadData, which wipes its
    undo stack - so after an ordinary edit we hand back everything *except*
    data, and Ctrl+Z keeps working.
    """
    if not client_rows or len(client_rows) < rows:
        return False
    for r in range(rows):
        row = client_rows[r]
        if len(row) < cols:
            return False
        for c in range(cols):
            if not model.cell_matches(row[c], data[r][c], key):
                return False
    return True


def norm_sel(sel, rows: int, cols: int):
    if not sel or len(sel) != 4:
        return None
    r1, c1, r2, c2 = (int(v) for v in sel)
    r1, r2 = sorted((max(0, r1), min(rows - 1, r2)))
    c1, c2 = sorted((max(0, c1), min(cols - 1, c2)))
    return r1, c1, r2, c2


# --------------------------------------------------------------------------- #
# sidebar selection: pick the displayed group / the active component
# --------------------------------------------------------------------------- #
@callback(
    Output("store-active", "data"),
    Input({"type": "comp-btn", "group": ALL, "name": ALL}, "n_clicks"),
    Input({"type": "group-btn", "group": ALL}, "n_clicks"),
    State("store-active", "data"),
    prevent_initial_call=True,
)
def select(_comp_clicks, _group_clicks, active):
    trig = callback_context.triggered_id
    if not isinstance(trig, dict) or not callback_context.triggered[0]["value"]:
        raise PreventUpdate
    if trig["type"] == "comp-btn":
        return {"group": trig["group"], "name": trig["name"]}
    if (active or {}).get("group") == trig["group"]:
        raise PreventUpdate                      # already showing it
    return {"group": trig["group"], "name": None}


# --------------------------------------------------------------------------- #
# every mutation of the plate goes through here
# --------------------------------------------------------------------------- #
@callback(
    Output("store-plate", "data"),
    Output("store-active", "data", allow_duplicate=True),
    Output("plate-size", "value", allow_duplicate=True),
    Output("msg", "children"),
    Input("store-grid", "data"),
    Input("add-btn", "n_clicks"),
    Input("update-btn", "n_clicks"),
    Input("example-btn", "n_clicks"),
    Input("new-btn", "n_clicks"),
    Input({"type": "comp-del", "group": ALL, "name": ALL}, "n_clicks"),
    Input({"type": "comp-stock", "group": ALL, "name": ALL}, "value"),
    Input("apply-btn", "n_clicks"),
    Input("label-btn", "n_clicks"),
    Input("clear-btn", "n_clicks"),
    Input("plate-size", "value"),
    State("store-plate", "data"),
    State("store-active", "data"),
    State("store-sel", "data"),
    State("view", "value"),
    State("apply-value", "value"),
    State("label-value", "value"),
    State("f-group", "value"),
    State("f-name", "value"),
    State("f-unit", "value"),
    State("f-stock", "value"),
    State("f-stock-unit", "value"),
    prevent_initial_call=True,
)
def mutate(grid, _add, _update, _example, _new, _del, _stock, _apply, _label, _clear,
           n_wells,
           state, active, sel, view, apply_value, label_value,
           f_group, f_name, f_unit, f_stock, f_stock_unit):
    trig = callback_context.triggered_id
    state = json.loads(json.dumps(state))         # never mutate the store in place
    group = current_group(state, active)
    msg = ""

    # ---- edits made in the grid ------------------------------------------- #
    if trig == "store-grid":
        if not grid or grid.get("view") != view:
            raise PreventUpdate
        if view == "treatment":
            typed = grid.get("source") or grid["rows"]
            touched = False
            for r in range(min(state["rows"], len(typed))):
                for c in range(min(state["cols"], len(typed[r]))):
                    # the text as typed, not what a formula engine made of it
                    label = model.to_text(typed[r][c])
                    if label != state["treatment"][r][c]:
                        state["treatment"][r][c] = label
                        touched = True
            if not touched:
                raise PreventUpdate          # a redraw, not an edit
            model.sync_treatments(state)
            return state, dash.no_update, dash.no_update, ""
        if not group:
            raise PreventUpdate
        layer = state["layers"][group]
        comp = active_in(state, active, group)
        names = {c["name"] for c in model.components_in(state, group)}
        typed = grid.get("source") or grid["rows"]
        unassigned = 0
        broken = 0
        touched = False
        for r in range(min(state["rows"], len(grid["rows"]))):
            for c in range(min(state["cols"], len(grid["rows"][r]))):
                raw = grid["rows"][r][c]
                if view == "conc":
                    src = typed[r][c] if r < len(typed) and c < len(typed[r]) else None
                    # engine text in, plate wells stored
                    formula = model.swap_refs(model.as_formula(src))
                    # A data push reaches us before HyperFormula has recalculated,
                    # so the value slot can still hold the formula text itself.
                    # That means "not computed yet", not "no value": keep what we
                    # had and let the recalculation arrive on its own hook.
                    pending = formula is not None and model.as_formula(raw) is not None
                    new = layer["conc"][r][c] if pending else model.to_number(raw)
                    if new == layer["conc"][r][c] and formula == layer["formula"][r][c]:
                        continue
                    if new is None and formula is None:
                        # Clearing a number leaves the well assigned but blank.
                        # Handsontable's undo only knows about the numbers, so
                        # wiping the component here would make Ctrl/Cmd+Z hand
                        # the wells to whichever component is active instead of
                        # the one that was there. "Clear wells" empties fully.
                        layer["conc"][r][c] = layer["formula"][r][c] = None
                        touched = True
                    elif layer["comp"][r][c] in names:
                        layer["conc"][r][c] = new
                        layer["formula"][r][c] = formula
                        touched = True
                    elif comp is not None:                # fills go to the active one
                        layer["comp"][r][c] = comp["name"]
                        layer["conc"][r][c] = new
                        layer["formula"][r][c] = formula
                        touched = True
                    else:
                        unassigned += 1
                        continue
                    if (formula is not None and new is None
                            and isinstance(raw, str) and raw.startswith("#")):
                        broken += 1                       # #DIV/0!, #REF! and friends
                else:
                    new = model.to_text(raw)
                    if new == layer["comp"][r][c]:
                        continue
                    if new is None:
                        layer["conc"][r][c] = layer["comp"][r][c] = None
                        touched = True
                    elif new in names:
                        layer["comp"][r][c] = new
                        touched = True
        if not (touched or unassigned or broken):
            raise PreventUpdate              # a redraw, not an edit
        if unassigned:
            msg = (f"{unassigned} well(s) ignored: pick a component in "
                   f"'{group}' first, then type.")
        elif broken:
            msg = f"{broken} formula(s) did not evaluate - the cell shows the error."
        elif grid.get("recalc"):
            msg = dash.no_update             # keep what the Fill or Clear just said

    # ---- add a component --------------------------------------------------- #
    elif trig == "add-btn":
        g, n = (f_group or "").strip(), (f_name or "").strip()
        if not g or not n:
            return dash.no_update, dash.no_update, dash.no_update, "Give the component a group and a name."
        if model.find_component(state, g, n):
            return (dash.no_update, dash.no_update, dash.no_update,
                    f"'{n}' already exists in '{g}'.")
        state["components"].append({
            "group": g, "name": n, "unit": (f_unit or "").strip(),
            "stock": model.to_number(f_stock),
            "stock_unit": (f_stock_unit or "").strip(),
            "hue": model.next_hue(state)})
        model.sync_layers(state)
        return state, {"group": g, "name": n}, dash.no_update, f"Added {n} to {g}."

    # ---- edit the selected component --------------------------------------- #
    elif trig == "update-btn":
        selected = model.find_component(state, (active or {}).get("group"),
                                        (active or {}).get("name"))
        if selected is None:
            return (dash.no_update, dash.no_update, dash.no_update,
                    "Select a component in the list first.")
        # edit_component rewrites `selected` in place, so remember what it was
        # before calling it or the message can only ever say "no change"
        old_group, old_name = selected["group"], selected["name"]
        try:
            blocked = model.edit_component(
                state, old_group, old_name,
                to_group=f_group, to_name=f_name, unit=f_unit,
                stock=f_stock, stock_unit=f_stock_unit)
        except (KeyError, ValueError) as exc:
            return dash.no_update, dash.no_update, dash.no_update, str(exc)
        g, n = (f_group or "").strip(), (f_name or "").strip()
        msg = (f"Updated {old_name} in {old_group}." if (g, n) == (old_group, old_name)
               else f"Updated {old_name} in {old_group} -> {n} in {g}.")
        if blocked:
            msg += (f" {blocked} well(s) were dropped: they already held a "
                    f"component of '{g}'.")
        return state, {"group": g, "name": n}, dash.no_update, msg

    # ---- load the example map ---------------------------------------------- #
    elif trig == "example-btn":
        state = example_state()
        return (state, {"group": "Carbon source", "name": "Glucose"},
                state["rows"] * state["cols"], "Loaded the example map.")

    # ---- start a new map --------------------------------------------------- #
    elif trig == "new-btn":
        # keep the plate geometry: someone working in 96-well plates wants
        # another 96-well plate, not the 384 the editor opens on
        n_wells = state["rows"] * state["cols"]
        state = model.new_state(n_wells)
        return (state, None, n_wells,
                f"New empty {state['rows']} x {state['cols']} plate.")

    # ---- delete a component ------------------------------------------------ #
    elif isinstance(trig, dict) and trig["type"] == "comp-del":
        if not callback_context.triggered[0]["value"]:
            raise PreventUpdate                   # fired by the button appearing
        state["components"] = [
            c for c in state["components"]
            if not (c["group"] == trig["group"] and c["name"] == trig["name"])
        ]
        model.sync_layers(state)                     # also clears its wells
        msg = f"Removed {trig['name']}."
        if (active or {}).get("name") == trig["name"]:
            active = {"group": trig["group"], "name": None}
            return state, active, dash.no_update, msg

    # ---- edit a stock concentration ---------------------------------------- #
    elif isinstance(trig, dict) and trig["type"] == "comp-stock":
        comp = model.find_component(state, trig["group"], trig["name"])
        new = model.to_number(callback_context.triggered[0]["value"])
        if comp is None or comp.get("stock") == new:
            raise PreventUpdate                   # fired by the input appearing
        comp["stock"] = new
        unit = comp.get("stock_unit") or comp.get("unit") or ""
        msg = (f"{comp['name']} stock = {new:g} {unit}".rstrip() if new is not None
               else f"{comp['name']} stock cleared.")

    # ---- selection tools --------------------------------------------------- #
    elif trig in ("apply-btn", "clear-btn", "label-btn"):
        box = norm_sel(sel, state["rows"], state["cols"])
        if not box:
            return (dash.no_update, dash.no_update, dash.no_update,
                    "Select wells in the grid first.")
        r1, c1, r2, c2 = box
        if view == "treatment":
            # the treatment layer is plate-wide, so it needs no group at all
            if trig == "apply-btn":
                raise PreventUpdate
            label = (label_value or "").strip() if trig == "label-btn" else None
            if trig == "label-btn" and not label:
                return (dash.no_update, dash.no_update, dash.no_update,
                        "Type a label to apply to the selected wells.")
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    state["treatment"][r][c] = label
            model.sync_treatments(state)
            span = f"{model.well_id(r1, c1)}:{model.well_id(r2, c2)}"
            return (state, dash.no_update, dash.no_update,
                    f"{label} -> {span}." if label else f"Cleared labels in {span}.")
        if not group:
            return (dash.no_update, dash.no_update, dash.no_update,
                    "Add a component first.")
        layer = state["layers"][group]
        if trig == "label-btn":
            raise PreventUpdate
        if trig == "clear-btn":
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    for key in model.LAYER_GRIDS:
                        layer[key][r][c] = None
            msg = f"Cleared {model.well_id(r1, c1)}:{model.well_id(r2, c2)}."
        else:
            comp = active_in(state, active, group)
            if comp is None:
                return (dash.no_update, dash.no_update, dash.no_update,
                        "Pick a component in the sidebar first.")
            value = model.to_number(apply_value)   # blank = assign only, keep values
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    layer["comp"][r][c] = comp["name"]
                    if value is not None:
                        layer["conc"][r][c] = value
                        layer["formula"][r][c] = None     # a literal wins
            shown = "" if value is None else f" at {value} {comp['unit']}".rstrip()
            msg = f"{comp['name']}{shown} -> {model.well_id(r1, c1)}:{model.well_id(r2, c2)}."

    # ---- plate size -------------------------------------------------------- #
    elif trig == "plate-size":
        rows, cols = model.PLATE_SIZES[int(n_wells)]
        if (rows, cols) == (state["rows"], state["cols"]):
            raise PreventUpdate
        state["rows"], state["cols"] = rows, cols
        model.sync_layers(state)
        msg = f"Plate is now {rows} x {cols}. Wells outside the new plate were dropped."

    return state, dash.no_update, dash.no_update, msg


# --------------------------------------------------------------------------- #
# render: grid, tree, legend
# --------------------------------------------------------------------------- #
@callback(
    Output("hot", "data"),
    Output("hot", "columns"),
    Output("hot", "cells"),
    Output("hot", "rowHeaders"),
    Output("hot", "colHeaders"),
    Output("grid-box", "style"),
    Output("hot", "colWidths"),
    Output("hot", "rowHeights"),
    Output("hot", "afterChange"),
    Output("hot", "afterUndo"),
    Output("hot", "afterRedo"),
    Output("hot", "afterFormulasValuesUpdate"),
    Output("hot", "afterUpdateData"),
    Output("hot", "beforeChange"),
    Output("hot", "afterBeginEditing"),
    Output("tree", "children"),
    Output("group-list", "children"),
    Output("legend", "children"),
    Output("grid-title", "children"),
    Output("component-tools", "style"),
    Output("treatment-tools", "style"),
    Output("view-hint", "children"),
    Input("store-plate", "data"),
    Input("store-active", "data"),
    Input("view", "value"),
    State("store-grid", "data"),
)
def render(state, active, view, grid):
    rows, cols = state["rows"], state["cols"]
    group = current_group(state, active)
    members = model.components_in(state, group)
    layer = state["layers"].get(group) or model.empty_layer(rows, cols)
    key = view if view in ("conc", "comp", "treatment") else "conc"
    data = model.grid_for_view(state, group, key)

    if key == "treatment":
        # plate-wide and free text: always editable, components or not
        columns = [{"data": c, "type": "text"} for c in range(cols)]
    elif not members:
        # nothing to assign a value to yet - keep the grid look, refuse edits
        columns = [{"data": c, "readOnly": True} for c in range(cols)]
    elif view == "conc":
        columns = [{"data": c, "type": "numeric"} for c in range(cols)]
    else:
        source = [c["name"] for c in members]
        columns = [{"data": c, "type": "dropdown", "source": source,
                    "allowInvalid": False} for c in range(cols)]

    # ---- component tree ---- #
    tree = []
    for g in model.groups(state):
        picked_group = g == group
        kids = []
        for comp in model.components_in(state, g):
            picked = picked_group and (active or {}).get("name") == comp["name"]
            vmax = model.max_conc(state, g, comp["name"])
            n_wells = model.count_wells(state, g, comp["name"])
            kids.append(html.Div(
                style={"display": "flex", "alignItems": "center", "gap": 6,
                       "padding": "2px 4px", "borderRadius": 4,
                       "background": "#eef4fd" if picked else "transparent"},
                children=[
                    html.Span(
                        style={"width": 14, "height": 14, "borderRadius": 3, "flex": "0 0 14px",
                               "border": "1px solid rgba(0,0,0,.25)",
                               "background": model.PALETTE[comp["hue"] % len(model.PALETTE)]}),
                    html.Button(
                        f"{comp['name']}",
                        id={"type": "comp-btn", "group": g, "name": comp["name"]},
                        n_clicks=0,
                        style={"border": "none", "background": "none", "cursor": "pointer",
                               "padding": 0, "fontSize": 13,
                               "fontWeight": 600 if picked else 400}),
                    html.Span(f"{comp['unit'] or ''}", style={"fontSize": 11, "color": "#8a8981"}),
                    html.Span(f"max {vmax:g}" if vmax is not None
                              else ("no values" if n_wells else "unused"),
                              style={"fontSize": 11, "color": "#8a8981", "marginLeft": "auto"}),
                    html.Button("x", id={"type": "comp-del", "group": g, "name": comp["name"]},
                                n_clicks=0,
                                style={"border": "none", "background": "none", "cursor": "pointer",
                                       "color": "#b33", "fontSize": 12}),
                ]))
        tree.append(html.Details(open=picked_group, children=[
            html.Summary(html.Button(
                f"{g}  ({len(model.components_in(state, g))})",
                id={"type": "group-btn", "group": g}, n_clicks=0,
                style={"border": "none", "background": "none", "cursor": "pointer",
                       "fontSize": 13, "fontWeight": 700 if picked_group else 500}),
                style={"cursor": "pointer", "listStyle": "none"}),
            html.Div(kids, style={"paddingLeft": 14}),
        ]))

    # ---- legend: identity is never colour-alone ---- #
    legend = [html.Div("Legend", style=LABEL)]
    if key == "treatment":
        if not state["treatments"]:
            legend.append(html.Span("No labels yet - type into any well, or "
                                    "select a block and use Label wells.",
                                    style={"fontSize": 12, "color": "#8a8981"}))
        for entry in state["treatments"]:
            n = model.count_treatment_wells(state, entry["label"])
            legend.append(html.Div(
                style={"display": "flex", "alignItems": "center", "gap": 8,
                       "marginTop": 4},
                children=[
                    html.Div(style={"width": 120, "height": 12, "borderRadius": 2,
                                    "border": "1px solid #ddd",
                                    "background": model.treatment_hex(entry["slot"])}),
                    html.Span(entry["label"],
                              style={"fontSize": 13, "fontWeight": 600}),
                    html.Span(f"{n} well{'s' if n != 1 else ''}",
                              style={"fontSize": 12, "color": "#8a8981"}),
                ]))
    elif not members:
        legend.append(html.Span("No components in this group yet.",
                                style={"fontSize": 12, "color": "#8a8981"}))
    for comp in (members if key != "treatment" else []):
        base = model.PALETTE[comp["hue"] % len(model.PALETTE)]
        vmax = model.max_conc(state, group, comp["name"])
        n = model.count_wells(state, group, comp["name"])
        if vmax is not None:
            span = f"0 - {vmax:g} {comp['unit']}".strip()
        elif n:
            span = f"no values yet ({comp['unit']})" if comp["unit"] else "no values yet"
        else:
            span = f"unused ({comp['unit']})" if comp["unit"] else "unused"
        legend.append(html.Div(
            style={"display": "flex", "alignItems": "center", "gap": 8, "marginTop": 4},
            children=[
                html.Div(style={"width": 120, "height": 12, "borderRadius": 2,
                                "border": "1px solid #ddd",
                                "background": f"linear-gradient(to right, #fff, {base})"}),
                html.Span(f"{comp['name']}", style={"fontSize": 13, "fontWeight": 600}),
                html.Span(span, style={"fontSize": 12, "color": "#6b6a66"}),
                html.Span(f"{n} well{'s' if n != 1 else ''}",
                          style={"fontSize": 12, "color": "#8a8981"}),
                html.Span("stock", style={"fontSize": 11, "color": "#8a8981",
                                          "marginLeft": "auto"}),
                dcc.Input(id={"type": "comp-stock", "group": group, "name": comp["name"]},
                          type="number", value=comp.get("stock"), debounce=True,
                          style={"width": 78, "padding": "2px 4px", "fontSize": 12}),
                html.Span(comp.get("stock_unit") or comp["unit"] or "",
                          style={"fontSize": 12, "color": "#6b6a66", "width": 56}),
            ]))

    datalist = [html.Option(value=g) for g in model.groups(state)]
    title = "Treatment" if key == "treatment" else (group or "Add a component to start")
    # component names need room; numbers do not
    col_w = 52 if view == "conc" else 92        # names need more room than numbers
    row_h = ROW_HEIGHT                          # same in every view, so switching
                                                # view never rewrites the box style
                                                # and never undoes a manual resize
    # tall enough for the whole plate where that fits on a screen; the drag
    # handle takes over from there
    box = {"height": min(rows * row_h + 46, 620), "minHeight": 160,
           "minWidth": 320, "maxWidth": "100%",
           "resize": "both", "overflow": "hidden"}
    shown = (grid or {}).get("source") or (grid or {}).get("rows")
    if (grid or {}).get("view") == key and same_grid(shown, data, key, rows, cols):
        data = dash.no_update            # leave the client's undo history intact
    return (data, columns, cells_js(model.cell_classes(state, group, key)),
            list(model.ROW_LABELS[:rows]), [str(i + 1) for i in range(cols)],
            box, col_w, row_h,
            sync_js(key), sync_plain_js(key), sync_plain_js(key),
            sync_plain_js(key), after_update_data_js(key),
            before_change_js(key), begin_edit_js(key),
            tree, datalist, legend, title,
            {"display": "none" if key == "treatment" else "flex", "gap": 8},
            {"display": "flex" if key == "treatment" else "none", "gap": 8},
            TREATMENT_HINT if key == "treatment" else FORMULA_HINT)


@callback(
    Output("f-group", "value"),
    Output("f-name", "value"),
    Output("f-unit", "value"),
    Output("f-stock", "value"),
    Output("f-stock-unit", "value"),
    Output("update-btn", "disabled"),
    Output("update-btn", "style"),
    Input("store-active", "data"),
    State("store-plate", "data"),
)
def fill_form(active, state):
    """Show the selected component's stored values, ready to be edited.

    The sidebar's selection is the only thing that says *which* component Update
    means, so the form and the button follow it together: no selection, no
    Update. Selecting a group rather than a component counts as no selection -
    it is what the tree highlights, and there is nothing to edit.
    """
    selected = model.find_component(state, (active or {}).get("group"),
                                    (active or {}).get("name")) if state else None
    if selected is None:
        off = (True, {**BTN_OFF, "flex": 1})
        if active is None or active.get("new_map"):
            # another map: what the form holds belongs to the last one, and
            # Add would carry its stock concentration over unnoticed
            return ("",) * 5 + off
        # keep whatever was typed; only the button changes
        return (dash.no_update,) * 5 + off
    return (selected["group"], selected["name"], selected.get("unit") or "",
            selected.get("stock"), selected.get("stock_unit") or "",
            False, {**BTN, "flex": 1})


@callback(Output("sel-label", "children"), Input("store-sel", "data"),
              State("store-plate", "data"))
def show_selection(sel, state):
    box = norm_sel(sel, state["rows"], state["cols"])
    if not box:
        return ""
    r1, c1, r2, c2 = box
    return f"{model.well_id(r1, c1)}:{model.well_id(r2, c2)}"


# --------------------------------------------------------------------------- #
# open / save
# --------------------------------------------------------------------------- #
@callback(
    Output("store-plate", "data", allow_duplicate=True),
    Output("store-active", "data", allow_duplicate=True),
    Output("plate-size", "value", allow_duplicate=True),
    Output("msg", "children", allow_duplicate=True),
    Output("store-path", "data"),
    Input("open-btn", "n_clicks"),
    Input("upload", "contents"),
    State("store-path", "data"),
    prevent_initial_call=True,
)
def open_map(_open_clicks, upload, current_path):
    """Open a workbook, by native dialog or by drop.

    Kept out of `mutate` because only this one knows where the map came from,
    and that is what Save needs. A dropped file has no path - the browser will
    not say where it was - so it opens fine and then saves like a new map.
    """
    trig = callback_context.triggered_id
    if trig == "open-btn":
        if not callback_context.triggered[0]["value"]:
            raise PreventUpdate
        chosen = dialogs.ask_open_path(initial_dir=_folder_of(current_path))
        if chosen is None:
            raise PreventUpdate                   # cancelled: change nothing
        try:
            state = read_xlsx(chosen)
        except Exception as exc:
            return (dash.no_update, dash.no_update, dash.no_update,
                    f"Could not read {chosen.name}: {exc}", dash.no_update)
        path = str(chosen)
        opened = chosen.name
    else:
        if not upload:
            raise PreventUpdate
        try:
            payload = base64.b64decode(upload.split(",", 1)[1])
            state = read_xlsx(io.BytesIO(payload))
        except Exception as exc:                  # bad file -> keep what we have
            return (dash.no_update, dash.no_update, dash.no_update,
                    f"Could not read that file: {exc}", dash.no_update)
        # a dropped file is bytes with a name, never a location
        path, opened = None, "the dropped file"

    first = model.groups(state)
    return (state, {"group": first[0] if first else None, "name": None,
                    "new_map": True},            # tells fill_form to start blank
            state["rows"] * state["cols"], f"Opened {opened}.", path)


@callback(Output("store-path", "data", allow_duplicate=True),
          Input("example-btn", "n_clicks"),
          Input("new-btn", "n_clicks"),
          prevent_initial_call=True)
def forget_path(_example, _new):
    """Both of these replace the map, so Save must stop pointing at the old file.

    Without this, starting a new map and pressing Save would silently overwrite
    the workbook that happened to be open before it.
    """
    return None


@callback(
    Output("download", "data"),
    Output("msg", "children", allow_duplicate=True),
    Output("store-path", "data", allow_duplicate=True),
    Input("save-btn", "n_clicks"),
    Input("save-as-btn", "n_clicks"),
    State("store-plate", "data"),
    State("store-path", "data"),
    prevent_initial_call=True,
)
def save(_save, _save_as, state, path):
    """Save in place if we know where; otherwise ask, however we can ask.

    Three routes, in order of what the situation allows:
      * Save with a known path      -> write it, no dialog at all
      * anything else, run locally  -> a native Save-as dialog, then write it
      * anything else, served       -> hand the browser a download to place
    """
    trig = callback_context.triggered_id
    if not callback_context.triggered[0]["value"]:
        raise PreventUpdate

    if trig == "save-btn" and path:
        return _write(state, Path(path))

    if NATIVE_DIALOGS:
        chosen = dialogs.ask_save_path(
            default_filename() if path is None else Path(path).name,
            initial_dir=_folder_of(path))
        if chosen is None:
            return dash.no_update, "Save cancelled.", dash.no_update
        return _write(state, chosen)

    # no way to reach the filesystem from here: let the browser place the file
    name = default_filename() if path is None else Path(path).name
    return (dcc.send_bytes(lambda buf: write_xlsx(state, buf), name),
            f"Downloaded {name}.", dash.no_update)


def _write(state: Dict[str, Any], path: Path):
    """Write the workbook, and report the failure rather than swallowing it."""
    try:
        write_xlsx(state, path)
    except OSError as exc:
        return dash.no_update, f"Could not save to {path}: {exc}", dash.no_update
    return dash.no_update, f"Saved to {path}.", str(path)


def _folder_of(path: Optional[str]) -> Optional[str]:
    """Where a dialog should start: beside the current file, else the cwd."""
    if not path:
        return None
    folder = Path(path).expanduser().parent
    return str(folder) if folder.is_dir() else None


@callback(Output("file-path", "children"), Input("store-path", "data"))
def show_path(path):
    """Say which file Save will overwrite - or that Save will have to ask."""
    if not path:
        return html.Span("New map — Save will ask where to put it",
                         style={"fontStyle": "italic"})
    return html.Span(Path(path).name, title=path,
                     style={"fontWeight": 600, "color": "#3a3a37"})


def create_app(hyperformula_url: str = HYPERFORMULA_CDN, **kwargs) -> Dash:
    """A ready-to-serve Dash app. Extra kwargs go through to Dash().

    HyperFormula (the formula engine) comes from `hyperformula_url` unless a
    copy is vendored in the package's assets folder, which Dash serves itself.
    Pass hyperformula_url=None to run without formula support.
    """
    kwargs.setdefault("title", "Plate map editor")
    kwargs.setdefault("assets_folder", str(ASSETS))
    if hyperformula_url and not VENDORED_HYPERFORMULA.exists():
        kwargs.setdefault("external_scripts", [hyperformula_url])
    app = Dash(__name__, **kwargs)
    app.index_string = INDEX_TEMPLATE.replace("/*PALETTE_CSS*/", model.color_css())
    app.layout = layout
    return app


def main(argv=None, app: Dash = None) -> None:
    """`python app.py` and the `plate-map-editor` console script land here."""
    parser = argparse.ArgumentParser(description="Launch the plate map editor.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8050)
    parser.add_argument("--debug", action="store_true", help="Dash dev tools + reload")
    parser.add_argument("--no-native-dialogs", action="store_true",
                        help="always save by browser download, never a file dialog")
    args = parser.parse_args(argv)

    # A launch from the command line means the server and the user share a
    # machine, so a file dialog opens where the user can see it. Set before the
    # layout is built, since the layout decides which Open control to show.
    global NATIVE_DIALOGS
    NATIVE_DIALOGS = not args.no_native_dialogs and dialogs.available()

    (app or create_app()).run(host=args.host, port=args.port, debug=args.debug)
