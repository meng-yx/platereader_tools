"""Plot helpers for the two ways this assay is looked at.

Raw luminescence is a *level*: it is read as bars, one per condition, with the
individual wells drawn on top so replicate spread is never hidden by the bar.
A ratio is a *response*: it is read as a curve against concentration, so it is
drawn as a line through the means with every observation scattered around it.

Colour carries meaning here rather than just separating series
-------------------------------------------------------------
**Hue is identity: one hue per bait+neosubstrate pair**, fixed for the whole
analysis, so a pair keeps its colour from figure to figure and can be learned
once. **Lightness is the drug**: the *dark* shade of a hue is the treated arm,
the *light* shade is the untreated one — so a pair's two arms sit next to each
other as two shades of one colour instead of two unrelated colours.

:func:`condition_palette` builds the whole thing from an ordered list of pair
names and returns a dict that the plotting functions look up by series label, so
the assignment is made once and passed everywhere.

Where a panel has no ±drug contrast to draw — one pair titrated across six
concentrations, say — lightness is free again, and :func:`ramp` ramps that
pair's own hue over the panel's secondary variable. Hue still means the pair.

Base hues come from ``plate_map_editor.PALETTE``, so a component keeps roughly
the identity it had in the plate map, plus one extra for the ninth pair.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Patch

from plate_map_editor import PALETTE
from plate_map_editor.model import ink_for, mix_white   # not re-exported

# The editor's eight, plus a ninth for a dataset that runs past them.
BASE_HUES: Tuple[str, ...] = (*PALETTE, "#7d5230")

GREY = "#8a8981"
UNKNOWN = "#c9c9c4"                     # a series the palette says nothing about
_POSITION = "_x_position"
RNG = np.random.default_rng(0)          # jitter is decorative; keep it repeatable

SEP = " · "                             # joins a pair name to a secondary variable
NO_DRUG = "no drug"                     # the untreated arm, whatever the compound is

LIGHT = 0.34                            # untreated: this much hue over white
DARK = 0.26                             # treated: this much of the hue removed

Palette = Union[Sequence[str], Mapping[Any, str], None]


def colors(n: int) -> List[str]:
    return [BASE_HUES[i % len(BASE_HUES)] for i in range(n)]


# --------------------------------------------------------------------------- #
# the identity / arm colour system
# --------------------------------------------------------------------------- #
def darken(color: str, t: float = DARK) -> str:
    """Mix ``t`` of black into a colour."""
    r, g, b = (int(color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    return "#%02x%02x%02x" % tuple(int(round(c * (1 - t))) for c in (r, g, b))


def lighten(color: str, t: float = LIGHT) -> str:
    """``t`` of the colour over white; ``mix_white`` is the editor's own rule."""
    return mix_white(color, t)


def identity_colors(names: Sequence[str]) -> Dict[str, str]:
    """One base hue per name, assigned in the order given and kept there."""
    return {name: BASE_HUES[i % len(BASE_HUES)] for i, name in enumerate(names)}


def treated(pair: str, drug: str) -> str:
    """``"C-Nluc-CDO1 + Cpd8"`` - a legend entry should name the compound."""
    return f"{pair} + {drug}"


def untreated(pair: str, no_drug: str = NO_DRUG) -> str:
    """``"C-Nluc-CDO1, no drug"``."""
    return f"{pair}, {no_drug}"


def arm(drug: Optional[str], *, no_drug: str = NO_DRUG) -> str:
    """The arm on its own: ``"+ Cpd8"`` or ``"no drug"``.

    For a panel whose x-axis already carries the pair, so the legend only has to
    say which arm — the palette still resolves colour from the two together.
    """
    return no_drug if drug is None else f"+ {drug}"


