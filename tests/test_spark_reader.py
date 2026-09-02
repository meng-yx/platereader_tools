"""The four reader behaviours that exist because of what real exports contain.

Each of these would corrupt an analysis silently rather than raise, which is why
they are pinned here rather than left to a docstring.
"""

import pytest

from tecan_spark import (SparkParseError, drop_duplicate_reads, parse_plate_area,
                         read_spark, read_spark_frame, read_summary)


def test_part_of_plate_masks_the_pasted_ratio_column(spark_export):
    """A column pasted into the blank part of the grid is not data."""
    read = read_spark(spark_export)[0]
    assert read.part_of_plate == "A1-D4"
    assert len(read.values) == 4 * 4                  # A-D x 1-4, nothing else
    assert max(int(w[1:]) for w in read.values) == 4  # the junk sat in column 7
    assert 1.5 not in read.values.values()


def test_hand_made_sheets_are_skipped(spark_export):
    """A '<>' grid with no Spark metadata above it is somebody's own copy."""
    sheets = {r.sheet for r in read_spark(spark_export)}
    assert sheets == {"Result sheet (1)", "Result sheet (2)"}
    assert all(999 not in r.values.values() for r in read_spark(spark_export))


def test_metadata_is_read_per_block(spark_export):
    first, second = read_spark(spark_export)
    assert first.integration_time_ms == 200
    assert second.integration_time_ms == 400          # the second block's own value
    assert first.start_time != second.start_time
    assert first.mode == "Luminescence"
    assert first.output == "Counts / s"
    assert first.temperature_c == pytest.approx(23.3)
    assert first.end_time is not None


def test_reads_can_be_named_explicitly(spark_export):
    frame = read_spark_frame({"before": (spark_export, "Result sheet (1)"),
                              "after": (spark_export, "Result sheet (2)")})
    assert set(frame["read"]) == {"before", "after"}
    assert len(frame) == 32


def test_duplicate_reads_collapse(spark_export, spark_reexport):
    """A later export re-including an earlier read is not a replicate."""
    frame = read_spark_frame([spark_export, spark_reexport])
    assert frame["read"].nunique() == 4
    deduped = drop_duplicate_reads(frame)
    assert deduped["read"].nunique() == 3
    kept = read_summary(deduped)
    assert kept["start_time"].is_unique


def test_overflow_is_flagged_not_silently_dropped(tmp_path):
    from conftest import _write_result_sheet
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.title = "Result sheet (1)"
    _write_result_sheet(wb.active, start="2026-08-31 13:23:51", overflow_well=(0, 1))
    path = tmp_path / "over.xlsx"
    wb.save(path)
    read = read_spark(path)[0]
    assert read.overflow_wells == ("A1",)
    assert "A1" not in read.values


def test_parse_plate_area():
    assert parse_plate_area("A5-P8") == (0, 15, 5, 8)
    assert parse_plate_area("a1-d4") == (0, 3, 1, 4)
    assert parse_plate_area("nonsense") is None
    assert parse_plate_area(None) is None


def test_a_non_spark_workbook_raises(plate_map):
    with pytest.raises(SparkParseError, match="no Spark result grid"):
        read_spark(plate_map)


def test_read_summary_shape(spark_export):
    summary = read_summary(read_spark_frame(spark_export))
    assert list(summary["n_wells"]) == [16, 16]
    assert {"part_of_plate", "integration_time_ms", "median_value"} <= set(summary)
