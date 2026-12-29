# plate_map_editor

An Excel-like editor for microplate maps, built on [Dash](https://dash.plotly.com/)
and [Handsontable](https://handsontable.com/), plus the reader/writer for the
`.xlsx` it saves. Lay out what is in every well of a 6- to 384-well plate,
colour-coded by component and shaded by concentration, and save a workbook that is
readable by both a human and a script.

The [repo README](../../README.md) covers using the editor. This file is about
the code.

```python
from plate_map_editor import read_xlsx, to_long     # analysis: no Dash imported
plate = read_xlsx("examples/plate_map_example.xlsx")
rows = to_long(plate)          # one dict per filled well

from plate_map_editor import create_app             # the editor itself
create_app().run()
```

## The four files

| file | holds | imports Dash? |
|---|---|---|
| `model.py` | the state schema, colour rules, formula reference translation | no |
| `xlsx.py` | the workbook reader and writer | no |
| `app.py` | the Dash application — layout, callbacks, the JS sent to the browser | yes |
| `example.py` | the data behind *Load example map* | no |
| `dialogs.py` | native Open/Save dialogs, run in the server process | no |

**`model.py` and `xlsx.py` must never import Dash.** That is the point of the
split: analysis code reads a plate map without the web stack, which is what
[`tecan_spark`](../tecan_spark/) relies on. `__init__.py` enforces it at the seam
— `create_app`, `main` and `example_state` are served through a module-level
`__getattr__` so `import plate_map_editor` stays cheap. Anything new that touches
the format goes in those two modules; anything that touches the UI goes in
`app.py`.

## model.py — the state

One plain JSON-able dict, living in a `dcc.Store` in the browser tab (there is no
server-side persistence). Its shape is the load-bearing part:

- One **layer per component group**, each with three parallel `rows × cols` grids:
  `conc` (computed numbers), `comp` (component names), `formula` (typed text). A
  well holds at most one component per group.
- `treatment` is a fourth grid outside the groups entirely — plate-wide free text,
  one label per well.
- `conc` **always holds the computed number**; `formula` only remembers what was
  typed. Colours, `to_long` and the workbook read `conc` and never parse a formula.
- `stock` is the concentration of the source reagent, not of any well. It rides
  along so downstream code can work out dilution factors and transfer volumes.

After changing `components`, the plate size, or any grid, call `sync_layers`
(which calls `sync_treatments`): it creates and resizes layers, drops wells whose
component was deleted, and re-pins treatment colour slots.

**Colour.** `PALETTE` is eight fixed hues, handed out **globally across the whole
map** (`next_hue`), not per group, so two reagents never share a colour. The first
five clear colour-blind separation checks; past that the printed number, the
component view and the legend carry identity, so never make colour the only cue.
`color_css()` pre-generates one CSS class per (hue, tint step), which is why the
grid needs no custom cell renderer — `cell_classes()` hands Handsontable a class
name per cell and Handsontable keeps its own numeric formatting, dropdowns and
selection highlight.

**Plate wells vs A1 notation.** A1 is (column letter)(row number); a plate well is
(row letter)(column number) — transposed. Users type plate wells; HyperFormula
evaluates spreadsheet cells. `swap_refs()` translates and is its own inverse
(`A11 ↔ K1`). **It is mirrored in JavaScript as `SWAP_FN` in `app.py` — change
both together**, along with the v1→v2 migration in `read_xlsx` that leans on it.

## xlsx.py — the file format

Format version **2** (v1 stored formulas in real A1 cells; `read_xlsx` migrates).
One workbook, six kinds of sheet: `meta`, `components`, `groups`, `treatment`, one
sheet per component group, and a generated `wells_long`. The group sheets are the
source of truth on read; `wells_long` is **ignored on read**.

Design constraints to preserve, all of which exist so a hand-edited file still
loads:

- Blocks are located by scanning column A for `block`, never by fixed row numbers,
  so notes can be added above them.
- The `components` sheet is read by **header name**, so its columns may be
  reordered or extended.
- Row labels are validated on read — a mismatch raises rather than silently
  shifting the plate.
- A component named in a group sheet but absent from `components` is adopted with
  a fresh hue.
- Group → sheet-name mapping lives in the `groups` sheet, because group names may
  contain characters Excel forbids in a sheet name.

Round-trip check after touching this file:

```bash
python -c "
from plate_map_editor import read_xlsx, write_xlsx, to_long
s = read_xlsx('examples/plate_map_example.xlsx'); write_xlsx(s, '/tmp/rt.xlsx')
assert to_long(read_xlsx('/tmp/rt.xlsx')) == to_long(s)"
```

## app.py — the application

Three callbacks and two stores, in a deliberate loop:

1. **`mutate`** — *every* mutation of the plate funnels through this one callback
   (grid edits, add/delete component, fill, clear, label, upload, plate size,
   example). It deep-copies the store rather than mutating in place.
2. **`render`** — `store-plate` / `store-active` / `view` in, the whole grid and
   sidebar out.
3. **`select`** — pattern-matching callback for the component and group buttons.

The browser pushes edits back via `set_props('store-grid', ...)` from JS hooks
that `dash_handsontable` compiles. Both `getData()` (computed) and
`getSourceData()` (typed) come back: the numbers drive colours and the export, the
text is what must go back in for formulas to keep living. The JS is built by
Python functions returning source strings (`sync_js`, `before_change_js`,
`begin_edit_js`, `cells_js`).

Four invariants in that loop that are easy to break:

- **Never push `data` back into Handsontable after an ordinary edit** — it counts
  as `loadData` and wipes the undo stack. `same_grid()` compares what the client
  already shows against state, and `render` returns `no_update` for `data` when
  they match.
- A grid push can arrive **before HyperFormula has recalculated**, so the value
  slot may still hold formula text. `mutate` reads that as "not computed yet",
  keeps the old number, and waits for the `afterFormulasValuesUpdate` hook.
- When the server *does* replace `data` (Fill, Clear, another view or group),
  that hook fires **during** the swap and only ever sees formula text.
  `after_update_data_js` therefore sends the grid a second time once it has
  settled, flagged `recalc`; without it the wells downstream of a Fill are saved
  with their old concentrations. It also drops the undo stack, because undoing
  across the swap breaks the formula engine.
- <kbd>Delete</kbd> clears `conc` and `formula` but **keeps** `comp`. Handsontable's
  undo only knows the numbers; wiping the assignment would make Ctrl+Z hand the
  wells to whichever component happens to be active.

## Editing a component

`model.edit_component` exists because the plate refers to a component by *name
inside a group*: a rename has to rewrite every well that names it, and a change
of group has to move those wells into the other group's layer. Editing the
component dict and then calling `sync_layers` silently empties the wells, since
sync drops anything a group no longer knows — so go through `edit_component`,
which returns the number of wells it had to give up (nonzero only when a move
lands on a well already holding a component of the target group).

In the UI, `fill_form` is the only writer of the five form fields, and it follows
`store-active`. A new or opened map blanks it (`active` is None, or carries
`new_map`), so one map's stock never follows into the next. It also owns the Update button's `disabled` and `style`, so the
button and the form can never disagree about whether something is selected.
`disabled` is what blocks the click; the style only says so.

## Saving, and why it needs a subprocess

A browser hands a page the *bytes* of an uploaded file and its bare name, never
its location, and a download lands wherever the browser puts downloads. Both are
right for a web app and wrong for a local editor, where "save the file I opened"
is the ordinary thing to want.

So when the server is the user's own machine, `dialogs.py` opens a real file
dialog **server-side** and the app learns a genuine path. Two consequences:

- **Tk runs in a subprocess.** On macOS a GUI toolkit must own its process's main
  thread, and a Dash callback never does. The subprocess also contains a toolkit
  that fails to start.
- **It is off by default.** `NATIVE_DIALOGS` in `app.py` is False, and only
  `main()` turns it on — so `python app.py` gets dialogs while `gunicorn
  app:server`, which imports `create_app()` and never calls `main()`, does not. A
  dialog on a shared deployment would open on the *server's* desktop.

Every entry point in `dialogs.py` returns None rather than raising — no toolkit,
no display, or Cancel — so the callbacks fall back to a browser download.

`store-path` holds the workbook the map came from, or None for a map that has
never been on disk; that is the whole of what separates *Save* from *Save as*.
Opening is handled by `open_map` rather than `mutate` because only it knows where
the map came from, and a dropped file sets the path to None.

## Licensing

The repo is MIT, the grid is not. Handsontable runs under the free
`non-commercial-and-evaluation` key set in `app.py`; a commercial deployment needs
a purchased key. HyperFormula is GPLv3 and is loaded from a CDN at runtime — see
[`assets/README.md`](assets/README.md) before vendoring a copy.