def condition_palette(
    pairs: Union[Sequence[str], Mapping[str, str]],
    *,
    no_drug: str = NO_DRUG,
) -> Dict[str, str]:
    """The project's colour key: hue per pair, lightness per arm.

    ``pairs`` maps each pair name to **the compound it is treated with**, so the
    labels name that compound rather than saying "drug" — a legend reading
    ``C-Nluc-CDO1 + Cpd8`` is worth more than one reading ``C-Nluc-CDO1 + drug``.
    A bare sequence of names is accepted too, and falls back to ``"drug"``.

    Five keys per pair: the bare name (its hue, for panels that plot the pair
    rather than one of its arms), the two full labels in the dark and light
    shades, and the same two as ``(pair, arm)`` tuples — which is what lets a
    panel put the pair on the x-axis and the bare arm in the legend.
    """
    if not isinstance(pairs, Mapping):
        pairs = {name: "drug" for name in pairs}
    palette: Dict[str, str] = {}
    for name, hue in identity_colors(list(pairs)).items():
        drug = pairs[name]
        palette[name] = hue
        palette[treated(name, drug)] = darken(hue)
        palette[untreated(name, no_drug)] = lighten(hue)
        palette[(name, arm(drug))] = darken(hue)
        palette[(name, no_drug)] = lighten(hue)
    return palette


def ramp(color: str, n: int, *, low: float = 0.22, high: float = 1.0) -> List[str]:
    """``n`` tints of one hue, palest first — for a panel with no ±drug contrast."""
    if n == 1:
        return [color]
    steps = np.linspace(low, high, n)
    return [mix_white(color, float(t)) for t in steps]


def sequential_cmap(color: str, name: str = "pair"):
    """White → the pair's hue → a darkened version of it, as a colormap."""
    return LinearSegmentedColormap.from_list(
        name, ["#ffffff", mix_white(color, 0.55), color, darken(color, 0.35)]
    )


def _pick(palette: Palette, x_level: Any, hue_level: Any, index: int) -> str:
    """Resolve one bar's or line's colour.

    A dict palette is looked up by, in order: the (x, hue) pair; the composite
    label ``"<x> · <hue>"``; the hue alone; the x alone. That is what lets one
    palette serve a panel whose series are arms (hue carries the label), a panel
    whose bars are pairs crossed with arms (the composite hits), and a panel
    whose lines are pairs (x or hue alone hits).
    """
    if palette is None:
        return BASE_HUES[index % len(BASE_HUES)]
    if isinstance(palette, Mapping):
        candidates = [(x_level, hue_level)]
        if hue_level is not None:
            candidates.append(hue_level)
        candidates.append(x_level)
        for key in candidates:
            try:
                if key in palette:
                    return palette[key]
            except TypeError:               # unhashable key, e.g. a list level
                continue
        return UNKNOWN
    return palette[index % len(palette)]


def color_key(
    palette: Mapping[Any, str],
    pairs: Mapping[str, str],
    *,
    labels: Optional[Mapping[str, str]] = None,
    no_drug: str = NO_DRUG,
    width: float = 8.0,
):
    """The palette drawn as a legend of its own: one row per pair, two shades.

    ``pairs`` is the same pair→compound mapping :func:`condition_palette` took,
    so each row can name the compound its dark shade stands for. Worth showing
    once at the top of an analysis — it is the thing that makes every later
    figure readable without studying six per-panel legends.
    """
    names = list(pairs)
    fig, ax = plt.subplots(figsize=(width, 0.42 * len(names) + 0.9))
    for row, name in enumerate(names):
        y = len(names) - row - 1
        for col, key in enumerate(((name, no_drug), (name, arm(pairs[name])))):
            ax.add_patch(plt.Rectangle(
                (col * 1.15, y - 0.34), 1.0, 0.68,
                facecolor=palette.get(key, UNKNOWN),
                edgecolor="white", linewidth=1.2))
        ax.text(2.45, y, (labels or {}).get(name, name),
                va="center", ha="left", fontsize=10)
        ax.text(width - 0.1, y, arm(pairs[name]),
                va="center", ha="right", fontsize=9, color=GREY)
    ax.text(0.5, len(names) - 0.15, no_drug, ha="center", va="bottom", fontsize=9,
            color=GREY)
    ax.text(1.65, len(names) - 0.15, "+ compound", ha="center", va="bottom",
            fontsize=9, color=GREY)
    ax.set_xlim(-0.1, width)
    ax.set_ylim(-0.6, len(names) + 0.3)
    ax.axis("off")
    return fig


def _shade_handles(drug: Optional[str], no_drug: str = NO_DRUG) -> List[Patch]:
    """Legend entries for the *encoding* rather than for any one pair."""
    return [Patch(facecolor=lighten(GREY), edgecolor="white", label=no_drug),
            Patch(facecolor=darken(GREY), edgecolor="white", label=arm(drug))]


