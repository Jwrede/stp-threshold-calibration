"""Measurement: accuracy, threshold calibration over repeated splits, new-product traffic, drift monitors."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path

from . import classify
from .policies import CALLS, POLICIES, decide
from .stats import ltt_threshold, naive_threshold, samples_needed
from . import monitor

ALPHAS = [0.02, 0.05, 0.10]
DELTA = 0.05
SPLITS = 1000
SEED = 20261228


def load(mode: str = "replay") -> tuple[list[dict], dict, dict]:
    items = classify.items()
    recs = {run: classify.classify_all(run, mode=mode) for run in classify.RUNS}
    usd = {}
    for run, by in recs.items():
        all_r = [r for rs in by.values() for r in rs]
        usd[run] = sum(r["cost_usd"] or 0 for r in all_r) / len(all_r)
    table = {}
    for p in POLICIES:
        rows = []
        for it in items:
            proc, score = decide(p, recs["haiku"][it["id"]], recs["sonnet"][it["id"]])
            rows.append({"id": it["id"], "pool": it["pool"], "label": it["label"], "process": proc,
                         "score": score, "error": int(proc != it["label"])})
        table[p] = rows
    return items, table, {"usd_per_call": usd, "recs": recs}


def fixed_top(scores):
    finite = [s for s in scores if s != -math.inf]
    return max(finite) if finite else math.inf


def rate(k, n):
    return round(k / n, 4) if n else None


def evaluate_split(rows_cal, population, alpha):
    """Thresholds from a calibration sample, judged on the whole population of 720 messages.

    The 720 known-process messages are the population; a calibration sample is a random half of
    them. A rule fails in a split when the error rate of its threshold on the population (the
    rate production traffic drawn from it would have) exceeds the target.
    """
    sc = [r["score"] for r in rows_cal]
    er = [r["error"] for r in rows_cal]
    out = {}
    thresholds = {"fixed_top": fixed_top(sc),
                  "naive": naive_threshold(sc, er, alpha)["threshold"],
                  "ltt": ltt_threshold(sc, er, alpha, DELTA)["threshold"]}
    for name, t in thresholds.items():
        auto = [r for r in population if r["score"] >= t]
        k = sum(r["error"] for r in auto)
        out[name] = {"stp": len(auto) / len(population), "err": (k / len(auto)) if auto else 0.0,
                     "violated": int(bool(auto) and k / len(auto) > alpha), "none": int(not auto)}
    return out


def calibration_study(table):
    res = {}
    for p, rows in table.items():
        known = [r for r in rows if r["pool"] == "known"]
        rng = random.Random(SEED)
        acc = {a: {m: {"stp": 0.0, "err": 0.0, "violated": 0, "none": 0} for m in ("fixed_top", "naive", "ltt")}
               for a in ALPHAS}
        for _ in range(SPLITS):
            cal = rng.sample(known, len(known) // 2)
            for a in ALPHAS:
                for m, v in evaluate_split(cal, known, a).items():
                    for key in v:
                        acc[a][m][key] += v[key]
        res[p] = {str(a): {m: {"mean_stp": round(v["stp"] / SPLITS, 4),
                                "mean_error_of_auto": round(v["err"] / max(1, SPLITS - v["none"]), 4),
                                "share_splits_error_above_alpha": round(v["violated"] / SPLITS, 4),
                                "share_splits_no_auto": round(v["none"] / SPLITS, 4)}
                            for m, v in acc[a].items()}
                  for a in ALPHAS}
    return res


def deployed_thresholds(table):
    """Threshold calibrated on all 720 known-process messages, as one would deploy it."""
    out = {}
    for p, rows in table.items():
        known = [r for r in rows if r["pool"] == "known"]
        new = [r for r in rows if r["pool"] == "new_product"]
        sc = [r["score"] for r in known]
        er = [r["error"] for r in known]
        out[p] = {}
        for a in ALPHAS:
            t = ltt_threshold(sc, er, a, DELTA)
            auto_new = [r for r in new if r["score"] >= t["threshold"]]
            out[p][str(a)] = {
                "threshold": t["threshold"] if t["threshold"] != math.inf else None,
                "stp_known": rate(t["n_auto"], len(known)), "errors_cal": t["errors"],
                "upper_bound_error": round(t["upper"], 4) if t["upper"] is not None else None,
                "new_product_auto_routed": rate(len(auto_new), len(new)),
            }
    return out


def accuracy(table, usd):
    out = {}
    for p, rows in table.items():
        known = [r for r in rows if r["pool"] == "known"]
        new = [r for r in rows if r["pool"] == "new_product"]
        cost = sum(usd[m] * n for m, n in CALLS[p].items())
        out[p] = {"accuracy_known": rate(sum(1 - r["error"] for r in known), len(known)),
                  "known_sent_to_other": rate(sum(r["process"] == "other" for r in known), len(known)),
                  "new_product_sent_to_other": rate(sum(r["process"] == "other" for r in new), len(new)),
                  "usd_per_1000_messages": round(cost * 1000, 2)}
    return out


def sample_sizes():
    """Auto-processed calibration cases needed to certify alpha with 80 % probability (delta 0.05)."""
    out = {}
    for p in (0.01, 0.025, 0.035):
        out[str(p)] = {str(a): samples_needed(p, a, DELTA) if p < a else None for a in ALPHAS}
    return out


def run(out_dir: Path, mode: str = "replay") -> dict:
    items, table, meta = load(mode)
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "decisions.jsonl", "w") as f:
        for p, rows in table.items():
            for r in rows:
                f.write(json.dumps({"policy": p, **{k: (None if v == -math.inf else v) for k, v in r.items()}}) + "\n")
    resolved = sorted({m for by in meta["recs"].values() for rs in by.values() for r in rs for m in r["resolved_models"]})
    summary = {
        "items": {"known": sum(i["pool"] == "known" for i in items),
                  "new_product": sum(i["pool"] == "new_product" for i in items)},
        "models": resolved,
        "llm_calls": sum(len(rs) for by in meta["recs"].values() for rs in by.values()),
        "llm_cost_usd": round(sum(r["cost_usd"] or 0 for by in meta["recs"].values() for rs in by.values() for r in rs), 2),
        "delta": DELTA, "splits": SPLITS,
        "accuracy": accuracy(table, meta["usd_per_call"]),
        "calibration": calibration_study(table),
        "deployed": deployed_thresholds(table),
        "samples_needed": sample_sizes(),
        "monitoring": monitor.study(table),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    return summary
