# tecan_spark

Reads Tecan Spark (SparkControl) plate-reader exports, joins them to a
[`plate_map_editor`](../plate_map_editor/) plate map, and computes and plots the
ratios a recruitment assay is read out with.

```python
from tecan_spark import read_spark_frame, merge_reads, block, signal_to_background

reads = read_spark_frame({                       # name each read yourself
    "before": ("Luciferase_read3.xlsx", "Result sheet (1)"),
    "after":  ("Luciferase_read4.xlsx", "Result sheet (2)"),
})
wells = merge_reads(reads, "lucierase_platemap_260831.xlsx")   # one row per well
vhl = signal_to_background(block(wells, "VHL titration"),
                           background=lambda d: d["Drug"].isna(),
                           by=["read", "Lysate", "Bait_conc"])
```

Requires `pandas`; plotting also needs `matplotlib` (`pip install -e '.[analysis]'`
from the repo root). `import tecan_spark` does **not** pull in matplotlib — the
`plots` submodule is served lazily — so a headless script that only wants numbers
never pays for it.

## The four files

| file | holds |
|---|---|
| `reader.py` | parsing Spark `.xlsx` exports into `SparkRead` objects and long frames |
| `platemap.py` | the bridge to `plate_map_editor`: a per-well plate-map table, and the join |
| `ratios.py` | the two normalisations — drug over matched control, after over before |
| `plots.py` | bars for levels, lines for responses, and the colour system |
| `fits.py` | Hill fits of a dose–response, and what the midpoint is worth |

`reader.py` imports neither `plate_map_editor` nor matplotlib, so it is usable on
its own against any Spark export.

## reader.py

A Spark export is a workbook of `Result sheet (n)` worksheets, each a run of
`key | ... | value` metadata rows above a plate grid whose corner cell is `<>`.