def panels(
    n: int = 2, *, width: float = 5.0, height: float = 4.0, **kwargs
) -> Tuple[plt.Figure, np.ndarray]:
    """A row of ``n`` panels, always returned as a flat array of axes."""
    fig, axes = plt.subplots(1, n, figsize=(width * n, height), **kwargs)
    axes = np.atleast_1d(axes)
    return fig, axes


def _levels(data: pd.DataFrame, column: Optional[str], order) -> List[Any]:
    if column is None:
        return [None]
    if order is not None:
        return list(order)
    values = data[column].dropna().unique()
    try:                                    # numeric levels sort numerically
        return sorted(values, key=float)
    except (TypeError, ValueError):
        return sorted(values, key=str)


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float, np.number)) and not isinstance(value, bool):
        return format(float(value), "g")
    return str(value)


def raw_bars(
    ax: plt.Axes,
    data: pd.DataFrame,
    *,
    x: str,
    y: str = "value",
    hue: Optional[str] = None,
    order: Optional[Sequence] = None,
    hue_order: Optional[Sequence] = None,
    points: bool = True,
    log: bool = False,
    errorbar: bool = True,
    xlabel: Optional[str] = None,
    ylabel: str = "luminescence (counts/s)",
    title: Optional[str] = None,
    palette: Palette = None,
    legend_title: Optional[str] = None,
    legend_shades: Union[bool, str] = False,
    overlay: Optional[pd.DataFrame] = None,
    overlay_label: Optional[str] = None,
    overlay_marker: str = "_",
    overlay_color: str = "#333333",
    overlay_size: float = 7.0,
) -> plt.Axes:
    """Mean of each condition as a bar, with the individual wells on top.

    With a dict ``palette`` every bar is coloured by its own (x, hue) identity,
    so one panel can hold several pairs each in its own hue with the arms as two
    shades. Set ``legend_shades`` there — to the compound's name — because the
    colours then vary *within* a hue level, so the honest legend is of the
    encoding (light = untreated, dark = treated) rather than of one series'
    colour.

    ``overlay`` draws a second frame as a tick on top of each bar instead of as
    its own bar — for a matched control, whose job is to be *compared to* the
    bar rather than to compete with it for width. It is keyed on the same ``x``
    and ``hue`` columns, so bar and tick land on the same condition.

    A word on when *not* to use ``hue`` for something that is not a series: a
    bar whose height averages conditions that genuinely differ grows an error
    bar that reads as replicate noise when it is really the spread of those
    conditions. Give the varying factor its own ``hue`` and let each bar be one
    condition instead.
    """
    x_levels = _levels(data, x, order)
    hue_levels = _levels(data, hue, hue_order)
    width = 0.8 / max(len(hue_levels), 1)

    for h_index, hue_value in enumerate(hue_levels):
        subset = data if hue is None else data[data[hue] == hue_value]
        offset = (h_index - (len(hue_levels) - 1) / 2) * width
        heights, errors, positions, wells, bar_colors = [], [], [], [], []
        for x_index, x_value in enumerate(x_levels):
            cell = subset[subset[x] == x_value][y].dropna()
            heights.append(cell.mean() if len(cell) else np.nan)
            errors.append(cell.std() if len(cell) > 1 else 0.0)
            positions.append(x_index + offset)
            wells.append(cell.to_numpy())
            bar_colors.append(_pick(palette, x_value, hue_value, h_index))
        ax.bar(
            positions,
            heights,
            width=width * 0.9,
            color=bar_colors,
            alpha=0.75,
            edgecolor="white",
            linewidth=0.6,
            label=_fmt(hue_value) if hue is not None else None,
            yerr=errors if errorbar else None,
            error_kw={"ecolor": GREY, "elinewidth": 0.8, "capsize": 2},
            zorder=2,
        )
        if points:
            for position, cell in zip(positions, wells):
                if not len(cell):
                    continue
                jitter = RNG.uniform(-width * 0.18, width * 0.18, size=len(cell))
                ax.scatter(
                    position + jitter,
                    cell,
                    s=9,
                    color="#333333",
                    alpha=0.75,
                    linewidths=0,
                    zorder=3,
                )

    ax.set_xticks(range(len(x_levels)))
    ax.set_xticklabels([_fmt(v) for v in x_levels])
    ax.set_xlabel(xlabel if xlabel is not None else x)
    ax.set_ylabel(ylabel)
    if log:
        ax.set_yscale("log")
    if title:
        ax.set_title(title, fontsize=11)
    if overlay is not None:
        # one tick per bar, at the matched control's level
        marks_x, marks_y = [], []
        for h_index, hue_value in enumerate(hue_levels):
            subset = overlay if hue is None else overlay[overlay[hue] == hue_value]
            offset = (h_index - (len(hue_levels) - 1) / 2) * width
            for x_index, x_value in enumerate(x_levels):
                cell = subset[subset[x] == x_value][y].dropna()
                if len(cell):
                    marks_x.append(x_index + offset)
                    marks_y.append(cell.mean())
        ax.plot(marks_x, marks_y, linestyle="none", marker=overlay_marker,
                markersize=overlay_size, markeredgewidth=1.4, color=overlay_color,
                label=overlay_label, zorder=4)

    if legend_shades is not False:
        drug = legend_shades if isinstance(legend_shades, str) else None
        ax.legend(handles=_shade_handles(drug), title=legend_title, fontsize=8,
                  title_fontsize=8, frameon=False)
    elif hue is not None:
        ax.legend(title=hue if legend_title is None else legend_title,
                  fontsize=8, title_fontsize=8, frameon=False)
    _tidy(ax)
    return ax


