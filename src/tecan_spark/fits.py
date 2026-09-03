"""Fitting a dose-response, and what the number it returns is actually worth.

A titration of a molecular glue against a recruitment readout gives a sigmoid in
log concentration, and the usual thing to pull out of it is the midpoint. This
module fits the four-parameter logistic (Hill) curve

    y(x) = bottom + (top - bottom) / (1 + (EC50 / x) ** hill)

and reports EC50 with a confidence interval.

**That midpoint is an EC50, not a Kd**, and the distance between the two is not
a technicality:

* An EC50 equals a dissociation constant only when the compound is in large
  excess over its targets, binding is 1:1, the system is at equilibrium, and the
  signal is proportional to complex. A lysate assay controls none of those - the
  protein concentrations here are not even known.
* A glue has *two* interfaces and forms a ternary complex, so its dose-response
  is governed by two dissociation constants plus a cooperativity term. One
  titration cannot separate them.
* Above the optimum a glue re-saturates its two partners separately and the
  signal falls again - the hook effect. A logistic has no term for that, so
  points past the peak drag the fit if they are left in.

So :func:`fit_hill` returns EC50 and calls it that. Treat it as an apparent
potency under these exact conditions - a number to compare compounds *on this
plate* with, not a binding constant.

`bounded` on the result is the honest warning flag: it is True when the curve
never resolved a bottom plateau, which means the midpoint sits at or below the
lowest dose tested and the fit is extrapolating into concentrations nobody
measured.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import Optional, Sequence, Tuple

import numpy as np
import pandas as pd


def hill(x, bottom: float, top: float, ec50: float, slope: float):
    """Four-parameter logistic in linear concentration units."""
    x = np.asarray(x, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return bottom + (top - bottom) / (1.0 + (ec50 / x) ** slope)


@dataclass
class HillFit:
    """The fit, its uncertainty, and whether it is worth believing."""

    ec50: float
    bottom: float
    top: float
    slope: float
    stderr: dict = field(repr=False)
    ec50_ci: Tuple[float, float] = (np.nan, np.nan)
    r_squared: float = np.nan
    n_points: int = 0
    x_range: Tuple[float, float] = (np.nan, np.nan)
    bounded: bool = False
    excluded: int = 0
    note: str = ""

    @property
    def span(self) -> float:
        """How far the curve travels - a window of 1 is no dose-response at all."""
        return self.top - self.bottom

    def curve(self, x=None, *, n: int = 200):
        """Smooth (x, y) for drawing, over the fitted range unless given x."""
        if x is None:
            low, high = self.x_range
            x = np.logspace(np.log10(low), np.log10(high), n)
        x = np.asarray(x, dtype=float)
        return x, hill(x, self.bottom, self.top, self.ec50, self.slope)

    def summary(self) -> pd.Series:
        low, high = self.ec50_ci
        return pd.Series({
            "EC50 (uM)": self.ec50,
            "CI low": low,
            "CI high": high,
            "bottom": self.bottom,
            "top": self.top,
            "hill slope": self.slope,
            "R^2": self.r_squared,
            "n points": self.n_points,
            "at/below lowest dose": self.bounded,
        })


def fit_hill(
    x: Sequence[float],
    y: Sequence[float],
    *,
    drop_above: Optional[float] = None,
    fix_bottom: Optional[float] = None,
    fix_top: Optional[float] = None,
) -> HillFit:
    """Fit a Hill curve to (concentration, response) pairs.

    `drop_above` removes doses above a concentration before fitting, which is how
    to keep a hook effect from bending the whole curve; the number dropped is
    reported on the result rather than left implicit.

    `fix_bottom` / `fix_top` pin a plateau the data does not reach on its own -
    for a saturated titration, pinning the bottom to the no-drug ratio (1.0) is
    the difference between a fit and a guess. Both are still reported.

    Fitting is done on log10 EC50, because EC50 spans decades and a linear
    parameterisation makes the optimiser step badly across them.
    """
    from scipy.optimize import curve_fit

    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    keep = np.isfinite(x) & np.isfinite(y) & (x > 0)
    excluded = 0
    if drop_above is not None:
        dropped = keep & (x > drop_above)
        excluded = int(dropped.sum())
        keep &= ~dropped
    x, y = x[keep], y[keep]
    if x.size < 4:
        raise ValueError(f"a four-parameter fit needs at least 4 points, got {x.size}")

    lo, hi = float(x.min()), float(x.max())
    bottom0 = float(np.min(y)) if fix_bottom is None else float(fix_bottom)
    top0 = float(np.max(y)) if fix_top is None else float(fix_top)
    # start at the dose whose response is nearest halfway up
    half = bottom0 + 0.5 * (top0 - bottom0)
    ec50_0 = float(x[np.argmin(np.abs(y - half))])

    free = [name for name, fixed in (("bottom", fix_bottom), ("top", fix_top))
            if fixed is None] + ["log_ec50", "slope"]

    def model(xx, *values):
        params = dict(zip(free, values))
        return hill(xx,
                    params.get("bottom", bottom0),
                    params.get("top", top0),
                    10.0 ** params["log_ec50"],
                    params["slope"])

    start, lower, upper = [], [], []
    for name in free:
        if name == "bottom":
            start.append(bottom0); lower.append(-np.inf); upper.append(np.inf)
        elif name == "top":
            start.append(top0); lower.append(-np.inf); upper.append(np.inf)
        elif name == "log_ec50":
            # allow two decades either side: enough to show a runaway fit as one
            start.append(np.log10(ec50_0))
            lower.append(np.log10(lo) - 2); upper.append(np.log10(hi) + 2)
        else:
            start.append(1.0); lower.append(0.1); upper.append(10.0)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        popt, pcov = curve_fit(model, x, y, p0=start, bounds=(lower, upper),
                               maxfev=20000)

    fitted = dict(zip(free, popt))
    errors = dict(zip(free, np.sqrt(np.diag(pcov))))
    ec50 = 10.0 ** fitted["log_ec50"]
    log_err = errors["log_ec50"]
    ci = (10.0 ** (fitted["log_ec50"] - 1.96 * log_err),
          10.0 ** (fitted["log_ec50"] + 1.96 * log_err))

    residual = y - model(x, *popt)
    total = y - y.mean()
    r2 = float(1 - residual @ residual / (total @ total)) if total.any() else np.nan

    bottom = fitted.get("bottom", bottom0)
    top = fitted.get("top", top0)
    # plain Python scalars throughout: these end up in tables, JSON and `is`
    # comparisons, and a numpy bool quietly fails all three
    bounded = bool(ec50 <= lo)
    note = ""
    if bounded:
        note = (f"EC50 sits at or below the lowest dose tested ({lo:g}); "
                "the titration bounds the potency rather than measuring it")
    return HillFit(ec50=float(ec50), bottom=float(bottom), top=float(top),
                   slope=float(fitted["slope"]),
                   stderr={k: float(v) for k, v in errors.items()},
                   ec50_ci=(float(ci[0]), float(ci[1])), r_squared=r2,
                   n_points=int(x.size), x_range=(lo, hi), bounded=bounded,
                   excluded=excluded, note=note)


def fit_table(fits: dict) -> pd.DataFrame:
    """Several fits side by side, one row each."""
    return pd.DataFrame({name: fit.summary() for name, fit in fits.items()}).T


def plot_fit(ax, fit: HillFit, points: Optional[pd.DataFrame] = None, *,
             x: str = "x", y: str = "y", color: str = "#2a78d6",
             label: Optional[str] = None, show_ec50: bool = True):
    """Draw the fitted curve, the observations, and where the midpoint landed."""
    curve_x, curve_y = fit.curve()
    ax.plot(curve_x, curve_y, color=color, linewidth=1.8, zorder=3,
            label=label or "Hill fit")
    if points is not None:
        ax.scatter(points[x], points[y], s=18, color=color, alpha=0.55,
                   linewidths=0, zorder=2, label="wells")
    if show_ec50 and np.isfinite(fit.ec50):
        ax.axvline(fit.ec50, color=color, linestyle=":", linewidth=1.2, zorder=1)
        mid = fit.bottom + 0.5 * fit.span
        ax.annotate(f"EC50 {fit.ec50:.3g} µM", (fit.ec50, mid),
                    textcoords="offset points", xytext=(6, 0),
                    fontsize=8, color=color, va="center")
    ax.set_xscale("log")
    return ax
