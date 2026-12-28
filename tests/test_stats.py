import math
import random

import pytest

from stp.stats import binom_cdf, cp_lower, cp_upper, ltt_threshold, naive_threshold

# reference values from scipy.stats.beta / binom (scipy 1.x)
CP = [(0, 100, 0.05, 0.029513049607039925, 0.0),
      (3, 200, 0.05, 0.03830970849856934, 0.00410061333506991),
      (10, 150, 0.01, 0.12978713232533842, 0.027994543031159096),
      (50, 500, 0.001, 0.1479132353511814, 0.06307917298035294)]


@pytest.mark.parametrize("k,n,d,up,lo", CP)
def test_clopper_pearson_matches_scipy(k, n, d, up, lo):
    assert cp_upper(k, n, d) == pytest.approx(up, abs=1e-9)
    assert cp_lower(k, n, d) == pytest.approx(lo, abs=1e-9)


def test_binom_cdf_matches_scipy():
    assert binom_cdf(0, 100, 0.05) == pytest.approx(0.005920529220334023, rel=1e-9)
    assert binom_cdf(3, 200, 0.05) == pytest.approx(0.009048376396101461, rel=1e-9)
    assert binom_cdf(10, 150, 0.05) == pytest.approx(0.8677846258766052, rel=1e-9)


def test_ltt_stops_at_first_failing_threshold():
    # 100 cases at score 3 without error, 100 at score 2 with 30 errors, 100 at score 1 without error
    scores = [3.0] * 100 + [2.0] * 100 + [1.0] * 100
    errors = [0] * 100 + [1] * 30 + [0] * 70 + [0] * 100
    t = ltt_threshold(scores, errors, alpha=0.05, delta=0.05)
    assert t["threshold"] == 3.0 and t["n_auto"] == 100 and t["errors"] == 0
    # at alpha 10 % the naive rule takes all three blocks (pooled rate 30/300 = 10 %); LTT stops before the bad block
    assert naive_threshold(scores, errors, 0.10)["threshold"] == 1.0
    assert ltt_threshold(scores, errors, 0.10, 0.05)["threshold"] == 3.0


def test_ltt_returns_inf_when_nothing_is_safe():
    t = ltt_threshold([1.0] * 20, [0] * 20, alpha=0.05, delta=0.05)   # 20 clean cases cannot show <= 5 %
    assert t["threshold"] == math.inf and t["n_auto"] == 0


def test_ltt_controls_error_on_synthetic_scores():
    """Over many calibration sets the true error of the chosen threshold exceeds alpha in <= delta of runs."""
    def true_err(t):  # error probability falls with score; scores uniform on 0..9
        ps = [0.3 - 0.03 * s for s in range(10)]
        sel = [p for s, p in enumerate(ps) if s >= t]
        return sum(sel) / len(sel) if sel else 0.0
    rng = random.Random(0)
    violations = 0
    for _ in range(300):
        sc = [float(rng.randrange(10)) for _ in range(400)]
        er = [int(rng.random() < 0.3 - 0.03 * s) for s in sc]
        t = ltt_threshold(sc, er, 0.05, 0.05)["threshold"]
        violations += t != math.inf and true_err(t) > 0.05
    assert violations / 300 <= 0.05
