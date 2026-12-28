"""Every message has its recordings, and the policies reproduce the committed decisions."""
import json
from pathlib import Path

from stp import classify, measure

ROOT = Path(__file__).resolve().parents[1]


def test_all_calls_recorded_with_resolved_models():
    for run, cfg in classify.RUNS.items():
        recs = classify.classify_all(run)
        assert len(recs) == 820
        for rs in recs.values():
            assert len(rs) == cfg["reps"]
            assert all(r["resolved_models"] and r["output"]["process"] for r in rs)


def test_decisions_match_committed_results():
    _, table, _ = measure.load()
    committed = [json.loads(line) for line in (ROOT / "results/decisions.jsonl").read_text().splitlines()]
    got = [(p, r["id"], r["process"], r["error"]) for p, rows in table.items() for r in rows]
    assert got == [(c["policy"], c["id"], c["process"], c["error"]) for c in committed]


def test_new_product_messages_are_labelled_other():
    held = set(json.loads((ROOT / "data/processes.json").read_text())["held_out"])
    for it in classify.items():
        assert (it["label"] == "other") == (it["source_intent"] in held)