- `read_spark(path, names=None)` → `list[SparkRead]`, one per measurement block.
- `read_spark_frame(sources)` → a long frame (`read, well, row, col, value`, plus
  each read's metadata). `sources` is a path, an iterable of paths, or a
  `{name: (path, sheet)}` mapping.
- `read_summary(frame)` → one row per read: when, where, how bright.
- `drop_duplicate_reads(frame)` → collapse reads sharing a start time and area.
- `SparkRead.to_frame()` / `.to_grid()` → long, or plate-shaped for eyeballing.

Four behaviours exist because of what real exports contain, and none of them are
optional niceties:

- **`Part of Plate` is enforced as a mask.** The grid is always written
  full-width (1..24) with unmeasured wells blank — which is exactly where people
  paste their own ratio columns. Reading the grid without honouring the area
  turns those into data.
- **Hand-made worksheets are skipped.** A sheet counts as a result sheet only if
  Spark metadata (`Mode` / `Part of Plate`) appears above its grid.
- **Reads are named explicitly**, because a later export routinely re-includes an
  earlier read. Two reads with the same start time and area are the same
  measurement, not a replicate.
- **`Counts / s` is already normalised**, so two integration times are directly
  comparable; a difference between them is decay or drift, not scaling.

Non-numeric cells (Spark writes `OVER` for a saturated detector) are dropped from
`values` and listed in `SparkRead.overflow_wells` rather than silently becoming
NaN.

## platemap.py

`plate_map_editor.to_long` gives one row per (well, component group), which is
right for a file format and wrong for analysis: a well is one observation
described by several groups at once. `plate_map_frame` pivots the groups into
columns so a well is a single row:

```
well  row  col  treatment         Bait  Bait_conc  Lysate       Lysate_conc  Drug  Drug_conc
A1    A    1    lysate titration  VHL   0.5        N-Nluc-CDO1  100.0        NaN   NaN
```

- `plate_map_frame(source, keep_empty=False, units=False)` — the table above.
- `merge_reads(reads, plate_map)` — joins it onto a read frame on `well`, and
  reports measured wells the map says nothing about (usually a sign the read and
  the map are of different plates).
- `block(frame, treatment=None, cols=..., rows=..., reads=...)` — one
  experimental block, selected by its plate-map treatment label, or by a well
  window when the label was never filled in.

Both packages build well ids the same way (`plate_map_editor.well_id`), which is
what makes the join work.

## ratios.py

Raw luminescence is not comparable between wells — it scales with how much lysate
and substrate landed there. Both normalisations are ratios of a well to a
*matched* well:

- `signal_to_background(frame, background=, by=)` — each well over the mean of its
  matched controls. `by` names the columns held constant between a treated well
  and its control; a group with no control gets NaN rather than borrowing another
  group's. Control wells get a ratio too (≈1 by construction), which is a free
  read on how noisy the control set is.
- `fold_change(frame, before=, after=)` — the same well after over before, when a
  read was taken on both sides of adding the drug. Cancels loading outright, at
  the cost of needing two reads.
- `summarise(frame, by=, value=)` — mean / sd / n / sem over each combination.

## fits.py

`fit_hill(x, y)` fits the four-parameter logistic and returns EC₅₀ with a
confidence interval. **The midpoint is an EC₅₀, not a K_d** — equality needs
compound in large excess over its targets, 1:1 binding, equilibrium, and signal
proportional to complex, none of which a lysate assay controls; and a glue forms
a ternary complex governed by two dissociation constants plus cooperativity,
which one titration cannot separate.

Three things the result carries so a fit cannot oversell itself:

- `bounded` is True when the midpoint sits at or below the lowest dose, i.e. the
  titration bounds the potency instead of measuring it, with `note` saying so.
- `drop_above=` excludes doses past a peak — a hook effect is not something a
  logistic can represent — and `excluded` reports how many went.
- `fix_bottom=` / `fix_top=` pin a plateau the data never reaches. For a
  signal/background curve `fix_bottom=1.0` is a fact about the quantity (a well
  over its own controls is 1 at zero dose), not an assumption, and it is what
  keeps a saturated titration from producing a runaway fit.

`fit_table({name: fit})` lines several up; `plot_fit(ax, fit, points)` draws the
curve, the wells and the midpoint. Needs scipy, from the `analysis` extra.

## plots.py

Two forms, because the two things being shown differ in kind. A **level** is bars
(`raw_bars`), one per condition, with the wells drawn on top so replicate spread
is never hidden. A **response** is a curve (`ratio_lines`), a line through the
means with every observation scattered on it. `heatmap` draws a factorial
crossing; `panels(n)` lays out a row of axes.

**Colour is semantic**: one hue per bait+neosubstrate pair, fixed for a whole
analysis, and lightness for the drug — dark treated, light untreated.

```python
COLORS = condition_palette({"C-Nluc-CDO1": "Cpd8", "C-IKZF": "pomalidomide"})
```

That returns five keys per pair — the bare name (its hue), the labels
`"C-Nluc-CDO1 + Cpd8"` and `"C-Nluc-CDO1, no drug"`, and the same two as
`(name, arm)` tuples. Build it once over *every* pair in the dataset and pass it
as `palette=` everywhere, or a pair changes colour between figures and the point
is lost. Labels name the compound, so derive them with `treated()`, `untreated()`
and `arm()` rather than by hand.

Colour resolution tries the `(x, hue)` tuple, then the hue, then the x. That lets
one dict serve a panel whose series are full pair-and-arm labels, one that puts
the pair on the x-axis with the bare arm in the legend, and one whose lines are
pairs. An unresolved series goes grey rather than borrowing a neighbour's colour.

Two things worth knowing before adding a panel:

- **A bar that averages conditions which genuinely differ grows an error bar that
  reads as replicate noise.** Give the varying factor its own `hue` so each bar
  is one condition. Where a matched control would then compete for width, pass it
  as `overlay=` and it becomes a tick on its own bar instead.
- When colours vary *within* a hue level, matplotlib's automatic legend shows one
  arbitrary series' colour — pass `legend_shades="<compound>"` for a legend of
  the encoding instead.

Where a panel has no ±drug contrast to spend lightness on (one pair titrated
across concentrations), `ramp(colour, n)` ramps that pair's own hue over whatever
the panel does vary, and `sequential_cmap(colour)` does the same for a heatmap.
Hue still means the pair. `color_key(palette, pairs)` draws the whole scheme as a
figure — worth showing once at the top of an analysis.

`legend_title=""` is honoured as blank; passing `None` falls back to the column
name.
