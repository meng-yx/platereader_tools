"""Merging a read onto a plate map, and the two ratios."""

import numpy as np
import pytest

from tecan_spark import (block, fold_change, merge_reads, plate_map_frame,
                         read_spark_frame, signal_to_background, summarise)


@pytest.fixture
def wells(spark_export, plate_map):
    reads = read_spark_frame({"before": (spark_export, "Result sheet (1)"),
                              "after": (spark_export, "Result sheet (2)")})
    return merge_reads(reads, plate_map, warn_unmapped=False)


def test_plate_map_frame_is_one_row_per_well(plate_map):
    frame = plate_map_frame(plate_map)
    assert frame["well"].is_unique
    assert {"Bait", "Bait_conc", "Lysate", "Lysate_conc", "Drug", "Drug_conc",
            "treatment"} <= set(frame.columns)
    assert frame.loc[frame["well"] == "A2", "Drug"].item() == "Cpd8"
    assert frame.loc[frame["well"] == "A1", "Drug"].isna().all()


def test_merge_keeps_every_measured_well(wells):
    assert len(wells) == 32
    assert wells["Bait"].notna().all()
    assert wells.loc[wells["col"] % 2 == 1, "Drug"].isna().all()


def test_block_selects_by_treatment_label(wells):
    assert len(block(wells, "lysate titration")) == 32
    assert len(block(wells, "no such block")) == 0
    assert set(block(wells, cols=[1, 2])["col"]) == {1, 2}


def test_signal_to_background_pairs_within_its_keys(wells):
    from conftest import well_value

    scored = signal_to_background(
        wells, background=lambda d: d["Drug"].isna(),
        by=["read", "Lysate", "Lysate_conc"])

    # every control well is divided by the mean of its own group's controls, so
    # the controls of a group average to exactly 1
    controls = scored[scored["Drug"].isna()]
    per_group = controls.groupby(["read", "Lysate", "Lysate_conc"])["sb_ratio"].mean()
    assert per_group.eq(1.0).all()

    treated = scored[scored["Drug"].notna()]
    assert (treated["sb_ratio"] > 1).all()

    # A2 is a drug well; its controls are A1 and B1 (same lysate and %)
    expected = well_value(0, 2) / ((well_value(0, 1) + well_value(1, 1)) / 2)
    a2 = scored[(scored["well"] == "A2") & (scored["read"] == "before")]
    assert a2["sb_ratio"].item() == pytest.approx(expected)


def test_signal_to_background_uses_the_matched_control_not_the_plate_mean(wells):
    """Widening `by` must change the answer, or the pairing is not happening."""
    tight = signal_to_background(wells, background=lambda d: d["Drug"].isna(),
                                 by=["read", "Lysate", "Lysate_conc"])
    loose = signal_to_background(wells, background=lambda d: d["Drug"].isna(),
                                 by=["read"])
    treated = tight["Drug"].notna()
    assert not tight.loc[treated, "sb_ratio"].equals(loose.loc[treated, "sb_ratio"])


def test_signal_to_background_refuses_to_borrow_a_control(wells):
    """A group with no control gets NaN, not another group's background."""
    scored = signal_to_background(
        wells, background=lambda d: d["well"].isin(["A1"]),
        by=["read", "Lysate", "Lysate_conc"])
    assert scored["sb_ratio"].isna().any()


def test_signal_to_background_with_no_controls_raises(wells):
    with pytest.raises(ValueError, match="no background wells"):
        signal_to_background(wells, background=lambda d: d["well"] == "ZZ99",
                             by=["read"])


def test_fold_change_is_after_over_before(wells):
    paired = fold_change(wells, before="before", after="after")
    assert len(paired) == 16
    assert paired["fold_change"].eq(2.0).all()         # the fixture doubles read 2
    assert "value_before" in paired and "value_after" in paired


def test_fold_change_on_a_missing_read_raises(wells):
    with pytest.raises(KeyError):
        fold_change(wells, before="before", after="nope")


def test_summarise(wells):
    out = summarise(wells, by=["read", "Lysate"], value="value")
    assert set(out["n"]) == {8}
    assert {"mean", "sd", "sem"} <= set(out.columns)
