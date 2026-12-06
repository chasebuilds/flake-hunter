"""Small, exact statistics with no dependencies: beta posteriors, Fisher's exact test, Jaccard.

Everything here is deterministic and pure. The incomplete beta function uses the Lentz
continued fraction from Numerical Recipes (section 6.4); quantiles are found by bisection,
which is slow in theory and plenty fast for a few thousand calls.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Sequence

_EPS = 3e-16
_TINY = 1e-300


def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > _TINY else _TINY)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > _TINY else _TINY)
        c = 1.0 + aa / c
        c = c if abs(c) > _TINY else _TINY
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > _TINY else _TINY)
        c = 1.0 + aa / c
        c = c if abs(c) > _TINY else _TINY
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < _EPS:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a, b): the CDF of Beta(a, b) at x."""
    if a <= 0 or b <= 0:
        raise ValueError("beta parameters must be positive")
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    ln_front = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                + a * math.log(x) + b * math.log1p(-x))
    front = math.exp(ln_front)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


@functools.lru_cache(maxsize=4096)
def beta_ppf(q: float, a: float, b: float) -> float:
    """Quantile of Beta(a, b): the x with I_x(a, b) = q, to about 1e-12."""
    if not 0.0 <= q <= 1.0:
        raise ValueError("quantile must be in [0, 1]")
    if q == 0.0:
        return 0.0
    if q == 1.0:
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if betainc(a, b, mid) < q:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-13:
            break
    return (lo + hi) / 2.0


def beta_posterior(k: int, n: int, a0: float, b0: float, level: float = 0.90
                   ) -> tuple[float, float, float]:
    """Posterior mean and equal-tailed credible interval for a rate after k events in n trials.

    Prior Beta(a0, b0); posterior Beta(a0 + k, b0 + n - k).
    """
    if k < 0 or n < 0 or k > n:
        raise ValueError("need 0 <= k <= n")
    a, b = a0 + k, b0 + (n - k)
    tail = (1.0 - level) / 2.0
    return a / (a + b), beta_ppf(tail, a, b), beta_ppf(1.0 - tail, a, b)


def log_comb(n: int, k: int) -> float:
    """log C(n, k) via lgamma; -inf when k > n."""
    if k < 0 or k > n:
        return float("-inf")
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def fisher_exact(a: int, b: int, c: int, d: int) -> float:
    """Two-sided Fisher exact p-value for the 2x2 table [[a, b], [c, d]].

    Sums the hypergeometric probabilities of every table with the same margins that is no
    more likely than the observed one (the convention R and SciPy use), with a 1e-7
    relative tolerance for ties.
    """
    if min(a, b, c, d) < 0:
        raise ValueError("counts must be non-negative")
    r1, r2, c1 = a + b, c + d, a + c
    n = r1 + r2
    if n == 0 or r1 == 0 or r2 == 0 or c1 == 0 or c1 == n:
        return 1.0
    lo, hi = max(0, c1 - r2), min(r1, c1)
    base = log_comb(n, c1)

    def logp(x: int) -> float:
        return log_comb(r1, x) + log_comb(r2, c1 - x) - base

    observed = logp(a)
    cutoff = observed + math.log1p(1e-7)
    total = 0.0
    for x in range(lo, hi + 1):
        lp = logp(x)
        if lp <= cutoff:
            total += math.exp(lp)
    return min(1.0, total)


def bonferroni(p: float, m: int) -> float:
    """Bonferroni-adjusted p-value for one of m comparisons, capped at 1."""
    return min(1.0, p * max(1, m))


def min_expected(a: int, b: int, c: int, d: int) -> float:
    """Smallest expected cell count of a 2x2 table under independence (0 if a margin is 0)."""
    n = a + b + c + d
    if n == 0:
        return 0.0
    rows, cols = (a + b, c + d), (a + c, b + d)
    return min(r * c_ / n for r in rows for c_ in cols)


def jaccard(x: set[int] | frozenset[int], y: set[int] | frozenset[int]) -> float:
    """|x & y| / |x | y|, and 0 for two empty sets."""
    union = len(x | y)
    return len(x & y) / union if union else 0.0


def median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2.0


def quantile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolation quantile (type 7, the NumPy and R default)."""
    if not values:
        return None
    if not 0.0 <= q <= 1.0:
        raise ValueError("q must be in [0, 1]")
    s = sorted(values)
    pos = (len(s) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)
