"""Does the guarantee still hold in production? Two monitors on a simulated message stream.

The 720 known-process messages stand for the population of production traffic. The threshold is
calibrated on a random half of them (a sample of that population, as in a real calibration), and
production traffic is drawn with replacement from all 720. In drift streams, from message DRIFT_AT on, a share of the
traffic changes. Two scenarios:

new_products:      a share of messages is about the new virtual/disposable card products the router
                   has no process for (correct route: a person).
transfer_incident: 80 % of all messages come from the transfer-related processes, as during an
                   outage of bank transfers; these are the processes the router confuses most.

audit monitor:   a random AUDIT_RATE of auto-processed messages is checked by a person; alarm when
                 the one-sided 99 % lower bound of the error rate over the last AUDIT_WINDOW audits
                 exceeds alpha.
manual monitor:  no labels needed; alarm when the 99.9 % lower bound of the share of messages that did
                 not go straight through, over the last MANUAL_WINDOW messages, exceeds the 99 % upper
                 bound of that share on the calibration half.
"""

from __future__ import annotations

import random
import statistics
from functools import lru_cache

from .stats import cp_lower, cp_upper, ltt_threshold

POLICY = "haiku+sonnet"
ALPHA = 0.10
DELTA = 0.05
STREAM = 9000
DRIFT_AT = 3000
SCENARIOS = {"new_products_5pct": ("new_products", 0.05), "new_products_15pct": ("new_products", 0.15),
             "transfer_incident_80pct": ("transfer_incident", 0.80)}
AUDIT_RATE = 0.10
AUDIT_WINDOW = 150
AUDIT_MIN = 30
AUDIT_DELTA = 0.01
MANUAL_WINDOW = 500
MANUAL_DELTA = 0.001
MANUAL_EVERY = 50
SEEDS = 200
SPLIT_SEED = 1


def split(rows):
    known = [r for r in rows if r["pool"] == "known"]
    new = [r for r in rows if r["pool"] == "new_product"]
    idx = list(range(len(known)))
    random.Random(SPLIT_SEED).shuffle(idx)
    half = len(idx) // 2
    return [known[i] for i in idx[:half]], known, new


def calibrate(cal):
    t = ltt_threshold([r["score"] for r in cal], [r["error"] for r in cal], ALPHA, DELTA)
    manual = sum(r["score"] < t["threshold"] for r in cal)
    # the calibration share is itself an estimate from a few hundred messages: compare against its upper bound
    return t["threshold"], cp_upper(manual, len(cal), 0.01)


def drift_pool(scenario, known, new):
    if scenario == "new_products":
        return new
    return [r for r in known if "transfer" in r["label"]]


def make_stream(base, drift, seed, share):
    """List of (row, audited, drifted) in arrival order; audited only matters for auto-processed rows."""
    rng = random.Random(seed)
    out = []
    for i in range(STREAM):
        drifted = i >= DRIFT_AT and rng.random() < share
        row = rng.choice(drift) if drifted else rng.choice(base)
        out.append((row, rng.random() < AUDIT_RATE, drifted))
    return out


@lru_cache(maxsize=None)
def critical_k(n: int, delta: float, rate: float) -> int:
    """Smallest k with cp_lower(k, n, delta) > rate (n + 1 if none). cp_lower grows with k."""
    lo, hi = 0, n + 1
    while lo < hi:
        mid = (lo + hi) // 2
        if mid <= n and cp_lower(mid, n, delta) > rate:
            hi = mid
        else:
            lo = mid + 1
    return lo


def audit_alarm(stream, threshold, alpha=ALPHA):
    """Index of the message whose audit raised the alarm, or None."""
    window = []
    for i, (row, audited, _) in enumerate(stream):
        if row["score"] >= threshold and audited:
            window.append(row["error"])
            if len(window) > AUDIT_WINDOW:
                window.pop(0)
            if len(window) >= AUDIT_MIN and sum(window) >= critical_k(len(window), AUDIT_DELTA, alpha):
                return i
    return None


def manual_alarm(stream, threshold, baseline):
    manual = [int(row["score"] < threshold) for row, _, _ in stream]
    k_crit = critical_k(MANUAL_WINDOW, MANUAL_DELTA, baseline)
    for i in range(MANUAL_WINDOW - 1, len(stream), MANUAL_EVERY):
        if sum(manual[i - MANUAL_WINDOW + 1:i + 1]) >= k_crit:
            return i
    return None


def silent_errors(stream, threshold, until):
    """Wrong straight-through decisions on drifted messages between drift point and alarm (or stream end)."""
    end = len(stream) if until is None else until + 1
    return sum(1 for row, _, d in stream[DRIFT_AT:end] if d and row["score"] >= threshold and row["error"])


def _summ(delays, n):
    found = [d for d in delays if d is not None]
    return {"detected": round(len(found) / n, 4),
            "median_delay_messages": statistics.median(found) if found else None,
            "p90_delay_messages": sorted(found)[int(0.9 * (len(found) - 1))] if found else None}


def study(table) -> dict:
    rows = table[POLICY]
    cal, test, new = split(rows)   # test = all known messages (the population)
    threshold, baseline = calibrate(cal)
    out = {"policy": POLICY, "alpha": ALPHA, "threshold": threshold, "manual_share_bound": round(baseline, 4),
           "stream": STREAM, "drift_at": DRIFT_AT, "seeds": SEEDS, "audit_rate": AUDIT_RATE,
           "audit_window": AUDIT_WINDOW, "manual_window": MANUAL_WINDOW}
    fa_audit = fa_manual = 0
    for s in range(SEEDS):
        st = make_stream(test, new, 10_000 + s, 0.0)
        fa_audit += audit_alarm(st, threshold) is not None
        fa_manual += manual_alarm(st, threshold, baseline) is not None
    out["no_drift"] = {"false_alarm_audit": round(fa_audit / SEEDS, 4), "false_alarm_manual": round(fa_manual / SEEDS, 4)}
    out["drift"] = {}
    for name, (scenario, share) in SCENARIOS.items():
        pool = drift_pool(scenario, test, new)
        d_a, d_m, err_a, err_m, auto_err = [], [], [], [], []
        for s in range(SEEDS):
            st = make_stream(test, pool, 20_000 + s, share)
            post = [r for r, _, _ in st[DRIFT_AT:] if r["score"] >= threshold]
            auto_err.append(sum(r["error"] for r in post) / len(post) if post else 0.0)
            a, m = audit_alarm(st, threshold), manual_alarm(st, threshold, baseline)
            # alarms before the drift starts count as false alarms, not as detections
            a = a - DRIFT_AT if a is not None and a >= DRIFT_AT else None
            m = m - DRIFT_AT if m is not None and m >= DRIFT_AT else None
            d_a.append(a)
            d_m.append(m)
            err_a.append(silent_errors(st, threshold, None if a is None else a + DRIFT_AT))
            err_m.append(silent_errors(st, threshold, None if m is None else m + DRIFT_AT))
        out["drift"][name] = {
            "error_of_auto_after_drift": round(statistics.mean(auto_err), 4),
            "audit": {**_summ(d_a, SEEDS), "median_wrong_auto_before_alarm": statistics.median(err_a)},
            "manual": {**_summ(d_m, SEEDS), "median_wrong_auto_before_alarm": statistics.median(err_m)},
        }
    return out