def ratio_lines(
    ax: plt.Axes,
    data: pd.DataFrame,
    *,
    x: str,
    y: str,
    hue: Optional[str] = None,
    order: Optional[Sequence] = None,
    hue_order: Optional[Sequence] = None,
    logx: bool = True,
    logy: bool = False,
    hline: Optional[float] = 1.0,
    xlabel: Optional[str] = None,
    ylabel: str = "signal / background",
    title: Optional[str] = None,
    palette: Palette = None,
    legend_title: Optional[str] = None,
    marker: str = "o",
    dashed: Sequence[Any] = (),
    color_by_x: bool = False,
) -> plt.Axes:
    """Line through the condition means, with every observation scattered on it.

    ``x`` may be a concentration or a categorical label (a construct name, say);
    a non-numeric x is laid out at evenly spaced positions and the log scale is
    dropped, so the same call works for a dose-response and for a panel of
    constructs.

    On a log x-axis, wells at concentration 0 have no position; they are dropped
    and the count is reported in the axis label, since a vehicle control that
    silently disappears from a dose-response is a good way to misread one.
    """
    frame = data.dropna(subset=[x, y])
    categorical = not pd.api.types.is_numeric_dtype(frame[x])
    if categorical:
        logx = False
        positions = {level: i for i, level in enumerate(_levels(frame, x, order))}
        frame = frame.assign(**{_POSITION: frame[x].map(positions)})
        x_values = _POSITION
    else:
        x_values = x

    dropped = 0
    if logx:
        keep = frame[x_values] > 0
        dropped = int((~keep).sum())
        frame = frame[keep]

    hue_levels = _levels(frame, hue, hue_order)

    for index, hue_value in enumerate(hue_levels):
        subset = frame if hue is None else frame[frame[hue] == hue_value]
        if subset.empty:
            continue
        color = _pick(palette, None if color_by_x else hue_value, hue_value, index)
        means = subset.groupby(x_values, dropna=True)[y].mean().sort_index()
        ax.plot(
            means.index,
            means.to_numpy(),
            marker="" if color_by_x else marker,
            markersize=4.5,
            linewidth=1.6,
            color=GREY if color_by_x else color,
            linestyle="--" if hue_value in dashed else "-",
            label=_fmt(hue_value) if hue is not None else None,
            zorder=3,
        )
        if color_by_x:
            # each x position is its own identity: give the marker that colour
            # and leave the connecting line neutral, so the line is a guide only
            for level, point in means.items():
                original = frame.loc[frame[x_values] == level, x].iloc[0]
                ax.plot([level], [point], marker=marker, markersize=6,
                        color=_pick(palette, original, None, index), zorder=4)
        point_colors = (
            [_pick(palette, value, None, index) for value in subset[x]]
            if color_by_x else color
        )
        ax.scatter(
            subset[x_values] + (RNG.uniform(-0.06, 0.06, len(subset)) if categorical else 0),
            subset[y],
            s=13,
            color=point_colors,
            alpha=0.45,
            linewidths=0,
            zorder=2,
        )

    if hline is not None:
        ax.axhline(hline, color=GREY, linewidth=0.9, linestyle="--", zorder=1)
    if categorical:
        ax.set_xticks(list(positions.values()))
        ax.set_xticklabels([_fmt(level) for level in positions], rotation=30, ha="right")
        ax.set_xlim(-0.5, len(positions) - 0.5)
    if logx:
        ax.set_xscale("log")
        # concentrations, not decades: label the doses that were actually used
        ticks = np.sort(frame[x_values].unique())
        if 0 < len(ticks) <= 12:
            ax.set_xticks(ticks)
            ax.set_xticklabels([_fmt(t) for t in ticks], rotation=45, ha="right")
            ax.xaxis.set_minor_formatter(plt.NullFormatter())
            ax.tick_params(axis="x", which="minor", length=2)
    if logy:
        ax.set_yscale("log")
    label = xlabel if xlabel is not None else x
    if dropped:
        label += f"  (0 excluded: {dropped} wells)"
    ax.set_xlabel(label)
    ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title, fontsize=11)
    if hue is not None:
        ax.legend(title=hue if legend_title is None else legend_title,
                  fontsize=8, title_fontsize=8, frameon=False)
    _tidy(ax)
    return ax


