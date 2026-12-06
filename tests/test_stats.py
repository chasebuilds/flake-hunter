"""Statistics against closed forms and hand-computed values."""

import math
import random
from fractions import Fraction

import pytest

from flake_hunter import stats


def fisher_reference(a, b, c, d):
    """Exact two-sided Fisher p with Fractions: sum P(table) over tables with P <= P(observed)."""
    r1, r2, c1 = a + b, c + d, a + c
    n = r1 + r2
    total = math.comb(n, c1)

    def prob(x):
        return Fraction(math.comb(r1, x) * math.comb(r2, c1 - x), total)

    obs = prob(a)
    lo, hi = max(0, c1 - r2), min(r1, c1)
    return float(sum(prob(x) for x in range(lo, hi + 1) if prob(x) <= obs))


# ---- incomplete beta: closed forms ----

@pytest.mark.parametrize("x", [0.001, 0.01, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99])
@pytest.mark.parametrize("b", [1, 2, 5, 49.5])
def test_betainc_a1_closed_form(x, b):
    # I_x(1, b) = 1 - (1 - x)^b
    assert stats.betainc(1, b, x) == pytest.approx(1 - (1 - x) ** b, rel=1e-10, abs=1e-14)


@pytest.mark.parametrize("x", [0.01, 0.2, 0.5, 0.8, 0.99])
@pytest.mark.parametrize("a", [0.5, 1, 3, 10])
def test_betainc_b1_closed_form(x, a):
    # I_x(a, 1) = x^a
    assert stats.betainc(a, 1, x) == pytest.approx(x ** a, rel=1e-10)


@pytest.mark.parametrize("x", [0.1, 0.3, 0.5, 0.7])
def test_betainc_2_2(x):
    # I_x(2, 2) = 3x^2 - 2x^3
    assert stats.betainc(2, 2, x) == pytest.approx(3 * x**2 - 2 * x**3, rel=1e-12)


@pytest.mark.parametrize("x", [0.05, 0.3, 0.5, 0.95])
def test_betainc_half_half_is_arcsine(x):
    # I_x(1/2, 1/2) = (2/pi) asin(sqrt x)
    assert stats.betainc(0.5, 0.5, x) == pytest.approx(2 / math.pi * math.asin(math.sqrt(x)),
                                                         rel=1e-9)


@pytest.mark.parametrize("a,b,x", [(2, 3, 0.4), (0.5, 49.5, 0.02), (30.5, 400, 0.07),
                                   (7, 7, 0.5), (1.5, 0.7, 0.9)])
def test_betainc_symmetry(a, b, x):
    assert stats.betainc(a, b, x) == pytest.approx(1 - stats.betainc(b, a, 1 - x), abs=1e-12)


def test_betainc_bounds_and_errors():
    assert stats.betainc(2, 3, 0) == 0.0
    assert stats.betainc(2, 3, 1) == 1.0
    assert stats.betainc(2, 3, -1) == 0.0
    with pytest.raises(ValueError):
        stats.betainc(0, 1, 0.5)
    with pytest.raises(ValueError):
        stats.betainc(1, -2, 0.5)


def test_betainc_binomial_identity():
    # P(X >= k) for X ~ Bin(n, p) equals I_p(k, n - k + 1)
    n, p, k = 20, 0.3, 7
    tail = sum(math.comb(n, j) * p**j * (1 - p) ** (n - j) for j in range(k, n + 1))
    assert stats.betainc(k, n - k + 1, p) == pytest.approx(tail, rel=1e-12)


# ---- quantiles ----

@pytest.mark.parametrize("q", [0.05, 0.25, 0.5, 0.75, 0.95])
@pytest.mark.parametrize("b", [1, 4, 49.5])
def test_beta_ppf_a1_closed_form(q, b):
    assert stats.beta_ppf(q, 1, b) == pytest.approx(1 - (1 - q) ** (1 / b), abs=1e-11)


@pytest.mark.parametrize("q", [0.05, 0.5, 0.95])
@pytest.mark.parametrize("a", [0.5, 2, 9])
def test_beta_ppf_b1_closed_form(q, a):
    assert stats.beta_ppf(q, a, 1) == pytest.approx(q ** (1 / a), abs=1e-11)


