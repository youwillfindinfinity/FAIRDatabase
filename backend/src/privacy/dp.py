"""Differentially private means with the Laplace mechanism. Pure: no database, no Flask.

Definitions to read (this module asserts none of their numbers): Dwork and Roth 2014, "The Algorithmic Foundations of
Differential Privacy", Foundations and Trends in Theoretical Computer Science 9(3-4), pp. 211-407: Definition 2.4
(epsilon-differential privacy), Definition 3.1 (l1-sensitivity), Theorem 3.6 (the Laplace mechanism adds Laplace noise of
scale sensitivity/epsilon) and Corollary 3.15 (k-fold composition: the epsilons of several releases add up).

Neighbouring relation. Dwork and Roth state their definitions for databases that differ by adding or removing one record.
The guarantee here is for the REPLACE-ONE relation with a PUBLIC row count N: two datasets of the same size N that differ
in one person's row. That is a different (and for a fixed N, the natural) relation; it is what the sensitivity below
assumes. If the number of rows were itself secret, this guarantee would not cover it.

What is released: the mean of each chosen column over all N rows. Each cell is first made to lie in the PUBLIC bounds
[lo, hi]: an empty or non-finite cell counts as the middle of the range, (lo + hi) / 2, and every value is then clipped to
[lo, hi]. The mean of N such values changes by at most (hi - lo) / N when one row is replaced, so the noise scale is
(hi - lo) / (N * epsilon_column). Because empty cells are replaced rather than dropped, the number of rows stays public and
the sensitivity does not depend on how many cells are empty. The bounds must be chosen without looking at the data (the
platform proposes the plausible range of the standard term). The release as a whole spends ``epsilon``: it is split
equally over the columns (basic composition).

epsilon: the smaller it is, the more noise and the more privacy. With epsilon the probability of any output can change
by at most a factor e^epsilon when one person's value is replaced; epsilon 1 is a factor of about 2.7, epsilon 10 about
22,000. The expected absolute error of a Laplace release is exactly its scale.

Noise source: the inverse CDF of the Laplace distribution applied to uniform numbers from the operating-system random
source (``secrets.SystemRandom``), not a seeded generator. Tests pass their own generator.

Limits (the page says so): this is textbook Laplace noise on floating-point numbers, which is not safe against attacks on
the least significant bits (Mironov 2012, "On Significance of the Least Significant Bits for Differential Privacy",
ACM CCS, pp. 650-661), whatever the random source; one analyst releasing the same mean twice spends epsilon twice (the
platform counts it only against an enrolled dataset's budget); and nothing here protects the rows of a dataset that is
shared, only the released means.
"""
from __future__ import annotations

import math
import numbers
import secrets
from dataclasses import dataclass

import numpy as np

__all__ = ["EPSILON_MIN", "EPSILON_MAX", "MAX_COLUMNS", "MAX_BOUND", "DPError", "parse_epsilon", "parse_bounds",
           "Release", "release_means", "laplace_noise", "expected_error", "error_curve", "e_to_the"]

EPSILON_MIN = 0.1
EPSILON_MAX = 10.0
MAX_COLUMNS = 12
MAX_BOUND = 1e12


class DPError(ValueError):
    """The request cannot be a valid release; the message is a fixed plain sentence."""


def parse_epsilon(value, minimum=EPSILON_MIN, maximum=EPSILON_MAX) -> float:
    try:
        x = float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        raise DPError(f"Epsilon must be a number between {minimum:g} and {maximum:g}.") from None
    if not math.isfinite(x) or x < minimum or x > maximum:
        raise DPError(f"Epsilon must be a number between {minimum:g} and {maximum:g}.")
    return x


def parse_bounds(low, high):
    try:
        lo, hi = float(str(low).strip().replace(",", ".")), float(str(high).strip().replace(",", "."))
    except (TypeError, ValueError):
        raise DPError("The lower and upper bound must be numbers.") from None
    if not (math.isfinite(lo) and math.isfinite(hi)) or abs(lo) > MAX_BOUND or abs(hi) > MAX_BOUND or not lo < hi:
        raise DPError("The lower bound must be below the upper bound, and both must be ordinary numbers.")
    return lo, hi


