"""Routing policies: which process a message goes to and how much the router trusts that answer.

Each policy turns the recorded answers for one message into (process, score, calls). A message is
processed automatically ("dark processing", straight-through) when score >= threshold. A message
routed to "other" never goes straight through; a person handles it.
"""

from __future__ import annotations

import math
from collections import Counter

VERBAL = {"high": 2, "medium": 1, "low": 0}

POLICIES = {
    "haiku-verbal": "Haiku once, score = its stated confidence (3 levels)",
    "haiku-vote3": "Haiku three times, majority process, score = agreeing answers and stated confidence",
    "sonnet-verbal": "Sonnet once (effort low), score = its stated confidence",
    "haiku+sonnet": "Haiku once and Sonnet once, Sonnet's process, score = agreement and Sonnet's confidence",
    "haiku3+sonnet": "Haiku three times and Sonnet once, Sonnet's process, score = Haiku answers agreeing with Sonnet and Sonnet's confidence",
}

# USD per call is taken from the recordings; calls per message per policy:
CALLS = {"haiku-verbal": {"haiku": 1}, "haiku-vote3": {"haiku": 3}, "sonnet-verbal": {"sonnet": 1},
         "haiku+sonnet": {"haiku": 1, "sonnet": 1}, "haiku3+sonnet": {"haiku": 3, "sonnet": 1}}


def _out(rec):
    return rec["output"]["process"], VERBAL[rec["output"]["confidence"]]


def decide(policy: str, haiku: list[dict], sonnet: list[dict]) -> tuple[str, float]:
    if policy == "haiku-verbal":
        proc, score = _out(haiku[0])
    elif policy == "sonnet-verbal":
        proc, score = _out(sonnet[0])
    elif policy == "haiku-vote3":
        answers = [_out(r) for r in haiku]
        counts = Counter(p for p, _ in answers)
        top = max(counts.values())
        # majority; on a three-way tie the first answer wins
        proc = next(p for p, _ in answers if counts[p] == top)
        conf = min(c for p, c in answers if p == proc)
        score = top * 3 + conf          # 3..11
    elif policy == "haiku+sonnet":
        hp, hc = _out(haiku[0])
        sp, sc = _out(sonnet[0])
        proc = sp
        score = (3 if hp == sp else 0) + sc   # 0..5
    elif policy == "haiku3+sonnet":
        sp, sc = _out(sonnet[0])
        proc = sp
        score = 3 * sum(_out(r)[0] == sp for r in haiku) + sc   # 0..11
    else:
        raise KeyError(policy)
    if proc == "other":
        return proc, -math.inf
    return proc, float(score)
