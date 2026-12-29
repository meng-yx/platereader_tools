# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

Tooling for Tecan Spark plate-reader work. Three parts that share the well as
their unit:

- `src/plate_map_editor/` — a Dash + Handsontable editor for 96/384-well plate
  maps, and the `.xlsx` reader/writer for them.
- `src/tecan_spark/` — reads Spark exports into DataFrames, joins them to a
  plate map, and computes/plots the assay's ratios.
- `data/` and `notebooks/` — raw Spark exports (`data/Nluc_assays/...`, one
  workbook per read) and the analysis that consumes them, alongside the plate
  maps those runs were laid out with.

The directory is not a git repository.

## Commands

```bash
conda env create -f environment.yml     # pinned; dash + dash-handsontable via pip
conda activate plate-map-editor
python app.py                           # http://127.0.0.1:8050  (--host --port --debug)

pip install -e .                        # optional: `plate-map-editor` script + importable lib
pip install -e '.[analysis]'            # adds pandas + matplotlib, which tecan_spark needs
gunicorn app:server                     # deployment; app.py doubles as the WSGI entry point
```

`app.py` prepends `src/` to `sys.path`, so no install is needed to run it; the
notebooks find the repo root and do the same.

The pinned `environment.yml` does **not** carry pandas or matplotlib — it is the
editor's environment. Notebook work needs the `analysis` extra (or any env that
has both); `src/tecan_spark/` is verified against pandas 2.0 and 3.0.

One distribution ships **both** packages, but only the editor's dependencies are
required: a bare `pip install .` gives a working editor and a `tecan_spark` that
cannot import. That is deliberate — `tecan_spark/__init__.py` raises a
`ModuleNotFoundError` naming the `[analysis]` extra, and CI asserts that message,
so do not "fix" it by moving pandas into the core dependencies.

```bash
pip install -e '.[dev]'                 # analysis stack + pytest
pytest                                  # the whole suite, ~10 s
pytest tests/test_spark_reader.py -v    # one file
pytest -k "overlay or palette"          # one behaviour
pytest -m "not slow" -q                 # skip the test that boots a real server
```

There is no linter config. `pytest.ini` sets `pythonpath = src`, so the suite
runs against a plain checkout as well as an installed package — which is what
lets CI test both.

**Test fixtures build their own data.** `data/` is gitignored, so nothing under
`tests/` may read it: `tests/conftest.py` writes a synthetic Spark export (with a
pasted ratio column outside `Part of Plate`, a hand-made `<>` sheet, and a
duplicate re-export) and a matching plate map. Adding a test that reads
`data/` will pass locally and fail in CI.

CI is `.github/workflows/ci.yml` — three jobs: `test` (pytest on Python
3.10–3.13), `install` (build a wheel, install it into a clean venv outside the
checkout, run the console script, and curl the served page), and `conda` (build
`environment.yml` and round-trip the example map). `release.yml` builds and
attaches artifacts on a `v*` tag.

## Architecture

### The Dash-free core

`model.py` and `xlsx.py` must never import Dash — analysis code reads a plate
map without the web stack. `__init__.py` enforces this at the seam: `create_app`,
`main` and `example_state` are served through a module-level `__getattr__` so
`import plate_map_editor` stays cheap. Anything new that touches the format goes
in those two modules; anything that touches the UI goes in `app.py`.

### State

One plain JSON-able dict, documented at the top of [model.py](src/plate_map_editor/model.py),
living in a `dcc.Store` in the browser tab (no server-side persistence). Its
shape is the load-bearing part:

- One **layer per component group**, each with three parallel `rows × cols`
  grids: `conc` (computed numbers), `comp` (component names), `formula` (typed
  text). A well holds at most one component per group.
- `treatment` is a fourth grid outside the groups entirely — plate-wide free
  text, one label per well.
- `conc` **always holds the computed number**; `formula` remembers what was
  typed. Colours, `to_long` and the workbook read `conc` and never parse a
  formula.

After changing `components`, plate size, or any grid, call `sync_layers` (which
calls `sync_treatments`) — it creates/resizes layers, drops wells whose component
was deleted, and re-pins treatment colour slots.

### Callback flow (app.py)

Three callbacks and two stores, in a deliberate loop:

1. **`mutate`** — *every* mutation of the plate funnels through this one
   callback (grid edits, add/delete component, fill, clear, label, upload, plate
   size, example). It deep-copies the store rather than mutating in place, and
   writes `store-plate`.
