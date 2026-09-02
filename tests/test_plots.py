"""The colour system and the two plot forms. Needs matplotlib."""

import pytest

pytest.importorskip("matplotlib")

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from tecan_spark import block, merge_reads, read_spark_frame, signal_to_background
from tecan_spark.plots import (UNKNOWN, _pick, arm, color_key, condition_palette,
                               darken, heatmap, identity_colors, lighten, panels,
                               ramp, ratio_lines, raw_bars, sequential_cmap,
                               treated, untreated)

PAIRS = {"N-Nluc-CDO1": "Cpd8", "C-Nluc-CDO1": "Cpd8", "C-IKZF": "pomalidomide"}


@pytest.fixture(autouse=True)
def _close_figures():
    yield
    plt.close("all")


@pytest.fixture
def scored(spark_export, plate_map):
    reads = read_spark_frame({"before": (spark_export, "Result sheet (1)")})
    wells = merge_reads(reads, plate_map, warn_unmapped=False)
    wells = block(wells, "lysate titration")
    wells["arm"] = wells["Drug"].map(lambda d: arm("Cpd8") if d else arm(None))
    wells["pair_arm"] = [treated(p, "Cpd8") if d else untreated(p)
                         for p, d in zip(wells["Lysate"], wells["Drug"].notna())]
    return signal_to_background(wells, background=lambda d: d["Drug"].isna(),
                                by=["read", "Lysate", "Lysate_conc"])


def test_labels_name_the_compound():
    assert treated("C-Nluc-CDO1", "Cpd8") == "C-Nluc-CDO1 + Cpd8"
    assert untreated("C-Nluc-CDO1") == "C-Nluc-CDO1, no drug"
    assert arm("Cpd8") == "+ Cpd8"
    assert arm(None) == "no drug"


def test_palette_keys_and_shades():
    palette = condition_palette(PAIRS)
    hue = palette["C-IKZF"]
    assert palette["C-IKZF + pomalidomide"] == darken(hue)
    assert palette["C-IKZF, no drug"] == lighten(hue)
    assert palette[("C-IKZF", "+ pomalidomide")] == darken(hue)
    assert palette[("C-IKZF", "no drug")] == lighten(hue)
    # treated is darker and untreated lighter than the hue itself
    assert _luma(palette["C-IKZF + pomalidomide"]) < _luma(hue) < _luma(palette["C-IKZF, no drug"])


def test_each_pair_gets_its_own_hue():
    colors = identity_colors(list(PAIRS))
    assert len(set(colors.values())) == len(PAIRS)


def test_a_sequence_of_names_still_works():
    palette = condition_palette(["A", "B"])
    assert palette["A + drug"] and palette["B, no drug"]


def test_colour_lookup_order():
    palette = condition_palette(PAIRS)
    # (x, hue) tuple: pair on the axis, bare arm in the legend
    assert _pick(palette, "C-IKZF", "+ pomalidomide", 0) == palette[("C-IKZF", "+ pomalidomide")]
    # hue alone: the series label is the full pair-and-arm
    assert _pick(palette, 12.5, "C-IKZF + pomalidomide", 0) == palette["C-IKZF + pomalidomide"]
    # x alone: the lines are pairs
    assert _pick(palette, "C-IKZF", None, 0) == palette["C-IKZF"]
    # nothing matches: grey, never a neighbour's colour
    assert _pick(palette, "zzz", "qqq", 0) == UNKNOWN


def test_ramp_runs_pale_to_full():
    shades = ramp("#2a78d6", 5)
    assert len(shades) == 5
    assert [_luma(c) for c in shades] == sorted((_luma(c) for c in shades), reverse=True)
    assert ramp("#2a78d6", 1) == ["#2a78d6"]


def test_raw_bars_draws_one_bar_per_condition(scored):
    fig, ax = panels(1)
    raw_bars(ax[0], scored, x="Lysate_conc", hue="pair_arm",
             palette=condition_palette(PAIRS))
    n_x = scored["Lysate_conc"].nunique()
    n_hue = scored["pair_arm"].nunique()
    assert len(ax[0].patches) == n_x * n_hue
    assert ax[0].get_legend() is not None


def test_raw_bars_overlay_marks_each_bar(scored):
    fig, ax = panels(1)
    drug = scored[scored["Drug"].notna()]
    control = scored[scored["Drug"].isna()]
    raw_bars(ax[0], drug, x="Lysate_conc", hue="Lysate", points=False,
             overlay=control, overlay_label="its no-drug well")
    labels = [t.get_text() for t in ax[0].get_legend().get_texts()]
    assert "its no-drug well" in labels


def test_empty_legend_title_stays_empty(scored):
    fig, ax = panels(1)
    raw_bars(ax[0], scored, x="Lysate_conc", hue="Lysate", legend_title="")
    assert ax[0].get_legend().get_title().get_text() == ""


def test_legend_shades_describes_the_encoding(scored):
    fig, ax = panels(1)
    raw_bars(ax[0], scored, x="Lysate", hue="arm",
             palette=condition_palette(PAIRS), legend_shades="Cpd8")
    labels = [t.get_text() for t in ax[0].get_legend().get_texts()]
    assert labels == ["no drug", "+ Cpd8"]


def test_ratio_lines_drops_zero_x_on_a_log_axis(scored):
    fig, ax = panels(1)
    frame = scored.copy()
    frame.loc[frame.index[:4], "Lysate_conc"] = 0.0
    ratio_lines(ax[0], frame, x="Lysate_conc", y="sb_ratio", logx=True)
    assert "0 excluded: 4 wells" in ax[0].get_xlabel()
    assert ax[0].get_xscale() == "log"


def test_ratio_lines_handles_a_categorical_x(scored):
    fig, ax = panels(1)
    ratio_lines(ax[0], scored, x="Lysate", y="sb_ratio", logx=False,
                palette=condition_palette(PAIRS), color_by_x=True)
    assert ax[0].get_xscale() == "linear"
    assert [t.get_text() for t in ax[0].get_xticklabels()]


def test_heatmap_annotations_are_legible_on_any_cmap(scored):
    table = scored.pivot_table(index="Lysate", columns="Lysate_conc", values="sb_ratio")
    fig, ax = panels(1)
    heatmap(ax[0], table, cmap=sequential_cmap("#2a78d6"))
    assert len(ax[0].texts) == table.notna().to_numpy().sum()


def test_color_key_renders_every_pair():
    palette = condition_palette(PAIRS)
    fig = color_key(palette, PAIRS)
    assert len(fig.axes[0].patches) == 2 * len(PAIRS)


def _luma(hex_color):
    r, g, b = (int(hex_color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
