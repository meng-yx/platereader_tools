# platereader_tools

Two halves of one workflow for microplate assays: **lay out the plate**, then
**read the plate reader's output back against that layout**.

| package | what it is |
|---|---|
| [`plate_map_editor`](src/plate_map_editor/) | a spreadsheet-like editor for 6- to 384-well plate maps, and the `.xlsx` format it saves — readable by both a human and a script |
| [`tecan_spark`](src/tecan_spark/) | reads Tecan Spark exports, joins them to a plate map so one well is one row, and computes and plots the ratios an assay is read out with |

The point of the pairing is that the plate map is written **once**, by the person
who pipetted the plate, and every later analysis reads the design from it instead
of re-deriving "column 4 was the 10 µM one" from memory.

## Install

```bash
conda env create -f environment.yml     # pinned: the editor's environment
conda activate plate-map-editor
python app.py                           # http://127.0.0.1:8050
```

`app.py` puts `src/` on the path itself, so the editor runs from a clone with no
install step. For the library and the console script:

```bash
pip install -e .                        # the editor and the file format
pip install -e '.[analysis]'            # adds pandas + matplotlib, which tecan_spark needs
pip install -e '.[dev]'                 # the above, plus pytest
```

Python 3.10+. The distribution is still called `plate-map-editor`, so that is the
name `pip` and the extras use.

`python app.py --help` lists `--host`, `--port`, `--debug` and
`--no-native-dialogs`; a deployment can serve `app:server` with gunicorn.

---

# The plate map editor

Lay out what is in every well, colour-coded by component and shaded by
concentration, then save a workbook a script can read.

![The editor with the example map loaded](docs/screenshot.png)

It opens on an **empty 384-well plate**. *Load example map* fills in the 96-well
example above — a carbon-source gradient and an antibiotic titration — to poke at.

## The model

A **component** has a group, a name, a unit and a stock concentration. Components
are grouped into **layers** — one layer per component group — and the grid shows
one layer at a time:

- a well holds **at most one component per group**, plus that component's
  concentration in the well, and the formula behind it if you typed one;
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

## Editing

Three views of the plate, toggled above the grid:

| view | cells | what you edit |
|---|---|---|
| **concentration** | numbers or formulas | the amount in each well |
| **component** | dropdowns | which component occupies each well |
| **treatment** | free text | a plate-wide label per well |

The grid behaves like a spreadsheet: click and type to overwrite, drag the fill
handle, select a range, copy/paste to and from Excel, <kbd>Delete</kbd> to blank,
<kbd>Ctrl/Cmd+Z</kbd> to undo a cell edit. Undo covers typing, not the buttons:
**Fill**, **Clear wells** and switching view or group start a fresh undo history.

**Concentration cells take Excel formulas, written in plate wells.** `=A11/2` is
half of the well in **row A, column 11** — the well the plate calls A11, not the
spreadsheet cell of that name. (A1 notation is transposed relative to a plate:
`A11` would otherwise mean column A, row 11. References are translated on their
way to the formula engine and back, so what you type and what you see when you
reopen a cell are both plate wells.)

Type `=A11/2` and the cell shows the computed number; drag its fill handle across
a row and the references move with it, so a two-fold serial dilution is one
formula and one drag. Ranges and functions work too (`=SUM(A1:A12)` sums row A,
`=AVERAGE(B1:B3)*0.5`), edits to a precedent recalculate everything downstream,
and a broken formula shows the usual `#DIV/0!` / `#REF!`. Formulas are saved with
the map and are still live when it is reopened — the example's antibiotic layer is
built this way, so changing well A1 re-dilutes the whole row.