@dataclass(frozen=True)
class Release:
    column: str
    n: int                    # the public row count N
    true_mean: float          # of the imputed and clipped values, shown to the owner of the data only
    noisy_mean: float
    scale: float              # Laplace scale = expected absolute error
    epsilon: float            # this column's share
    clipped: int              # how many values lay outside the bounds
    imputed: int = 0          # how many empty or non-finite cells counted as the middle of the range


def expected_error(n, lo, hi, epsilon) -> float:
    """Expected absolute error of a Laplace-noised mean of n values in [lo, hi] at ``epsilon``."""
    if n <= 0:
        raise DPError("There are no values to release a mean of.")
    return (hi - lo) / (n * epsilon)


def error_curve(n, lo, hi, columns, epsilons) -> list:
    """``[(epsilon, expected absolute error)]`` when ``epsilon`` is split over ``columns`` columns."""
    return [(e, expected_error(n, lo, hi, e / columns)) for e in epsilons]


def e_to_the(epsilon) -> float:
    """The factor by which one person can change the probability of an output: e^epsilon."""
    return math.exp(epsilon)


ERROR_TABLE_EPSILONS = (0.1, 0.2, 0.5, 1, 2, 3, 5, 7, 10)     # the same list the diagram's script draws


def error_table(n, lo, hi, columns) -> list:
    """``[(epsilon of the whole release, expected error)]`` for the diagram's text table; [] when the numbers are unusable
    (the same formula as the drawing: the error of one column when epsilon is shared over ``columns``)."""
    try:
        lo, hi = parse_bounds(lo, hi)
        return [(e, expected_error(n, lo, hi, e / max(int(columns), 1))) for e in ERROR_TABLE_EPSILONS]
    except (DPError, TypeError, ValueError):
        return []


def laplace_noise(scale, rng=None) -> float:
    """One Laplace(0, scale) draw by the inverse CDF. ``rng`` needs a ``random()`` method returning a float in [0, 1);
    the default is the operating-system source."""
    rng = rng if rng is not None else secrets.SystemRandom()
    while True:
        u = rng.random() - 0.5                      # in [-0.5, 0.5)
        inside = 1.0 - 2.0 * abs(u)
        if inside > 0.0:                            # u == -0.5 would be log(0): draw again
            return -scale * math.copysign(1.0, u) * math.log(inside)


def release_means(columns, epsilon, n, rng=None) -> list:
    """Noisy means over the public row count ``n``.

    ``columns`` maps a name to ``(values, lo, hi)``; ``values`` are the numbers found in the column (at most ``n``). The
    ``n - len(values)`` rows without a usable number, and any non-finite value, count as the middle of the range.

    A column with no finite value at all is refused ("has no numbers"). That is a pre-check on the owner's own data,
    made before anything is drawn; it is not part of the released output and says nothing about other datasets."""
    if not columns or len(columns) > MAX_COLUMNS:
        raise DPError(f"Choose between 1 and {MAX_COLUMNS} columns.")
    epsilon = parse_epsilon(epsilon)
    if not isinstance(n, numbers.Integral) or isinstance(n, bool) or n <= 0:
        raise DPError("There are no rows to release a mean of.")
    n = int(n)
    share = epsilon / len(columns)
    out = []
    for name, (values, lo, hi) in columns.items():
        lo, hi = parse_bounds(lo, hi)
        try:
            data = np.asarray(list(values), dtype=float)
        except (TypeError, ValueError):
            raise DPError("A chosen column has a value that is not a number.") from None
        if data.size > n:
            raise DPError("A chosen column has more values than the dataset has rows.")
        finite = data[np.isfinite(data)]
        if finite.size == 0:
            raise DPError("A chosen column has no numbers.")
        imputed = n - int(finite.size)
        clipped = int(((finite < lo) | (finite > hi)).sum())
        filled = np.concatenate([np.clip(finite, lo, hi), np.full(imputed, (lo + hi) / 2.0)])
        scale = expected_error(n, lo, hi, share)
        mean = float(filled.mean())
        out.append(Release(name, n, mean, mean + laplace_noise(scale, rng), scale, share, clipped, imputed))
    return out
