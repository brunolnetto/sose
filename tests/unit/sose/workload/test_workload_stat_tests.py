"""#906: the pure-Python reference distributions, pinned to published table values."""
from __future__ import annotations

import math

import pytest

from sose.workload import stat_tests as st

# Upper-tail critical values of chi-square(df) (NIST/SEMATECH e-Handbook, table 1.3.6.7.4).
CHI2_CRITICAL = [
    (1, 0.05, 3.841), (1, 0.01, 6.635), (2, 0.05, 5.991), (5, 0.01, 15.086),
    (10, 0.05, 18.307), (10, 0.01, 23.209), (30, 0.05, 43.773), (100, 0.05, 124.342),
    (100, 0.01, 135.807),
]


@pytest.mark.parametrize("df, alpha, critical", CHI2_CRITICAL)
def test_the_chi_square_tail_matches_the_published_critical_values(df, alpha, critical):
    assert st.chi2_sf(critical, df) == pytest.approx(alpha, rel=2e-3)
    assert st.chi2_cdf(critical, df) == pytest.approx(1 - alpha, rel=2e-4)


def test_the_chi_square_tail_has_closed_forms_and_edges():
    # df = 2 is exponential: P(X >= x) = exp(-x / 2).
    for x in (0.1, 1.0, 7.5, 40.0):
        assert st.chi2_sf(x, 2) == pytest.approx(math.exp(-x / 2), rel=1e-12)
    assert st.chi2_sf(0.0, 3) == 1.0 and st.chi2_sf(-1.0, 3) == 1.0
    # Large df (a pooled index of dispersion): the median is near df (1 - 2/(9 df))^3.
    df = 1599
    assert st.chi2_sf(df * (1 - 2 / (9 * df)) ** 3, df) == pytest.approx(0.5, abs=1e-3)
    assert st.chi2_two_sided(df, df) == pytest.approx(1.0, abs=0.02)
    with pytest.raises(ValueError):
        st.chi2_sf(1.0, 0)


@pytest.mark.parametrize("k, mu, cdf", [
    # Poisson cumulative probabilities (CRC Standard Probability and Statistics Tables).
    (0, 1.0, 0.367879), (2, 5.0, 0.124652), (5, 5.0, 0.615961), (9, 5.0, 0.968172),
    (15, 10.0, 0.951260), (4, 10.0, 0.029253),
])
def test_the_poisson_cdf_matches_the_tables(k, mu, cdf):
    assert st.poisson_cdf(k, mu) == pytest.approx(cdf, abs=1e-6)
    assert st.poisson_sf(k + 1, mu) == pytest.approx(1 - cdf, abs=1e-6)


def test_the_two_sided_poisson_test_doubles_the_smaller_tail():
    assert st.poisson_two_sided(10, 5.0) == pytest.approx(2 * (1 - 0.968172), abs=1e-6)
    assert st.poisson_two_sided(1, 5.0) == pytest.approx(2 * 0.040428, abs=1e-6)
    assert st.poisson_two_sided(5, 5.0) == 1.0
    assert st.poisson_cdf(-1, 5.0) == 0.0 and st.poisson_sf(0, 5.0) == 1.0
    # A large pooled count stays accurate: 3 sd below the mean is a 0.27% two-sided event.
    mu = 40_000.0
    assert st.poisson_two_sided(round(mu - 3 * mu ** 0.5), mu) == pytest.approx(0.0027, rel=0.05)
    for call in (lambda: st.poisson_cdf(1, 0.0), lambda: st.poisson_sf(1, -1.0)):
        with pytest.raises(ValueError):
            call()


def test_the_incomplete_gamma_functions_are_complementary_and_refuse_bad_input():
    for a, x in ((0.5, 0.2), (3.0, 2.0), (3.0, 9.0), (250.0, 260.0)):
        assert st.gamma_p(a, x) + st.gamma_q(a, x) == pytest.approx(1.0, abs=1e-12)
    assert st.gamma_p(2.0, 0.0) == 0.0 and st.gamma_q(2.0, 0.0) == 1.0
    for call in (lambda: st.gamma_p(0.0, 1.0), lambda: st.gamma_q(1.0, -1.0)):
        with pytest.raises(ValueError):
            call()


# Two-sided critical values of the one-sample KS statistic (Massey 1951, table 1).
KS_CRITICAL = [(5, 0.05, 0.565), (5, 0.01, 0.669), (10, 0.05, 0.410), (10, 0.01, 0.490),
               (15, 0.05, 0.338), (15, 0.01, 0.404), (20, 0.05, 0.294), (20, 0.01, 0.356)]


@pytest.mark.parametrize("n, alpha, critical", KS_CRITICAL)
def test_the_dkw_bound_is_conservative_at_the_published_ks_critical_values(n, alpha, critical):
    bound = st.dkw_bound(n, critical)
    assert alpha <= bound <= 2.5 * alpha  # never below the exact tail, and not far above


def test_the_ks_statistic_and_the_bound_edges():
    uniform = lambda x: min(max(x, 0.0), 1.0)
    assert st.ks_statistic([0.5], uniform) == 0.5
    assert st.ks_statistic([0.1, 0.4, 0.7], uniform) == pytest.approx(max(1/3 - 0.1, 0.4 - 1/3, 0.7 - 2/3,
                                                                          2/3 - 0.4, 1 - 0.7, 0.1))
    assert st.dkw_bound(10, 0.0) == 1.0
    for call in (lambda: st.ks_statistic([], uniform), lambda: st.dkw_bound(0, 0.1)):
        with pytest.raises(ValueError):
            call()


def test_the_normal_quantile_matches_the_tables():
    assert st.normal_quantile(0.975) == pytest.approx(1.959964, abs=1e-6)
    assert st.normal_quantile(0.9) == pytest.approx(1.281552, abs=1e-6)
    assert st.normal_quantile(0.995) == pytest.approx(2.575829, abs=1e-6)
    assert st.normal_quantile(0.5) == pytest.approx(0.0, abs=1e-9)
    with pytest.raises(ValueError):
        st.normal_quantile(1.0)