@pytest.mark.parametrize("a,b,q", [(3, 5, 0.1), (0.5, 49.5, 0.05), (120.5, 330, 0.95),
                                   (2, 2, 0.5), (0.5, 0.5, 0.3)])
def test_beta_ppf_inverts_betainc(a, b, q):
    assert stats.betainc(a, b, stats.beta_ppf(q, a, b)) == pytest.approx(q, abs=1e-10)


def test_beta_ppf_edges_and_errors():
    assert stats.beta_ppf(0, 2, 3) == 0.0
    assert stats.beta_ppf(1, 2, 3) == 1.0
    assert stats.beta_ppf(0.5, 4, 4) == pytest.approx(0.5, abs=1e-12)
    with pytest.raises(ValueError):
        stats.beta_ppf(1.5, 1, 1)


# ---- the posterior used for the flake score ----

def test_posterior_mean_hand_computed():
    # prior Beta(0.5, 49.5); 10 flakes in 200 runs -> Beta(10.5, 239.5), mean 10.5 / 250
    mean, lo, hi = stats.beta_posterior(10, 200, 0.5, 49.5)
    assert mean == pytest.approx(0.042)
    assert lo < mean < hi


def test_posterior_with_no_data_is_the_prior():
    mean, lo, hi = stats.beta_posterior(0, 0, 0.5, 49.5)
    assert mean == pytest.approx(0.01)
    assert lo == pytest.approx(stats.beta_ppf(0.05, 0.5, 49.5))
    assert hi == pytest.approx(stats.beta_ppf(0.95, 0.5, 49.5))


def test_posterior_uniform_prior_closed_form():
    # Beta(1, 1) prior, 0 of n -> Beta(1, n + 1); upper 95% = 1 - 0.05^(1/(n+1))
    mean, lo, hi = stats.beta_posterior(0, 9, 1, 1)
    assert mean == pytest.approx(1 / 11)
    assert hi == pytest.approx(1 - 0.05 ** (1 / 10), abs=1e-10)
    assert lo == pytest.approx(1 - 0.95 ** (1 / 10), abs=1e-10)


@pytest.mark.parametrize("k,n", [(0, 10), (1, 10), (5, 10), (10, 10), (3, 400), (120, 400)])
def test_posterior_interval_contains_mean(k, n):
    mean, lo, hi = stats.beta_posterior(k, n, 0.5, 49.5)
    assert 0 <= lo < mean < hi <= 1


def test_more_data_narrows_the_interval():
    _, lo1, hi1 = stats.beta_posterior(5, 50, 0.5, 49.5)
    _, lo2, hi2 = stats.beta_posterior(50, 500, 0.5, 49.5)
    assert hi2 - lo2 < hi1 - lo1


def test_shrinkage_ranks_small_samples_below_strong_evidence():
    small = stats.beta_posterior(1, 3, 0.5, 49.5)[0]
    strong = stats.beta_posterior(40, 400, 0.5, 49.5)[0]
    assert small < strong


@pytest.mark.parametrize("k,n", [(-1, 5), (6, 5), (0, -1)])
def test_posterior_rejects_bad_counts(k, n):
    with pytest.raises(ValueError):
        stats.beta_posterior(k, n, 1, 1)


def test_level_changes_width():
    _, lo90, hi90 = stats.beta_posterior(8, 100, 0.5, 49.5, 0.90)
    _, lo99, hi99 = stats.beta_posterior(8, 100, 0.5, 49.5, 0.99)
    assert lo99 < lo90 and hi99 > hi90


# ---- Fisher exact ----

def test_fisher_lady_tasting_tea():
    # [[3, 1], [1, 3]]: table probabilities 1, 16, 36, 16, 1 (of 70); two-sided = 34/70
    assert stats.fisher_exact(3, 1, 1, 3) == pytest.approx(34 / 70, rel=1e-12)


def test_fisher_extreme_tea():
    # [[4, 0], [0, 4]]: two-sided = 2/70
    assert stats.fisher_exact(4, 0, 0, 4) == pytest.approx(2 / 70, rel=1e-12)