def heatmap(
    ax: plt.Axes,
    table: pd.DataFrame,
    *,
    cmap: Any = "magma",
    title: Optional[str] = None,
    xlabel: Optional[str] = None,
    ylabel: Optional[str] = None,
    cbar_label: Optional[str] = None,
    fmt: str = ".2g",
    annotate: bool = True,
    log: bool = False,
    vmin: Optional[float] = None,
    vmax: Optional[float] = None,
) -> plt.Axes:
    """A pivoted table (index = y, columns = x) drawn as a grid.

    For a factorial block - two concentrations crossed - the grid shows the
    interaction that two line plots have to be read against each other to see.

    Pass the same ``vmin``/``vmax`` to two heatmaps that are meant to be compared.
    Left to themselves they each stretch over their own range, which paints a
    flat panel in the same strong colours as a responding one.
    """
    values = table.to_numpy(dtype=float)
    norm = None
    if log:
        from matplotlib.colors import LogNorm

        positive = values[np.isfinite(values) & (values > 0)]
        if positive.size:
            norm = LogNorm(vmin=vmin or positive.min(), vmax=vmax or positive.max())
    image = ax.imshow(values, cmap=cmap, aspect="auto", norm=norm,
                      **({} if norm is not None else {"vmin": vmin, "vmax": vmax}))
    ax.set_xticks(range(table.shape[1]))
    ax.set_xticklabels([_fmt(c) for c in table.columns])
    ax.set_yticks(range(table.shape[0]))
    ax.set_yticklabels([_fmt(i) for i in table.index])
    if annotate:
        for i in range(table.shape[0]):
            for j in range(table.shape[1]):
                value = values[i, j]
                if not np.isfinite(value):
                    continue
                # ask the colormap what this cell actually looks like, so the
                # label stays legible whichever cmap and norm were passed
                r, g, b, _ = image.cmap(image.norm(value))
                ax.text(
                    j, i, format(value, fmt),
                    ha="center", va="center", fontsize=7,
                    color=ink_for("#%02x%02x%02x" % tuple(int(c * 255) for c in (r, g, b))),
                )
    ax.set_xlabel(xlabel or table.columns.name or "")
    ax.set_ylabel(ylabel or table.index.name or "")
    if title:
        ax.set_title(title, fontsize=11)
    bar = ax.figure.colorbar(image, ax=ax, fraction=0.046, pad=0.04)
    if cbar_label:
        bar.set_label(cbar_label, fontsize=9)
    return ax


def _tidy(ax: plt.Axes) -> None:
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(labelsize=9)
    ax.grid(axis="y", color="#e8e8e4", linewidth=0.7, zorder=0)
    ax.set_axisbelow(True)
