"""Binomial tail bounds and threshold selection with an error guarantee (no scipy needed)."""

from __future__ import annotations

import math


def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p)."""
    if k < 0:
        return 0.0
    if k >= n or p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 0.0
    lp, lq = math.log(p), math.log1p(-p)
    terms = [math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq
             for i in range(k + 1)]
    m = max(terms)
    return min(1.0, math.exp(m) * sum(math.exp(t - m) for t in terms))


def cp_upper(k: int, n: int, delta: float) -> float:
    """One-sided Clopper-Pearson upper bound: true rate <= bound with probability >= 1 - delta."""
    if n == 0:
        return 1.0
    if k >= n:
        return 1.0
    lo, hi = k / n, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if binom_cdf(k, n, mid) > delta:
            lo = mid
        else:
            hi = mid
    return hi


def cp_lower(k: int, n: int, delta: float) -> float:
    """One-sided Clopper-Pearson lower bound: true rate >= bound with probability >= 1 - delta."""
    if k == 0 or n == 0:
        return 0.0
    lo, hi = 0.0, k / n
    for _ in range(80):
        mid = (lo + hi) / 2
        if 1.0 - binom_cdf(k - 1, n, mid) > delta:   # P(X >= k | mid)
            hi = mid
        else:
            lo = mid
    return lo


def candidates(scores: list[float]) -> list[float]:
    """Thresholds from strict to permissive: every distinct finite score, highest first."""
    return sorted({s for s in scores if s != -math.inf}, reverse=True)


def auto_stats(scores, errors, t):
    n = k = 0
    for s, e in zip(scores, errors):
        if s >= t:
            n += 1
            k += e
    return n, k


def ltt_threshold(scores: list[float], errors: list[int], alpha: float, delta: float) -> dict:
    """Learn-then-Test with fixed-sequence testing (Angelopoulos et al. 2021).

    For each threshold t, from strict to permissive, test H0: error rate among cases with
    score >= t is above alpha, with the exact binomial p-value P(X <= k | n, alpha). Stop at the
    first threshold that cannot reject H0. The last rejected threshold controls the error rate of
    auto-processed cases at alpha with probability >= 1 - delta, provided production cases come
    from the same distribution as the calibration cases.
    """
    chosen = {"threshold": math.inf, "n_auto": 0, "errors": 0, "upper": None}
    for t in candidates(scores):
        n, k = auto_stats(scores, errors, t)
        if binom_cdf(k, n, alpha) > delta:
            break
        chosen = {"threshold": t, "n_auto": n, "errors": k, "upper": cp_upper(k, n, delta)}
    return chosen


def naive_threshold(scores: list[float], errors: list[int], alpha: float) -> dict:
    """The usual practice: most permissive threshold whose calibration error rate is <= alpha."""
    chosen = {"threshold": math.inf, "n_auto": 0, "errors": 0}
    for t in candidates(scores):
        n, k = auto_stats(scores, errors, t)
        if n and k / n <= alpha:
            chosen = {"threshold": t, "n_auto": n, "errors": k}
    return chosen


def pass_probability(p: float, n: int, alpha: float, delta: float) -> float:
    """Probability that n auto-processed calibration cases with true error p certify alpha."""
    # the test passes when k <= k_max, the largest k with binom_cdf(k, n, alpha) <= delta
    k_max = -1
    while binom_cdf(k_max + 1, n, alpha) <= delta:
        k_max += 1
    return binom_cdf(k_max, n, p) if k_max >= 0 else 0.0


def samples_needed(p: float, alpha: float, delta: float, power: float = 0.8, step: int = 10,
                   limit: int = 20000) -> int | None:
    """Smallest n (multiple of step) of auto-processed calibration cases that certifies alpha with the
    given probability when the true error among them is p."""
    for n in range(step, limit + 1, step):
        if pass_probability(p, n, alpha, delta) >= power:
            return n
    return None