2. **`render`** — `store-plate` / `store-active` / `view` in, the whole grid and
   sidebar out.
3. **`select`** — pattern-matching callback for the component/group buttons.

The browser pushes edits back via `set_props('store-grid', ...)` from JS hooks
compiled by `dash_handsontable` (`sync_js`, `before_change_js`, `begin_edit_js`,
`cells_js` — all Python functions returning JS source strings). Both
`getData()` (computed) and `getSourceData()` (typed) come back, because the
numbers drive the colours and the export while the text is what must go back in
for formulas to keep living.

**Saving is server-side, and deliberately gated.** `dialogs.py` opens a native
file dialog in a *subprocess* (macOS demands a GUI toolkit own its main thread).
`NATIVE_DIALOGS` defaults to False and only `main()` sets it, so `python app.py`
gets dialogs and `gunicorn app:server` does not — a dialog on a shared server
would open on the server's desktop. Do not flip the default. `store-path` holds
the workbook the map came from (None for a new map) and is the whole of what
separates *Save* from *Save as*; opening lives in `open_map`, not `mutate`,
because only it knows that path, and a drag-and-dropped file has none.

**Editing a component goes through `model.edit_component`, never by hand.** A
well names its component, so a rename must rewrite every such well and a group
change must move them to the other layer; mutating the component dict and
calling `sync_layers` empties those wells instead, because sync drops what a
group no longer knows. It returns the number of wells given up. In the UI,
`fill_form` is the sole writer of the five `f-*` fields *and* of the Update
button's `disabled`/`style`, so the two cannot disagree — do not add a second
writer to any of them.

Non-obvious invariants in that loop:

- **Never push `data` back into Handsontable after an ordinary edit.** That
  counts as `loadData` and wipes its undo stack. `same_grid()` compares what the
  client already shows against state and the render callback hands back
  `no_update` for `data` when they match.
- A grid push can arrive **before HyperFormula has recalculated**, so the value
  slot still holds the formula text. `mutate` treats that as "not computed yet",
  keeps the old number, and waits for the `afterFormulasValuesUpdate` hook.
- When the server replaces `data` (Fill, Clear, view or group switch), that hook
  fires *during* the swap and sees only formula text. `after_update_data_js`
  sends the settled numbers a second time (`recalc: true`) — without it, wells
  downstream of a Fill are **saved with stale concentrations** — and clears the
  undo stack, since undoing across the swap breaks HyperFormula.
- Pressing <kbd>Delete</kbd> clears `conc`/`formula` but **keeps** `comp`.
  Handsontable's undo only knows the numbers; wiping the assignment would make
  Ctrl+Z hand the wells to whichever component happens to be active.

### Plate wells vs. A1 notation

A1 is (column letter)(row number); a plate well is (row letter)(column number) —
transposed. Users type plate wells; HyperFormula evaluates spreadsheet cells.
`model.swap_refs()` does the translation and is its own inverse (`A11 ↔ K1`).
**It is mirrored in JavaScript as `SWAP_FN` in app.py — change both together**,
along with the v1→v2 migration in `read_xlsx` that leans on it.

### Colour

`PALETTE` is eight fixed hues; hue is handed out **globally across the whole
map** (`next_hue`), not per group, so two reagents never share a colour. The
first five clear colour-blind separation checks — beyond that the printed
number, the component view and the legend carry identity, so never make colour
the only cue. Treatments reuse the same hues in a different order
(`TREATMENT_HUE_ORDER`) at one pale strength.

`model.color_css()` pre-generates one CSS class per (hue, tint step) and it is
injected into `INDEX_TEMPLATE` at app creation. This is why the grid needs no
custom cell renderer — `cell_classes()` just hands Handsontable a class name per
cell, and Handsontable keeps its own numeric formatting, dropdowns and selection
highlight.

### File format (xlsx.py)

Format version **2** (v1 stored formulas in real A1 cells; `read_xlsx` migrates).
The group sheets are the source of truth on read; `wells_long` is generated and
**ignored on read**. Design constraints to preserve when editing:

- Blocks are located by scanning column A for `block`, never by fixed row
  numbers, so notes can be added above them.
- The `components` sheet is read by **header name**, so columns may be reordered
  or extended.
- Row labels are validated on read — a mismatch raises, it never silently
  shifts.
- A component named in a group sheet but absent from `components` is adopted
  with a fresh hue.
