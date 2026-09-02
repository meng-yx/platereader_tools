"""The two ratios this assay is read out with.

Raw luminescence is not comparable across wells: it scales with how much lysate
and substrate landed in the well. Two normalisations make it comparable, and
both are ratios of a well to a *matched* well:

* :func:`signal_to_background` - drug well over the no-drug well that shares
  everything else (same lysate, same bait, same concentrations). This is the
  fold-induction the assay is designed to report.
* :func:`fold_change` - the same well after over before, when a read was taken
  on both sides of adding the drug. It cancels well-to-well loading differences
  outright, at the cost of needing two reads.
"""

from __future__ import annotations

from typing import Callable, Optional, Sequence, Union

import numpy as np
import pandas as pd

Mask = Union[pd.Series, Callable[[pd.DataFrame], pd.Series]]


def _mask(frame: pd.DataFrame, background: Mask) -> pd.Series:
    series = background(frame) if callable(background) else background
    series = pd.Series(series, index=frame.index).fillna(False).astype(bool)
    return series


def signal_to_background(
    frame: pd.DataFrame,
    *,
    background: Mask,
    by: Sequence[str],
    value: str = "value",
    out: str = "sb_ratio",
    background_column: str = "background",
    agg: str = "mean",
) -> pd.DataFrame:
    """Divide each well by the mean of its matched background wells.

    ``by`` names the columns that make two wells comparable - everything held
    constant between a treated well and its control. Background wells get a
    ratio too (near 1 by construction), which is the cheapest read on how noisy
    the control set is.

    Groups with no background well get NaN rather than silently borrowing
    another group's control.
    """
    out_frame = frame.copy()
    is_background = _mask(out_frame, background)
    controls = out_frame.loc[is_background]
    if controls.empty:
        raise ValueError("no background wells selected")

    reference = (
        controls.groupby(list(by), dropna=False)[value].agg(agg).rename(background_column)
    )
    out_frame = out_frame.merge(
        reference, left_on=list(by), right_index=True, how="left"
    )
    denominator = out_frame[background_column].replace(0, np.nan)
    out_frame[out] = out_frame[value] / denominator
    return out_frame


def fold_change(
    frame: pd.DataFrame,
    *,
    before: str,
    after: str,
    read_column: str = "read",
    value: str = "value",
    on: str = "well",
    out: str = "fold_change",
    keep: Optional[Sequence[str]] = None,
) -> pd.DataFrame:
    """``after / before`` for each well, as one row per well.

    Returns the *after* read's rows with a ``fold_change`` column added, so the
    plate-map columns come along; wells missing from either read are dropped.
    """
    reads = frame[frame[read_column].isin([before, after])]
    wide = reads.pivot_table(index=on, columns=read_column, values=value, aggfunc="mean")
    missing = [name for name in (before, after) if name not in wide.columns]
    if missing:
        raise KeyError(f"read(s) not in frame: {missing}")
    ratio = (wide[after] / wide[before].replace(0, np.nan)).rename(out)

    result = frame[frame[read_column] == after].merge(
        ratio, left_on=on, right_index=True, how="inner"
    )
    result = result.rename(columns={value: f"{value}_{after}"})
    result[f"{value}_{before}"] = result[on].map(wide[before])
    if keep is not None:
        result = result[list(keep) + [out]]
    return result.reset_index(drop=True)


def summarise(
    frame: pd.DataFrame,
    *,
    by: Sequence[str],
    value: str,
    ) -> pd.DataFrame:
    """mean / sd / n of ``value`` over each combination of ``by``."""
    grouped = frame.groupby(list(by), dropna=False)[value]
    out = grouped.agg(mean="mean", sd="std", n="size").reset_index()
    out["sem"] = out["sd"] / np.sqrt(out["n"].clip(lower=1))
    return out