Formulas are evaluated in the browser by
[HyperFormula](https://hyperformula.handsontable.com/), loaded from a CDN at
runtime. Without a network the app still works; only formulas are unavailable. To
go offline, drop `hyperformula.full.min.js` into
[`src/plate_map_editor/assets/`](src/plate_map_editor/assets/README.md) or pass
your own URL to `create_app(hyperformula_url=...)`.

- Typing a number into an **empty** well assigns it to whichever component is
  selected in the sidebar; typing into an assigned well only changes the value.
- **Fill with selected component** applies the sidebar's component to the selected
  range, using the number in the *Selection* box (leave it blank to assign the
  component and leave the values empty).
- **Clear wells** empties a range completely. <kbd>Delete</kbd> only clears the
  number and keeps the assignment — that is what lets undo put the values back on
  the right component.

The grid fills the width of its card and columns stretch to use spare room, so a
96-well plate of numbers needs no scrolling. **Drag the corner of the grid to
resize it** for a 384-well plate or long treatment labels; the size you set
survives editing and switching views.

## Components: adding and editing

Clicking a component in the sidebar fills the **Add / edit component** form with
its stored values. *Add* makes a new component from whatever is in the form;
*Update* rewrites the selected one. *Update* is greyed out until a component is
selected — clicking a *group* heading does not count, as there is nothing to edit.

A component is referred to by name inside its group, so an edit is not just a row
in a list:

- **renaming** rewrites every well that names it, keeping concentrations and
  formulas;
- **changing its group** moves those wells into the other group's layer. A well
  already holding a component of that group cannot take a second one, so it is
  given up — and the number of wells lost is reported rather than silently
  dropped;
- the **colour stays**, because it is the same reagent under a new name.

Renaming onto a component that already exists is refused.

## Treatment

The third view is a layer of its own: **one free-text label per well, across the
whole plate**, belonging to no component group. Use it for whatever the plate is
actually testing — `aerobic` / `anaerobic`, `heat shock 42C`, `DMSO 1%`, a
timepoint, a strain. Type into any well, or select a block and use **Label wells**.
It works on a plate with no components at all, and switching component group never
changes it.

![The treatment view](docs/treatment.png)

Treatment labels are also what [`tecan_spark`](#tecan_spark) uses to pull one
experimental block out of a plate that holds several — so they are worth filling
in even when the colour is not needed.

Each distinct label takes its own **pale** colour, drawn from the same eight hues
in a deliberately different order, so a treatment map never reads like a component
map at a glance. A label keeps its colour as the plate fills in and releases it
when its last well is cleared. The label is written in every cell, so the colour
is a background behind readable text rather than the only cue.

## Colours

Components draw from a fixed eight-slot categorical palette, handed out **across
the whole map** rather than per group, so two different reagents never share a
colour. The first five slots clear colour-blind and normal-vision separation
checks for any pair on screen at once; beyond five, the printed numbers, the
component view and the legend carry the identity. With more than eight components
the palette reuses its least-used slot.

## Opening and saving

Run locally, the editor uses **native file dialogs**, because a browser will not
tell a page where a file came from and will not let it write back there. That
gives the buttons their ordinary meanings:

| button | what it does |
|---|---|
| **Open** | a file dialog; the editor remembers where the map came from |
| **Save** | writes straight back to that file, no dialog — unless the map has never been on disk, in which case it asks |
| **Save as** | always asks, offering `platemap_YYMMDD.xlsx` |
| **New** | an empty plate, at the size you are already working in |

The File card shows which workbook *Save* will overwrite, or says the map is new.
*New* and *Load example map* both forget the file, so *Save* cannot overwrite a map
you had open — but neither asks for confirmation, so an unsaved map is gone.

Served to someone else's browser — `gunicorn app:server`, or `--no-native-dialogs`
— there is no filesystem to reach, so the buttons fall back to a browser download
and *Open* becomes an upload you can also drag onto. A dialog is never opened on a
shared server, where it would appear on the server's desktop rather than the
user's.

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
carrying only a treatment still gets a row in `wells_long`.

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
formulas in spreadsheet cells, are translated when opened.

Three things make it survive hand-editing: blocks are found by scanning column A
for `block` rather than by fixed row numbers, so notes can be added above them;
the `components` sheet is read by **header name**, so its columns can be reordered
or extended; and row labels are validated on read, so a mismatch is an error
rather than a silent shift. A component named in a group sheet but missing from
`components` is adopted with a fresh colour.
[`examples/plate_map_example.xlsx`](examples/plate_map_example.xlsx) is a complete
example.

---

# tecan_spark

Turns a pile of Spark exports and the plate map they belong to into one table
where **a well is a row**, described by everything the map knows about it.

```python
from tecan_spark import read_spark_frame, merge_reads, block, signal_to_background

reads = read_spark_frame({                      # name each read yourself
    "before": ("Luciferase_read3.xlsx", "Result sheet (1)"),
    "after":  ("Luciferase_read4.xlsx", "Result sheet (2)"),
})
wells = merge_reads(reads, "plate_map.xlsx")    # one row per well
```

```
read    well  row  col  value    treatment       Bait  Bait_conc  Lysate       Lysate_conc  Drug  Drug_conc
before  A1    A    1    162933   lysate titration VHL   0.5       N-Nluc-CDO1  100.0        NaN   NaN
before  A2    A    2    176764   lysate titration VHL   0.5       N-Nluc-CDO1  100.0        Cpd8  10.0
```

Needs pandas; plotting also needs matplotlib. `import tecan_spark` does **not**
pull in matplotlib — the `plots` submodule is served lazily — so a headless script
that only wants numbers never pays for it.

## Reading a Spark export

A Spark export is a workbook of `Result sheet (n)` worksheets, each a run of
`key | ... | value` metadata rows above a plate grid whose corner cell is `<>`.

- `read_spark(path)` → `SparkRead` objects, one per measurement block, each with
  its label, mode, plate area, integration time, temperature and start/end time.
- `read_spark_frame(sources)` → a long frame of every measured well.
- `read_summary(frame)` → one row per read: when, where, how bright.
- `drop_duplicate_reads(frame)` → collapse reads sharing a start time and area.

Four behaviours exist because of what real exports contain, and none of them are
optional niceties:

- **`Part of Plate` is enforced as a mask.** The grid is always written
  full-width (1..24) with unmeasured wells blank — which is exactly where people
  paste their own ratio columns. Reading the grid without honouring the area turns
  those into data.
- **Hand-made worksheets are skipped.** A sheet counts as a result sheet only if
  Spark metadata appears above its `<>` grid.
- **Reads are named explicitly**, because a later export routinely re-includes an
  earlier read. Two reads with the same start time and area are one measurement,
  not a replicate.
- **`Counts / s` is already normalised**, so two integration times are directly
  comparable; a difference between them is decay or drift, not scaling.

A saturated well (`OVER`) is kept out of the values and listed in
`SparkRead.overflow_wells` rather than silently becoming NaN.

## Joining the plate map

`plate_map_editor.to_long` gives one row per (well, component group), which is
right for a file format and wrong for analysis: a well is one observation
described by several groups at once. `plate_map_frame` pivots the groups into
columns — `Bait`, `Bait_conc`, `Lysate`, `Lysate_conc`, … — so a well is a single
row, and `merge_reads` joins that onto the reads on `well`, reporting any measured
well the map says nothing about.

`block(frame, "lysate titration")` then selects one experimental block by its
plate-map **treatment label**, or by an explicit well window when the label was
never filled in.

## The two ratios

Raw luminescence is not comparable between wells — it scales with how much lysate
and substrate landed there. Both normalisations are ratios of a well to a
*matched* well:

- **`signal_to_background(frame, background=, by=)`** — each well over the mean of
  its matched controls. `by` names the columns held constant between a treated
  well and its control; a group with no control gets NaN rather than borrowing
  another group's. Control wells get a ratio too, which is a free read on how
  noisy the control set is.
- **`fold_change(frame, before=, after=)`** — the same well after over before,
  when a read was taken on both sides of adding a compound. Cancels loading
  outright, at the cost of needing two reads.

`summarise(frame, by=, value=)` gives mean / sd / n / sem over any combination.

## Plotting

`tecan_spark.plots` draws the two things an assay is looked at as. A **level** is
bars (`raw_bars`), one per condition, with the individual wells on top so replicate
spread is never hidden. A **response** is a curve (`ratio_lines`), a line through
the means with every observation scattered on it. `heatmap` draws a factorial
crossing and `panels(n)` lays out a row of axes.

Colour is semantic rather than decorative: **one hue per bait+neosubstrate pair,
fixed for a whole analysis, and lightness for the drug** — dark treated, light
untreated. `condition_palette({"C-Nluc-CDO1": "Cpd8"})` builds the key once, and
`color_key` draws it as a figure worth showing at the top of an analysis.

Two traps the module is built to avoid: a bar that averages conditions which
genuinely differ grows an error bar reading as replicate noise (give the varying
factor its own `hue`, and pass a matched control as `overlay=` so it becomes a
tick rather than competing for bar width); and a legend whose colours vary within
a hue level shows one arbitrary series' colour, so pass `legend_shades` for a
legend of the encoding instead.

---

## Using the format from a script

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

`to_long` gives `well, row, col, group, treatment, component, concentration, unit,
formula, stock_concentration, stock_unit`. `write_xlsx(state, path)` takes a path
or a file-like object, `new_state(n_wells)` starts an empty map, and
`edit_component` rewrites one component and carries its wells with it.

## Layout

```
app.py                       launcher and WSGI entry point
src/plate_map_editor/
    model.py                 schema, palette, colour rules, component edits (no Dash)
    xlsx.py                  reader and writer                              (no Dash)
    app.py                   the Dash application
    dialogs.py               native Open/Save dialogs, run server-side
    example.py               the "Load example map" data
src/tecan_spark/
    reader.py                Spark .xlsx -> SparkRead / long frame
    platemap.py              the bridge to plate_map_editor, and the join
    ratios.py                signal/background and before/after
    plots.py                 bars, curves, heatmaps, and the colour system
examples/                    a workbook in the format
tests/                       the suite below
```

Each package has its own README with the details:
[`plate_map_editor`](src/plate_map_editor/README.md),
[`tecan_spark`](src/tecan_spark/README.md).

Raw plate-reader data lives in `data/`, which is **gitignored** — nothing in the
repo or the tests reads it, and the test fixtures build their own Spark exports and
plate maps.

## Tests

```bash
pip install -e '.[dev]'
pytest                       # the whole suite, ~7 s
pytest -m "not slow"         # skip the tests that boot a real server
```

The suite covers what is most likely to break quietly: that the workbook survives
a round trip and still loads after being hand-edited (columns reordered, notes
inserted above a block); that renaming or regrouping a component carries its wells;
that the Spark reader ignores what is not data; that saving writes where it says it
does; and that the editor actually starts and serves its page.

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs it on Python
3.10–3.13, installs a built wheel into a clean environment to check the console
script and the served page, and builds `environment.yml` to check the documented
conda install.

## Known limits

- Undo covers **cell edits only**. Fills, *Clear wells*, adding or deleting a
  component and opening a file are not undoable — Handsontable owns the undo stack
  and the wrapper cannot turn it off in favour of a Python-side history.
- State lives in the browser tab. There is no server-side persistence beyond
  saving and opening a workbook, and no multi-user editing.
- A map opened by **dragging** a file onto *Open* has no path — browsers do not
  reveal one — so *Save* has to ask. Use the *Open* dialog if you want *Save* to
  write back in place.
- Shrinking the plate size drops wells outside the new geometry.
- Formulas live in the concentration view and reference cells of the layer on
  screen; there is no cross-group or cross-plate reference. The formula engine is
  attached to the whole grid, so a treatment label starting with `=` is evaluated
  like a formula; the label stored is the text you typed.
- Treatment colours cycle after eight distinct labels.

## Licence

This project is MIT licensed — see [LICENSE](LICENSE).

It renders the grid with Handsontable, which is **not** MIT: the app runs under
Handsontable's free `non-commercial-and-evaluation` key. Academic and other
non-commercial use is covered; a commercial deployment needs a licence purchased
from [handsontable.com](https://handsontable.com/pricing). The key is set in
`src/plate_map_editor/app.py`.

The formula engine, HyperFormula, is GPLv3 (or commercial); Handsontable drives it
under its own internal-use provision. It is loaded from a CDN at runtime and no
copy is distributed with this repository — check the licence before vendoring one
into `src/plate_map_editor/assets/`.