def test_fisher_hand_computed_small():
    # [[1, 0], [0, 1]]: both tables have probability 1/2 -> p = 1
    assert stats.fisher_exact(1, 0, 0, 1) == pytest.approx(1.0)
    # [[2, 0], [0, 2]]: probs 1/6, 4/6, 1/6 -> p = 2/6
    assert stats.fisher_exact(2, 0, 0, 2) == pytest.approx(1 / 3, rel=1e-12)


@pytest.mark.parametrize("table", [(0, 0, 0, 0), (5, 0, 3, 0), (0, 4, 0, 7), (3, 4, 0, 0),
                                   (0, 0, 2, 9)])
def test_fisher_degenerate_margins_give_one(table):
    assert stats.fisher_exact(*table) == 1.0


def test_fisher_rejects_negative():
    with pytest.raises(ValueError):
        stats.fisher_exact(-1, 2, 3, 4)


_rng = random.Random(20261206)
TABLES = [tuple(_rng.randrange(0, 25) for _ in range(4)) for _ in range(60)]


@pytest.mark.parametrize("table", TABLES, ids=lambda t: "-".join(map(str, t)))
def test_fisher_matches_exact_fraction_reference(table):
    assert stats.fisher_exact(*table) == pytest.approx(fisher_reference(*table), rel=1e-9,
                                                       abs=1e-15)


@pytest.mark.parametrize("table", TABLES[:15], ids=lambda t: "-".join(map(str, t)))
def test_fisher_is_symmetric_under_transpose_and_swap(table):
    a, b, c, d = table
    p = stats.fisher_exact(a, b, c, d)
    assert stats.fisher_exact(a, c, b, d) == pytest.approx(p, rel=1e-9)
    assert stats.fisher_exact(c, d, a, b) == pytest.approx(p, rel=1e-9)


def test_fisher_large_counts_are_finite():
    p = stats.fisher_exact(120, 80, 2, 300)
    assert 0 <= p < 1e-40


# ---- helpers ----

@pytest.mark.parametrize("p,m,want", [(0.01, 1, 0.01), (0.01, 24, 0.24), (0.2, 7, 1.0),
                                      (0.0, 5, 0.0), (0.03, 0, 0.03)])
def test_bonferroni(p, m, want):
    assert stats.bonferroni(p, m) == pytest.approx(want)


def test_min_expected():
    # [[10, 10], [10, 10]] -> every expected cell is 10
    assert stats.min_expected(10, 10, 10, 10) == pytest.approx(10)
    # rows 5/95, cols 10/90 -> smallest is 5 * 10 / 100 = 0.5
    assert stats.min_expected(1, 4, 9, 86) == pytest.approx(0.5)
    assert stats.min_expected(0, 0, 0, 0) == 0.0


@pytest.mark.parametrize("x,y,want", [({1, 2, 3}, {2, 3, 4}, 0.5), ({1}, {1}, 1.0),
                                      ({1}, {2}, 0.0), (set(), set(), 0.0),
                                      ({1, 2, 3, 4}, {1, 2}, 0.5)])
def test_jaccard(x, y, want):
    assert stats.jaccard(x, y) == pytest.approx(want)


@pytest.mark.parametrize("values,want", [([3, 1, 2], 2), ([4, 1, 3, 2], 2.5), ([7], 7), ([], None)])
def test_median(values, want):
    assert stats.median(values) == want


@pytest.mark.parametrize("q,want", [(0, 1), (1, 5), (0.5, 3), (0.25, 2), (0.75, 4), (0.1, 1.4)])
def test_quantile_type7(q, want):
    assert stats.quantile([5, 1, 3, 2, 4], q) == pytest.approx(want)


def test_quantile_errors():
    assert stats.quantile([], 0.5) is None
    with pytest.raises(ValueError):
        stats.quantile([1], 1.5)


def test_log_comb():
    assert math.exp(stats.log_comb(10, 3)) == pytest.approx(120)
    assert stats.log_comb(3, 5) == float("-inf")
