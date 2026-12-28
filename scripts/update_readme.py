"""Write the result tables from results/summary.json into README.md (--check: fail if they differ)."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S = json.loads((ROOT / "results/summary.json").read_text())
CALLS = {"haiku-verbal": "1 Haiku", "haiku-vote3": "3 Haiku", "sonnet-verbal": "1 Sonnet",
         "haiku+sonnet": "1 Haiku + 1 Sonnet", "haiku3+sonnet": "3 Haiku + 1 Sonnet"}


def pct(x, d=1):
    return "n/a" if x is None else f"{100 * x:.{d}f} %"


def policies():
    out = ["| policy | calls per message | USD per 1,000 messages | correct process (720 known) | new-product messages sent to `other` (100) |",
           "|---|---|---:|---:|---:|"]
    for p, a in S["accuracy"].items():
        out.append(f"| `{p}` | {CALLS[p]} | {a['usd_per_1000_messages']:.2f} | {pct(a['accuracy_known'])} | {pct(a['new_product_sent_to_other'], 0)} |")
    return out


def calibration(alpha):
    out = ["| policy | rule | straight through (mean) | error of straight-through on all 720 (mean over splits with any) | splits where that error > target | splits with nothing straight through |",
           "|---|---|---:|---:|---:|---:|"]
    names = {"fixed_top": "top score only, no calibration", "naive": "calibration error <= target", "ltt": "Learn then Test (delta 0.05)"}
    for p, v in S["calibration"].items():
        for m, label in names.items():
            r = v[str(alpha)][m]
            out.append(f"| `{p}` | {label} | {pct(r['mean_stp'])} | {pct(r['mean_error_of_auto'], 2)} | "
                       f"{pct(r['share_splits_error_above_alpha'])} | {pct(r['share_splits_no_auto'])} |")
    return out


def deployed():
    out = ["| policy | target | threshold | straight through | errors / straight-through cases | 95 % upper bound | new-product messages straight through |",
           "|---|---:|---:|---:|---:|---:|---:|"]
    for p, v in S["deployed"].items():
        for a, r in v.items():
            if r["threshold"] is None:
                out.append(f"| `{p}` | {pct(float(a), 0)} | none certifiable | 0 % | | | 0 % |")
            else:
                n = round(r["stp_known"] * S["items"]["known"])
                out.append(f"| `{p}` | {pct(float(a), 0)} | {r['threshold']:g} | {pct(r['stp_known'])} | "
                           f"{r['errors_cal']} / {n} | {pct(r['upper_bound_error'], 2)} | {pct(r['new_product_auto_routed'], 0)} |")
    return out


def samples():
    out = ["| true error among straight-through cases | target 2 % | target 5 % | target 10 % |", "|---:|---:|---:|---:|"]
    for p, v in S["samples_needed"].items():
        cells = [("not possible" if v[a] is None else f"{v[a]:,}") for a in ("0.02", "0.05", "0.1")]
        out.append(f"| {pct(float(p))} | " + " | ".join(cells) + " |")
    return out


def monitoring():
    m = S["monitoring"]
    names = {"new_products_5pct": "5 % new-product messages", "new_products_15pct": "15 % new-product messages",
             "transfer_incident_80pct": "80 % transfer messages (incident)"}
    out = ["| traffic after the drift point | error of straight-through after drift | monitor | streams with alarm | median delay (messages) | 90th percentile delay | wrong straight-through decisions on drifted messages before alarm (median) |",
           "|---|---:|---|---:|---:|---:|---:|"]
    out.append(f"| unchanged (false alarms) | | audit sample | {pct(m['no_drift']['false_alarm_audit'])} | | | |")
    out.append(f"| unchanged (false alarms) | | label-free | {pct(m['no_drift']['false_alarm_manual'])} | | | |")
    for k, v in m["drift"].items():
        for mon, label in (("audit", "audit sample"), ("manual", "label-free")):
            r = v[mon]
            d = "" if r["median_delay_messages"] is None else f"{r['median_delay_messages']:g}"
            p90 = "" if r["p90_delay_messages"] is None else f"{r['p90_delay_messages']:g}"
            out.append(f"| {names[k]} | {pct(v['error_of_auto_after_drift'])} | {label} | {pct(r['detected'])} | {d} | {p90} | {r['median_wrong_auto_before_alarm']:g} |")
    return out


TABLES = {"policies": policies, "cal05": lambda: calibration(0.05), "cal10": lambda: calibration(0.1),
          "cal02": lambda: calibration(0.02), "deployed": deployed, "samples": samples, "monitoring": monitoring}


def render(text):
    for name, fn in TABLES.items():
        pat = re.compile(rf"(<!-- table:{name} -->\n)(?:.*?\n)?(<!-- /table:{name} -->)", re.S)
        if not pat.search(text):
            raise SystemExit(f"marker table:{name} missing in README.md")
        text = pat.sub(lambda m: m.group(1) + "\n".join(fn()) + "\n" + m.group(2), text)
    return text


if __name__ == "__main__":
    readme = ROOT / "README.md"
    old = readme.read_text()
    new = render(old)
    if "--check" in sys.argv:
        if new != old:
            raise SystemExit("README tables are out of date: run python scripts/update_readme.py")
    else:
        readme.write_text(new)
