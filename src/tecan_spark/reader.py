"""Parse Tecan Spark (SparkControl) luminescence/absorbance .xlsx exports.

A Spark export is a workbook of "Result sheet (n)" worksheets. Each one is a
run of ``key | ... | value`` metadata rows followed by a plate-shaped grid whose
top-left cell is ``<>``:

    Mode                    | Luminescence
    Integration time [ms]   |  |  |  | 200
    Part of Plate           |  |  |  | A1-P4
    Temperature [°C]        |  |  |  | 23.3
    <>  | 1      | 2      | 3      | 4      | 5 | ... | 24
    A   | 162933 | 176764 | 410212 | 393092
    ...
    P   |   1422 |  16334 |  21481 | 149248

Two facts drive the design:

* **Only the wells inside ``Part of Plate`` were measured.** The grid is always
  written full-width (1..24), and everything outside the measured area is blank
  - which is exactly where people paste their own ratio columns. Reading the
  grid naively picks those up as data, so the area is parsed and enforced.
* **One workbook can hold several reads**, and the same read is often exported
  twice (a second file that re-includes the first sheet). Reads carry their
  start time and area, so :func:`drop_duplicate_reads` can collapse them.

Sheets that people added by hand are skipped: a worksheet is only read as a
result sheet if the measurement metadata appears above the grid.
"""

from __future__ import annotations

import datetime as dt
import re
import string
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

import pandas as pd
from openpyxl import load_workbook

ROW_LABELS = string.ascii_uppercase
GRID_CORNER = "<>"

# Metadata keys are read verbatim from column A (minus a trailing colon); these
# are the ones promoted to attributes on SparkRead.
_KEY_PLATE = "Plate"
_KEY_MODE = "Mode"
_KEY_NAME = "Name"
_KEY_AREA = "Part of Plate"
_KEY_INTEGRATION = "Integration time [ms]"
_KEY_TEMPERATURE = "Temperature [°C]"
_KEY_START = "Start Time"
_KEY_END = "End Time"
_KEY_OUTPUT = "Output"
_KEY_DATE = "Date"

# A sheet must carry at least one of these before its grid to count as a result
# sheet - it is what separates a Spark export from a hand-made copy of one.
_REQUIRED_ANY = (_KEY_MODE, _KEY_AREA)

_AREA_RE = re.compile(r"^\s*([A-Za-z]+)\s*(\d+)\s*-\s*([A-Za-z]+)\s*(\d+)\s*$")


class SparkParseError(ValueError):
    """The workbook does not look like a Spark export."""


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip().replace(",", ""))
    except ValueError:
        return None


def _first_value(row: Sequence[Any]) -> Any:
    """The value of a ``key | | | | value`` metadata row."""
    for cell in row[1:]:
        if cell is not None and str(cell).strip() != "":
            return cell
    return None


def _timestamp(value: Any) -> Optional[dt.datetime]:
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day)
    text = _text(value)
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _row_index(label: str) -> Optional[int]:
    """'A' -> 0, 'P' -> 15. Spark never goes past Z on a plate."""
    label = label.strip().upper()
    if len(label) != 1 or label not in ROW_LABELS:
        return None
    return ROW_LABELS.index(label)


def parse_plate_area(area: Optional[str]) -> Optional[Tuple[int, int, int, int]]:
    """``'A5-P8'`` -> ``(0, 15, 5, 8)``: row indices 0-based, columns 1-based.

    Returns None when the area is missing or unparseable, which callers read as
    "no restriction".
    """
    text = _text(area)
    if not text:
        return None
    match = _AREA_RE.match(text)
    if not match:
        return None
    r1, c1, r2, c2 = match.groups()
    i1, i2 = _row_index(r1), _row_index(r2)
    if i1 is None or i2 is None:
        return None
    lo_r, hi_r = sorted((i1, i2))
    lo_c, hi_c = sorted((int(c1), int(c2)))
    return lo_r, hi_r, lo_c, hi_c


def well_id(row_index: int, col: int) -> str:
    """(0, 1) -> 'A1'. Matches ``plate_map_editor.well_id`` so wells join."""
    return f"{ROW_LABELS[row_index]}{col}"


