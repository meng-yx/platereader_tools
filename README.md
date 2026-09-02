# Plate map editor

An Excel-like editor for microplate maps, built on [Dash](https://dash.plotly.com/)
and [Handsontable](https://handsontable.com/). Lay out what is in every well of a
6- to 384-well plate, colour-coded by component and shaded by concentration, then
save it to a `.xlsx` that is readable by both a human and a script.

![The editor with the example map loaded](docs/screenshot.png)

## Install and run

```bash
conda env create -f environment.yml
conda activate plate-map-editor
python app.py                 # http://127.0.0.1:8050
```

`app.py` puts `src/` on the path itself, so no install step is needed. To use the
package from elsewhere, `pip install -e .` gives you the `plate-map-editor`
command and the importable library. `python app.py --help` lists `--host`,
`--port` and `--debug`; deployments can serve `app:server` with gunicorn.

The editor opens on an **empty 384-well plate**. *Load example map* fills in a
96-well example (a carbon-source gradient and an antibiotic titration) to poke at.

### Opening and saving

Run locally, the editor uses **native file dialogs**, because a browser will not
tell a page where a file came from and will not let it write back there. That
gives the two buttons their ordinary meanings:

| button | what it does |
|---|---|
| **Open** | a file dialog; the editor remembers where the map came from |
| **Save** | writes straight back to that file, no dialog — unless the map has never been on disk, in which case it asks |
| **Save as** | always asks, offering `platemap_YYMMDD.xlsx` for a new map |
| **New** | an empty plate, at the size you are already working in |

The card shows which file *Save* will overwrite, or says the map is new. *New*
and *Load example map* both forget the file, so *Save* cannot overwrite a map you
had open — but neither asks for confirmation, so an unsaved map is gone.

Served to someone else's browser — `gunicorn app:server`, or `--no-native-dialogs`
— there is no filesystem to reach, so both buttons fall back to a normal browser
download and *Open* becomes a file upload you can also drag onto. A dialog is
never opened on a shared server, where it would appear on the server's desktop
rather than the user's.

## The model

A **component** has a group, a name, a unit and a stock concentration. Components
are grouped into **layers** — one layer per component group — and the grid shows
one layer at a time:

- a well holds **at most one component per group**, plus that component's
  concentration in the well — and, if you typed one, the formula behind it;
- one **treatment** label per well sits outside the groups entirely, covering the
  whole plate;
- **hue** says which component is in the well, **tint** says how much: white at 0,
  full colour at the largest value that component reaches anywhere on the plate;
- a well assigned to a component but with no value yet gets a **coloured
  underline** rather than a blank cell, so an assignment is never invisible.

`stock` is the concentration of the source reagent, not of any well. It is never
written into the plate; it rides along in the workbook so downstream code can work
out dilution factors and transfer volumes. It can have its own unit (a 50 mg/mL
stock feeding µg/mL wells).

### Editing

Two views of the same layer, toggled above the grid:

| view | cells | what you edit |
|---|---|---|
| **concentration** | numbers or formulas | the amount in each well |
| **component** | dropdowns | which component occupies each well |
| **treatment** | free text | a plate-wide label per well (see below) |

The grid behaves like a spreadsheet: click and type to overwrite, drag the fill
handle, select a range, copy/paste to and from Excel, <kbd>Delete</kbd> to blank,
<kbd>Ctrl/Cmd+Z</kbd> to undo a cell edit.

**Concentration cells take Excel formulas, written in plate wells.** `=A11/2` is
half of the well in **row A, column 11** — the well the plate calls A11, not the
spreadsheet cell of that name. (A1 notation is transposed relative to a plate:
`A11` would otherwise mean column A, row 11. References are translated on their
way to the formula engine and back, so what you type and what you see when you
reopen a cell are both plate wells.)

Type `=A11/2` and the cell shows the computed number; drag its fill handle across
a row and the references move with it, so a two-fold serial dilution is one
formula and one drag. Ranges and functions work too (`=SUM(A1:A12)` sums row A,
`=AVERAGE(B1:B3)*0.5`), edits to a precedent recalculate everything that depends
on it, and a broken formula shows the usual `#DIV/0!` / `#REF!` in the cell. Formulas are saved with the map and are still
live when it is reopened. The example map's antibiotic layer is built this way -
change well A1 and the whole row re-dilutes.

Formulas are evaluated in the browser by
[HyperFormula](https://hyperformula.handsontable.com/), loaded from a CDN at
runtime. Without a network the app still works; only formulas are unavailable.
To go offline, drop `hyperformula.full.min.js` into
`src/plate_map_editor/assets/` (see the note there) or pass your own URL to
`create_app(hyperformula_url=...)`.

- Typing a number into an **empty** well assigns it to whichever component is
  selected in the sidebar; typing into an assigned well only changes the value.
- **Fill with selected component** applies the sidebar's component to the selected
  range, using the number in the *Selection* box (leave it blank to assign the
  component and leave the values empty).
- **Clear wells** empties a range completely. <kbd>Delete</kbd> only clears the
  number and keeps the assignment — that is what lets undo put the values back on
  the right component.

The grid fills the width of its card, and columns stretch to use any spare room
(a 96-well plate of numbers needs no scrolling at all). **Drag the corner of the
grid to resize it** — useful for a 384-well plate or long treatment labels. The
size you set is kept as you edit and switch views; changing plate size refits the
height.

### Editing a component

Clicking a component in the sidebar fills the **Add / edit component** form with
its stored values. *Update* rewrites it; *Add* makes a new one from whatever is
in the form. *Update* is greyed out until a component is selected — clicking a
*group* heading does not count, as there is nothing to edit.

A component is referred to by name inside its group, so an edit is not just a
row in a list:

- **renaming** rewrites every well that names it, keeping concentrations and
  formulas;
- **changing its group** moves those wells into the other group's layer. A well
  that already holds a component of that group cannot take a second one, so it
  is given up — and the number of wells lost is reported rather than silently
  dropped;
- the **colour stays**, because it is the same reagent under a new name.

Renaming onto a component that already exists is refused.

### Treatment

The third view is a layer of its own: **one free-text label per well, across the
whole plate**, belonging to no component group. Use it for whatever the plate is
actually testing — `aerobic` / `anaerobic`, `heat shock 42C`, `DMSO 1%`, a
timepoint, a strain. Type into any well, or select a block and use **Label
wells**. It works on a plate with no components at all, and switching component
group never changes it.

![The treatment view](docs/treatment.png)

Each distinct label takes its own **pale** colour, drawn from the same eight hues
in a deliberately different order, so a treatment map never reads like a
component map at a glance. A label keeps its colour as the plate fills in, and
releases it when its last well is cleared. The label is written in every cell, so
the colour is a background behind readable text rather than the only cue.

### Colours

Components draw from a fixed eight-slot categorical palette, handed out **across
the whole map** rather than per group, so two different reagents never share a
colour. The first five slots clear colour-blind and normal-vision separation
checks for any pair on screen at once; beyond five, the printed numbers, the
component view and the legend carry the identity. With more than eight components
the palette reuses its least-used slot.

## File format

One workbook, six kinds of sheet. The group sheets are the source of truth on
read; everything else is either metadata or generated.

| sheet | contents |
|---|---|
| `meta` | key/value: format, version (**2**), plate size, timestamp |
| `components` | `group \| component \| unit \| stock_concentration \| stock_unit \| hue \| color` |
| `groups` | group → worksheet name (group names may contain characters Excel forbids in sheet names) |
| `treatment` | the plate-wide label grid, plus a `label \| slot \| color` table pinning each label to its colour |
| one per group | plate-shaped blocks: `concentration`, `component`, and `formula` when the layer has any |
| `wells_long` | generated tidy view, one row per filled well — **ignored on read** |

The `treatment` sheet is written only when the plate has labels on it, and a well
that carries only a treatment still gets a row in `wells_long`.

A group sheet reads like a plate, and the concentration block is tinted exactly as
it is on screen:

```
group | Antibiotic
units | Kanamycin: ug/mL, Ampicillin: ug/mL

block | concentration
      |    1      2      3     4     5     6     7
    A |    0   6.25   12.5    25    50   100     0
    B |    0   6.25   12.5    25    50   100     0
    ...
block | component
      |         1          2   ...          7
    A | Kanamycin  Kanamycin   ...  Ampicillin

block | formula          text as typed in the editor
      |    1       2       3   ...
    A |         =A1/2   =B1/2  ...
```

The `concentration` block always holds computed numbers, and the `formula` block
is written as text in plate wells, never as live Excel formulas — this block's
`A1` is neither the sheet's `A1` nor the same axis order. A reader that ignores
the formula block still gets the right values. Version 1 files, which stored
formulas in spreadsheet cells, are translated when they are opened.

Two things make it survive hand-editing: blocks are found by scanning column A for
`block` rather than by fixed row numbers, so notes can be added above them; and the
`components` sheet is read by **header name**, so its columns can be reordered or
extended. Row labels are validated on read and a mismatch is an error, not a silent
shift. A component named in a group sheet but missing from `components` is adopted
with a fresh colour. `examples/plate_map_example.xlsx` is a complete example.

## Using it as a library

`plate_map_editor.model` and `.xlsx` do not import Dash, so analysis code can read
a map without the web stack:

```python
import pandas as pd
from plate_map_editor import read_xlsx, to_long

plate = read_xlsx("examples/plate_map_example.xlsx")
wells = pd.DataFrame(to_long(plate))

# every row carries its stock, so dilutions need no join
wells["dilution_factor"] = wells["stock_concentration"] / wells["concentration"]
```

(pandas is not a dependency of this package — install it in your analysis
environment.) `to_long` gives `well, row, col, group, treatment, component, concentration,
unit, formula, stock_concentration, stock_unit`. `write_xlsx(state, path)` takes a path or a
file-like object; `new_state(n_wells)` starts an empty map.

## Layout

```
app.py                       launcher and WSGI entry point
src/plate_map_editor/
    model.py                 schema, palette, colour rules   (no Dash)
    xlsx.py                  reader and writer               (no Dash)
    app.py                   the Dash application
    example.py               the "Load example map" data
examples/                    a workbook in the format
```

## Known limits

- Undo covers **cell edits only**. Fills, *Clear wells*, adding or deleting a
  component and opening a file are not undoable — Handsontable owns the undo stack
  and the wrapper cannot turn it off in favour of a Python-side history.
- State lives in the browser tab. There is no server-side persistence beyond
  saving and opening a workbook, and no multi-user editing.
- A map opened by **dragging** a file onto *Open* has no path — browsers do not
  reveal one — so *Save* has to ask where to put it. Use the *Open* dialog if you
  want *Save* to write back in place.
- Shrinking the plate size drops wells outside the new geometry.
- Formulas live in the concentration view and reference cells of the layer on
  screen; there is no cross-group or cross-plate reference. The formula engine is
  attached to the whole grid, so a treatment label that starts with `=` is
  evaluated like a formula; the label stored is the text you typed.
- Treatment colours cycle after eight distinct labels.

## Tests

```bash
pip install -e '.[dev]'
pytest
```

The suite covers the three things most likely to break quietly: that the
workbook survives a round trip and still loads after being hand-edited (columns
reordered, notes inserted above a block); that the Spark reader ignores what is
not data; and that the editor actually starts and serves its page. It builds its
own fixtures, so it needs nothing in `data/`.

CI runs it on Python 3.10–3.13, installs a built wheel into a clean environment
to check the console script and the served page, and builds `environment.yml`
to check the documented conda install — see
[`.github/workflows/ci.yml`](.github/workflows/ci.yml).

## Licence

This project is MIT licensed — see [LICENSE](LICENSE).

It renders the grid with Handsontable, which is **not** MIT: the app runs under
Handsontable's free `non-commercial-and-evaluation` key. Academic and other
non-commercial use is covered; a commercial deployment needs a licence purchased
from [handsontable.com](https://handsontable.com/pricing). The key is set in
`src/plate_map_editor/app.py`.

The formula engine, HyperFormula, is GPLv3 (or commercial); Handsontable drives
it under its own internal-use provision. It is loaded from a CDN at runtime and
no copy is distributed with this repository — check the licence before vendoring
one into `src/plate_map_editor/assets/`.
