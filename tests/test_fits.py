"""Dose-response fitting: recover a known curve, and refuse to oversell a bad one."""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("scipy")

from tecan_spark.fits import HillFit, fit_hill, fit_table, hill

DOSES = np.array([0.078125, 0.15625, 0.3125, 0.625, 1.25, 2.5, 5.0, 10.0])
TRUTH = dict(bottom=1.0, top=6.0, ec50=0.8, slope=1.4)


def test_hill_is_the_textbook_curve():
    assert hill(TRUTH["ec50"], **TRUTH) == pytest.approx(3.5)      # halfway up
    assert hill(1e-9, **TRUTH) == pytest.approx(1.0, abs=1e-6)     # bottom asymptote
    assert hill(1e9, **TRUTH) == pytest.approx(6.0, abs=1e-6)      # top asymptote


def test_recovers_the_parameters_it_was_given():
    fit = fit_hill(DOSES, hill(DOSES, **TRUTH))
    assert fit.ec50 == pytest.approx(TRUTH["ec50"], rel=0.02)
    assert fit.top == pytest.approx(TRUTH["top"], rel=0.02)
    assert fit.slope == pytest.approx(TRUTH["slope"], rel=0.05)
    assert fit.r_squared > 0.999
    assert fit.n_points == len(DOSES)


def test_the_confidence_interval_covers_the_truth_under_noise():
    rng = np.random.default_rng(0)
    inside = 0
    for _ in range(20):
        noisy = hill(DOSES, **TRUTH) + rng.normal(0, 0.08, DOSES.shape)
        fit = fit_hill(DOSES, noisy)
        inside += fit.ec50_ci[0] <= TRUTH["ec50"] <= fit.ec50_ci[1]
    assert inside >= 15, f"CI covered the truth only {inside}/20 times"


def test_a_saturated_titration_is_flagged():
    """The midpoint below the lowest dose means the data never constrained it."""
    saturated = hill(DOSES, bottom=1.0, top=8.0, ec50=0.005, slope=1.2)
    fit = fit_hill(DOSES, saturated)
    assert fit.bounded is True
    assert "lowest dose" in fit.note


def test_a_resolved_titration_is_not_flagged():
    assert fit_hill(DOSES, hill(DOSES, **TRUTH)).bounded is False


def test_drop_above_removes_hook_points_and_counts_them():
    hooked = np.append(hill(DOSES[:-1], **TRUTH), 3.0)     # a dip at the top dose
    loose = fit_hill(DOSES, hooked)
    tight = fit_hill(DOSES, hooked, drop_above=5.0)
    assert tight.excluded == 1
    assert loose.excluded == 0
    assert tight.r_squared > loose.r_squared
    assert tight.ec50 == pytest.approx(TRUTH["ec50"], rel=0.02)


def test_pinning_a_plateau_holds_it():
    fit = fit_hill(DOSES, hill(DOSES, **TRUTH), fix_bottom=1.0, fix_top=6.0)
    assert (fit.bottom, fit.top) == (1.0, 6.0)
    assert fit.ec50 == pytest.approx(TRUTH["ec50"], rel=0.02)


def test_pinning_the_bottom_rescues_a_runaway_fit():
    """Without a bottom plateau in the data the free fit wanders; pinning it,
    which S/B justifies because a control over its own controls is 1, does not."""
    y = hill(DOSES, bottom=1.0, top=7.7, ec50=0.09, slope=1.7)
    free, pinned = fit_hill(DOSES, y), fit_hill(DOSES, y, fix_bottom=1.0)
    width = lambda f: f.ec50_ci[1] / max(f.ec50_ci[0], 1e-300)
    assert width(pinned) < width(free)
    assert pinned.ec50 == pytest.approx(0.09, rel=0.05)


def test_too_few_points_raises():
    with pytest.raises(ValueError, match="at least 4 points"):
        fit_hill([1, 2, 3], [1, 2, 3])


def test_nonpositive_doses_are_dropped_not_fitted():
    """A zero dose has no place on a log axis; it must not reach the optimiser."""
    x = np.concatenate([[0.0], DOSES])
    y = np.concatenate([[1.0], hill(DOSES, **TRUTH)])
    assert fit_hill(x, y).n_points == len(DOSES)


def test_span_and_curve():
    fit = fit_hill(DOSES, hill(DOSES, **TRUTH))
    assert fit.span == pytest.approx(5.0, rel=0.02)
    x, y = fit.curve(n=50)
    assert len(x) == len(y) == 50
    assert y[0] < y[-1]                       # rises across the fitted range


def test_fit_table_lines_fits_up():
    fits = {"a": fit_hill(DOSES, hill(DOSES, **TRUTH)),
            "b": fit_hill(DOSES, hill(DOSES, bottom=1, top=4, ec50=2.0, slope=1.0))}
    table = fit_table(fits)
    assert list(table.index) == ["a", "b"]
    assert table.loc["b", "EC50 (uM)"] > table.loc["a", "EC50 (uM)"]
