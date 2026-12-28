"""Build data/items.jsonl from the Banking77 test split (CC BY 4.0, PolyAI).

72 intents are "known processes": 10 messages each, these form the calibration/test pool.
5 intents about virtual and disposable cards are held out: the bank launches these products after
the threshold was calibrated, so their messages are new traffic the router has no process for.
20 messages each, their correct route is "other" (manual handling).
"""
import csv
import json
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NEW_PRODUCT = ["getting_virtual_card", "virtual_card_not_working", "get_disposable_virtual_card",
               "disposable_card_limits", "top_up_by_cash_or_cheque"]


def main() -> None:
    rows = list(csv.DictReader(open(ROOT / "data/raw/test.csv", newline="")))
    cats = json.loads((ROOT / "data/raw/categories.json").read_text())
    by = defaultdict(list)
    for r in rows:
        by[r["category"]].append(r["text"].strip())
    rng = random.Random(77)
    items = []
    for cat in cats:
        texts = sorted(set(by[cat]))
        n = 20 if cat in NEW_PRODUCT else 10
        for t in rng.sample(texts, n):
            items.append({"text": t, "source_intent": cat,
                          "label": "other" if cat in NEW_PRODUCT else cat,
                          "pool": "new_product" if cat in NEW_PRODUCT else "known"})
    rng.shuffle(items)
    for i, it in enumerate(items, 1):
        it["id"] = f"m{i:04d}"
    known = [c for c in cats if c not in NEW_PRODUCT]
    (ROOT / "data/processes.json").write_text(json.dumps({"known": known, "held_out": NEW_PRODUCT}, indent=1) + "\n")
    with open(ROOT / "data/items.jsonl", "w") as f:
        for it in items:
            f.write(json.dumps({k: it[k] for k in ("id", "text", "label", "source_intent", "pool")}) + "\n")
    print(len(items), "items,", len(known), "known processes")


if __name__ == "__main__":
    main()
