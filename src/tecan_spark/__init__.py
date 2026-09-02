"""Tecan Spark plate-reader analysis: parse an export, join a plate map, plot it.

    from tecan_spark import read_spark_frame, merge_reads, signal_to_background

    reads = read_spark_frame({"before": ("Luciferase_read3.xlsx", "Result sheet (1)"),
                              "after":  ("Luciferase_read4.xlsx", "Result sheet (2)")})
    wells = merge_reads(reads, "lucierase_platemap_260831.xlsx")

The reader (:mod:`tecan_spark.reader`) has no plotting or plate-map dependency;
:mod:`tecan_spark.platemap` bridges to ``plate_map_editor``; matplotlib is only
imported when :mod:`tecan_spark.plots` is used, so a headless script that just
wants numbers never pays for it.
"""

from __future__ import annotations

try:
    import pandas as _pandas  # noqa: F401
except ModuleNotFoundError as _exc:     # pragma: no cover - depends on the install
    # pandas is not a dependency of the editor, which ships in the same
    # distribution; say so rather than surfacing a bare "No module named pandas"
    raise ModuleNotFoundError(
        "tecan_spark needs pandas, which the plate-map-editor distribution does "
        "not install by default. Run:  pip install 'plate-map-editor[analysis]'"
    ) from _exc

from .platemap import block, merge_reads, plate_map_frame
from .ratios import fold_change, signal_to_background, summarise
from .reader import (
    SparkParseError,
    SparkRead,
    drop_duplicate_reads,
    parse_plate_area,
    read_spark,
    read_spark_frame,
    read_summary,
    well_id,
)

__all__ = [
    "SparkParseError",
    "SparkRead",
    "block",
    "drop_duplicate_reads",
    "fold_change",
    "merge_reads",
    "parse_plate_area",
    "plate_map_frame",
    "read_spark",
    "read_spark_frame",
    "read_summary",
    "signal_to_background",
    "summarise",
    "well_id",
]

__version__ = "0.1.0"


def __getattr__(name):
    # matplotlib is a heavy import; keep it out of `import tecan_spark`.
    # import_module rather than `from . import plots`: the latter asks the
    # package for the attribute it is in the middle of resolving, so it lands
    # back here and recurses until the stack runs out.
    if name == "plots":
        import importlib

        return importlib.import_module(".plots", __name__)
    raise AttributeError(name)