- Group → sheet-name mapping lives in the `groups` sheet, because group names
  may contain characters Excel forbids in sheet names.

## tecan_spark

`reader.py` parses Spark exports; `platemap.py` bridges to `plate_map_editor`;
`ratios.py` and `plots.py` are the analysis layer. `import tecan_spark` does not
pull in matplotlib — `plots` is served through a module-level `__getattr__`, the
same trick `plate_map_editor` uses for Dash.

Four things about real Spark exports drive the reader, and all four are load
bearing:

- **`Part of Plate` is the mask.** The grid is always written full-width (1..24)
  with unmeasured wells blank — which is exactly where people paste their own
  ratio columns (`Luciferase_read2.xlsx` has some). Reading the grid without
  honouring the area picks those up as data.
- **A workbook holds several measurements**, and later files re-export earlier
  reads (`Luciferase_read4.xlsx`'s first sheet *is* read 3). `read_spark_frame`
  takes an explicit `{name: (file, sheet)}` mapping for this reason;
  `drop_duplicate_reads` collapses reads sharing a start time and area.
- **Hand-made sheets are skipped.** A worksheet only counts as a result sheet if
  Spark metadata (`Mode`/`Part of Plate`) appears above its `<>` grid.
- **`Counts / s` is already normalised**, so two integration times are directly
  comparable — a difference between them is decay or drift, not scaling.

`plate_map_frame` pivots the map's component groups into columns
(`Bait`, `Bait_conc`, `Lysate`, ...) so one well is one row; `merge_reads` joins
that onto a read frame on `well`. Both packages produce well ids the same way
(`plate_map_editor.well_id`), which is what makes the join work.

`fits.py` fits dose–responses. What it returns is an **EC₅₀, not a K_d**, and the
docstrings say so at length because the difference is easy to elide in a report:
the assay controls neither protein concentration nor equilibrium, and a glue's
ternary complex has two dissociation constants that one titration cannot
separate. `HillFit.bounded` flags a midpoint at or below the lowest dose — the
Cpd8 titration is one — so a fit cannot quietly claim precision it does not have.
`fix_bottom=1.0` is legitimate for a signal/background curve because the ratio is
1 at zero dose by construction.

### Colour is semantic, not decorative

`plots.py` encodes the biology: **hue = one bait+neosubstrate pair, lightness =
the drug** (dark treated, light untreated). `condition_palette(pairs)` takes a
**pair → compound** mapping and builds the whole key at once, so labels name the
compound: a legend reads `C-Nluc-CDO1 + Cpd8`, never `... + drug`. Build the
palette once over *every* pair in the dataset and pass it to every panel,
otherwise a pair changes colour between figures and the scheme is pointless.

Five keys per pair: the bare name (its hue), the two full labels
`"<name> + <compound>"` / `"<name>, no drug"`, and the same two as
`(name, arm)` **tuples**. `_pick` resolves a series colour by trying the
`(x, hue)` tuple, then the hue alone, then the x alone — which is what lets one
dict serve a panel whose series are full pair-and-arm labels, one that puts the
pair on x and the bare arm (`"+ Cpd8"`) in the legend, and one whose lines are
pairs. An unresolved series goes grey (`UNKNOWN`) rather than silently borrowing
a neighbour's colour.

Derive labels with `treated()` / `untreated()` / `arm()` rather than formatting
them by hand — that is what keeps a legend from naming a compound the palette
was not built for.

Two consequences worth knowing before editing a panel:

- When colours vary *within* a hue level (x carries the pair, hue carries the
  arm), matplotlib's automatic legend would show one arbitrary series' colour.
  Pass `legend_shades="<compound>"` for a legend of the encoding instead.
- A panel with only one pair has no ±drug contrast to spend lightness on, so
  `ramp(colour, n)` ramps that pair's hue over whatever the panel does vary
  (lysate concentration in §3, integration time in §6). Hue still means the pair.

`legend_title=""` is honoured as blank — do not reintroduce `legend_title or hue`,
which treats an empty string as "unset" and falls back to the column name.

## Licensing constraints

The repo is MIT, but the grid is not. Handsontable runs under the free
`non-commercial-and-evaluation` key set in `app.py`; a commercial deployment
needs a purchased key. HyperFormula is GPLv3 and is loaded from a CDN at
runtime — do not vendor a copy into `src/plate_map_editor/assets/` (see the
README there) without checking that.