# --------------------------------------------------------------------------- #
# one measurement
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SparkRead:
    """One measurement block: its metadata plus one value per measured well."""

    source: Path
    sheet: str
    values: Dict[str, float]
    meta: Dict[str, Any] = field(default_factory=dict, repr=False)
    name: Optional[str] = None
    overflow_wells: Tuple[str, ...] = ()

    # -- metadata, promoted from the header rows -- #
    @property
    def label(self) -> Optional[str]:
        return _text(self.meta.get(_KEY_NAME))

    @property
    def mode(self) -> Optional[str]:
        return _text(self.meta.get(_KEY_MODE))

    @property
    def plate(self) -> Optional[str]:
        return _text(self.meta.get(_KEY_PLATE))

    @property
    def part_of_plate(self) -> Optional[str]:
        return _text(self.meta.get(_KEY_AREA))

    @property
    def output(self) -> Optional[str]:
        return _text(self.meta.get(_KEY_OUTPUT))

    @property
    def integration_time_ms(self) -> Optional[float]:
        return _number(self.meta.get(_KEY_INTEGRATION))

    @property
    def temperature_c(self) -> Optional[float]:
        return _number(self.meta.get(_KEY_TEMPERATURE))

    @property
    def start_time(self) -> Optional[dt.datetime]:
        return _timestamp(self.meta.get(_KEY_START))

    @property
    def end_time(self) -> Optional[dt.datetime]:
        return _timestamp(self.meta.get(_KEY_END))

    @property
    def read_id(self) -> str:
        """Stable name for this read: the caller's, else file:sheet."""
        return self.name or f"{self.source.stem}:{self.sheet}"

    def to_frame(self) -> pd.DataFrame:
        """One row per measured well, carrying the read's metadata."""
        records = [
            {
                "read": self.read_id,
                "well": well,
                "row": well[0],
                "col": int(well[1:]),
                "value": value,
            }
            for well, value in self.values.items()
        ]
        frame = pd.DataFrame.from_records(
            records, columns=["read", "well", "row", "col", "value"]
        )
        frame = frame.sort_values(["row", "col"], ignore_index=True)
        frame["source_file"] = self.source.name
        frame["sheet"] = self.sheet
        frame["label"] = self.label
        frame["mode"] = self.mode
        frame["part_of_plate"] = self.part_of_plate
        frame["integration_time_ms"] = self.integration_time_ms
        frame["temperature_c"] = self.temperature_c
        frame["start_time"] = self.start_time
        return frame

    def to_grid(self) -> pd.DataFrame:
        """The read as a plate-shaped table (rows A.., columns 1..), for eyeballing."""
        frame = self.to_frame()
        return frame.pivot(index="row", columns="col", values="value")


# --------------------------------------------------------------------------- #
# parsing
# --------------------------------------------------------------------------- #
def _parse_sheet(
    worksheet, source: Path, require_metadata: bool
) -> List[Tuple[Dict[str, Any], Dict[str, float], Tuple[str, ...]]]:
    """Every measurement block in one worksheet, in sheet order.

    Metadata accumulates as we walk down the sheet, so a block is described by
    whatever was written above it - which is how Spark lays a result sheet out,
    and how a second block in the same sheet inherits nothing stale it should
    not (each block re-states Mode, area, times).
    """
    rows = list(worksheet.iter_rows(values_only=True))
    blocks = []
    meta: Dict[str, Any] = {}
    index = 0
    while index < len(rows):
        row = rows[index]
        if not row:
            index += 1
            continue
        head = _text(row[0])

        if head != GRID_CORNER:
            if head:                                  # a metadata line
                key = head.rstrip(":").strip()
                value = _first_value(row)
                if value is not None:
                    meta[key] = value
            index += 1
            continue

        # --- a plate grid starts here --- #
        if require_metadata and not any(k in meta for k in _REQUIRED_ANY):
            index += 1                                # a hand-made copy: skip
            continue

        columns = {}
        for offset, cell in enumerate(row[1:], start=1):
            number = _number(cell)
            if number is not None:
                columns[offset] = int(number)

        area = parse_plate_area(meta.get(_KEY_AREA))
        values: Dict[str, float] = {}
        overflow: List[str] = []
        index += 1
        while index < len(rows):
            grid_row = rows[index]
            row_index = _row_index(_text(grid_row[0]) or "")
            if row_index is None:
                break
            for offset, col in columns.items():
                if area is not None:
                    lo_r, hi_r, lo_c, hi_c = area
                    if not (lo_r <= row_index <= hi_r and lo_c <= col <= hi_c):
                        continue                      # never measured
                cell = grid_row[offset] if offset < len(grid_row) else None
                if cell is None or _text(cell) is None:
                    continue
                number = _number(cell)
                if number is None:
                    # Spark writes OVER / OVERFLOW for a saturated detector
                    overflow.append(well_id(row_index, col))
                    continue
                values[well_id(row_index, col)] = number
            index += 1

        # the block's own End Time sits below its grid
        block_meta = dict(meta)
        for look in range(index, min(index + 6, len(rows))):
            if _text(rows[look][0]) == _KEY_END:
                block_meta[_KEY_END] = _first_value(rows[look])
                break
        blocks.append((block_meta, values, tuple(overflow)))
        meta = {k: v for k, v in meta.items() if k in (_KEY_PLATE, _KEY_DATE)}
    return blocks


