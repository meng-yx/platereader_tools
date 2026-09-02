"""Turn a plate map into a per-well table and join Spark reads onto it.

``plate_map_editor.to_long`` gives one row per (well, component group), which is
the right shape for a file format and the wrong shape for analysis: a well of
this assay is one observation described by *several* groups at once (a Bait, a
Lysate, a Drug). :func:`plate_map_frame` pivots the groups into columns so a
well is a single row::

    well  row  col  treatment        Bait  Bait_conc  Lysate       Lysate_conc  Drug  Drug_conc
    A1    A    1    lysate titration VHL   0.5        N-Nluc-CDO1  100.0        NaN   NaN

An unassigned group is NaN rather than absent, so ``Drug_conc.fillna(0)``
distinguishes "no drug" from "drug at 0" only where the map itself does.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

import pandas as pd

from plate_map_editor import ROW_LABELS, groups, read_xlsx, well_id

PlateMap = Union[str, Path, Dict[str, Any]]


def _state(source: PlateMap) -> Dict[str, Any]:
    if isinstance(source, dict):
        return source
    return read_xlsx(source)


def _column(group: str, suffix: str = "") -> str:
    """'Carbon source' -> 'Carbon_source'; Excel-legal group names may have spaces."""
    base = re.sub(r"\s+", "_", group.strip())
    return f"{base}{suffix}"


def plate_map_frame(
    source: PlateMap, *, keep_empty: bool = False, units: bool = False
) -> pd.DataFrame:
    """One row per well, with one pair of columns per component group.

    ``keep_empty`` includes wells the map says nothing about (useful when a read
    covers more of the plate than the map does). ``units`` adds a ``<group>_unit``
    column per group.
    """
    state = _state(source)
    n_rows, n_cols = state["rows"], state["cols"]
    group_names = groups(state)
    unit_of = {
        (c["group"], c["name"]): c.get("unit") or None for c in state["components"]
    }
    stock_of = {
        (c["group"], c["name"]): c.get("stock") for c in state["components"]
    }

    records: List[Dict[str, Any]] = []
    for r in range(n_rows):
        for c in range(n_cols):
            record: Dict[str, Any] = {
                "well": well_id(r, c),
                "row": ROW_LABELS[r],
                "col": c + 1,
                "treatment": state["treatment"][r][c],
            }
            filled = record["treatment"] is not None
            for group in group_names:
                layer = state["layers"].get(group)
                name = layer["comp"][r][c] if layer else None
                conc = layer["conc"][r][c] if layer else None
                record[_column(group)] = name
                record[_column(group, "_conc")] = conc
                if units:
                    record[_column(group, "_unit")] = unit_of.get((group, name))
                    record[_column(group, "_stock")] = stock_of.get((group, name))
                filled = filled or name is not None or conc is not None
            if filled or keep_empty:
                records.append(record)

    columns = ["well", "row", "col", "treatment"]
    for group in group_names:
        columns += [_column(group), _column(group, "_conc")]
        if units:
            columns += [_column(group, "_unit"), _column(group, "_stock")]
    return pd.DataFrame.from_records(records, columns=columns)


def merge_reads(
    reads: pd.DataFrame,
    plate_map: PlateMap,
    *,
    how: str = "left",
    warn_unmapped: bool = True,
    **frame_kwargs,
) -> pd.DataFrame:
    """Join a long read frame onto a plate map, well by well.

    Rows are the reads' rows: every measured well survives, whether or not the
    map describes it. When ``warn_unmapped`` is set, measured wells the map says
    nothing about are reported - almost always a sign that the read and the map
    are of different plates.
    """
    map_frame = plate_map_frame(plate_map, **frame_kwargs)
    merged = reads.merge(
        map_frame.drop(columns=["row", "col"]), on="well", how=how, validate="m:1"
    )
    if warn_unmapped:
        describing = [c for c in map_frame.columns if c not in ("well", "row", "col")]
        unmapped = merged.loc[merged[describing].isna().all(axis=1), "well"].unique()
        if len(unmapped):
            print(
                f"note: {len(unmapped)} measured well(s) are not described by the "
                f"plate map: {', '.join(sorted(unmapped)[:12])}"
                f"{' ...' if len(unmapped) > 12 else ''}"
            )
    return merged


def block(
    frame: pd.DataFrame,
    treatment: Optional[str] = None,
    *,
    cols: Optional[Sequence[int]] = None,
    rows: Optional[Sequence[str]] = None,
    reads: Optional[Sequence[str]] = None,
) -> pd.DataFrame:
    """One experimental block: a treatment label and/or an explicit well window.

    A plate map's treatment label is the intended way to name a block; ``cols``
    and ``rows`` are the fallback for a block whose label was never filled in.
    """
    out = frame
    if treatment is not None:
        out = out[out["treatment"] == treatment]
    if cols is not None:
        out = out[out["col"].isin(list(cols))]
    if rows is not None:
        out = out[out["row"].isin(list(rows))]
    if reads is not None:
        out = out[out["read"].isin(list(reads))]
    return out.reset_index(drop=True)
