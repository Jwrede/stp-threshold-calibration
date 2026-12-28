"""Record all `claude -p` calls (skips calls that already have a recording)."""
import sys
import time
sys.path.insert(0, "src")
from stp.classify import classify_all  # noqa: E402

for run in sys.argv[1:]:
    t0 = time.time()
    out = classify_all(run, mode="record", workers=12)
    cost = sum(r["cost_usd"] or 0 for recs in out.values() for r in recs)
    print(run, len(out), "items", f"{time.time()-t0:.0f}s", f"{cost:.2f} USD", flush=True)