def read_spark(
    path: Union[str, Path],
    *,
    names: Optional[Sequence[Optional[str]]] = None,
    require_metadata: bool = True,
) -> List[SparkRead]:
    """Every measurement in one Spark export, in workbook order.

    ``names`` gives each read a short id (``["read1", "read2"]``); it is padded
    with None, so naming only the first few reads is fine. Set
    ``require_metadata=False`` to also read bare ``<>`` grids that carry no
    Spark header - a hand-made sheet, say.
    """
    path = Path(path)
    workbook = load_workbook(path, data_only=True, read_only=True)
    try:
        reads: List[SparkRead] = []
        for worksheet in workbook.worksheets:
            for meta, values, overflow in _parse_sheet(
                worksheet, path, require_metadata
            ):
                reads.append(
                    SparkRead(
                        source=path,
                        sheet=worksheet.title,
                        values=values,
                        meta=meta,
                        overflow_wells=overflow,
                    )
                )
    finally:
        workbook.close()

    if not reads:
        raise SparkParseError(
            f"{path.name}: no Spark result grid found "
            "(expected a '<>' plate grid under a 'Mode'/'Part of Plate' header)"
        )
    if names is not None:
        reads = [
            SparkRead(
                source=read.source,
                sheet=read.sheet,
                values=read.values,
                meta=read.meta,
                name=names[i] if i < len(names) else None,
                overflow_wells=read.overflow_wells,
            )
            for i, read in enumerate(reads)
        ]
    return reads


def read_spark_frame(
    sources: Union[str, Path, Iterable[Union[str, Path]], Dict[str, Any]],
    *,
    require_metadata: bool = True,
) -> pd.DataFrame:
    """Long frame of every measured well across one or more Spark exports.

    ``sources`` is a path, an iterable of paths, or a mapping that names the
    reads you care about::

        read_spark_frame({"before": "read3.xlsx",              # first sheet
                          "after": ("read4.xlsx", "Result sheet (2)")})

    A mapping value may be a path (its first result sheet), a
    ``(path, sheet)`` pair, or a ``(path, sheet, index)`` triple when one sheet
    holds several blocks.
    """
    frames: List[pd.DataFrame] = []
    if isinstance(sources, dict):
        for name, spec in sources.items():
            path, sheet, index = _split_spec(spec)
            reads = read_spark(path, require_metadata=require_metadata)
            chosen = _select(reads, sheet, index, name)
            frames.append(
                SparkRead(
                    source=chosen.source,
                    sheet=chosen.sheet,
                    values=chosen.values,
                    meta=chosen.meta,
                    name=name,
                    overflow_wells=chosen.overflow_wells,
                ).to_frame()
            )
    else:
        paths = [sources] if isinstance(sources, (str, Path)) else list(sources)
        for path in paths:
            for read in read_spark(path, require_metadata=require_metadata):
                frames.append(read.to_frame())
    return pd.concat(frames, ignore_index=True)


def _split_spec(spec) -> Tuple[Union[str, Path], Optional[str], Optional[int]]:
    if isinstance(spec, (str, Path)):
        return spec, None, None
    spec = list(spec)
    path = spec[0]
    sheet = spec[1] if len(spec) > 1 else None
    index = spec[2] if len(spec) > 2 else None
    return path, sheet, index


def _select(
    reads: Sequence[SparkRead], sheet: Optional[str], index: Optional[int], name: str
) -> SparkRead:
    matches = [r for r in reads if sheet is None or r.sheet == sheet]
    if not matches:
        raise SparkParseError(
            f"read '{name}': no sheet named {sheet!r}; "
            f"available: {sorted({r.sheet for r in reads})}"
        )
    if index is not None:
        return matches[index]
    return matches[0]


def drop_duplicate_reads(
    frame: pd.DataFrame, *, keys: Sequence[str] = ("start_time", "part_of_plate")
) -> pd.DataFrame:
    """Keep one copy of each measurement.

    Spark exports routinely re-include an earlier read in a later file, so the
    same measurement arrives twice under two names. Two reads with the same
    start time over the same plate area are the same measurement; the first one
    seen wins.
    """
    first = frame.drop_duplicates(subset=list(keys))[["read", *keys]]
    kept = set(first["read"])
    return frame[frame["read"].isin(kept)].reset_index(drop=True)


def read_summary(frame: pd.DataFrame) -> pd.DataFrame:
    """One row per read: what was measured, when, over which wells."""
    grouped = frame.groupby("read", sort=False)
    summary = grouped.agg(
        source_file=("source_file", "first"),
        sheet=("sheet", "first"),
        part_of_plate=("part_of_plate", "first"),
        start_time=("start_time", "first"),
        integration_time_ms=("integration_time_ms", "first"),
        temperature_c=("temperature_c", "first"),
        n_wells=("value", "size"),
        min_value=("value", "min"),
        median_value=("value", "median"),
        max_value=("value", "max"),
    )
    return summary.reset_index()
