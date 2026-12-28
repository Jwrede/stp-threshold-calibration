"""stp: measure, and the PostgreSQL workflow (propose, approve, route a stream, monitor)."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from . import classify, measure, monitor


def _rows(policy: str):
    _, table, _ = measure.load("replay")
    return table[policy]


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="stp")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure", help="run the measurement (replay by default)")
    m.add_argument("--mode", choices=["replay", "record"], default="replay")
    m.add_argument("--out", default="results")
    s = sub.add_parser("show", help="recorded answers and policy decisions for one message")
    s.add_argument("item")
    sub.add_parser("setup", help="create schema and roles in PostgreSQL (STP_DSN)")
    d = sub.add_parser("demo", help="propose and approve a threshold, route one stream, run the audit monitor")
    d.add_argument("--seed", type=int, default=20_000)
    d.add_argument("--scenario", choices=sorted(monitor.SCENARIOS), default="transfer_incident_80pct")
    d.add_argument("--policy", default=monitor.POLICY)
    d.add_argument("--alpha", type=float, default=monitor.ALPHA)
    a = ap.parse_args(argv)

    if a.cmd == "measure":
        summary = measure.run(Path(a.out), a.mode)
        print(json.dumps(summary["accuracy"], indent=1))
    elif a.cmd == "show":
        it = next(i for i in classify.items() if i["id"] == a.item)
        print(f"{it['id']}  label={it['label']}  pool={it['pool']}\n  {it['text']}")
        for run in classify.RUNS:
            recs = classify.classify_all(run)[it["id"]]
            print(f"  {run:7s}", ", ".join(f"{r['output']['process']} ({r['output']['confidence']})" for r in recs))
        _, table, _ = measure.load("replay")
        for p, rows in table.items():
            r = next(x for x in rows if x["id"] == it["id"])
            sc = "-" if r["score"] == -math.inf else r["score"]
            print(f"  policy {p:14s} process={r['process']} score={sc} error={r['error']}")
    elif a.cmd == "setup":
        from . import db
        with db.connect() as conn:
            db.setup(conn)
        print("schema stp ready")
    elif a.cmd == "demo":
        from . import db
        rows = _rows(a.policy)
        cal, test, new = monitor.split(rows)
        texts = {i["id"]: i["text"] for i in classify.items()}
        scenario, share = monitor.SCENARIOS[a.scenario]
        stream = monitor.make_stream(test, monitor.drift_pool(scenario, test, new), a.seed, share)
        with db.connect() as conn:
            db.setup(conn)
            v = db.propose(conn, a.policy, cal, a.alpha, monitor.DELTA)
            p = conn.execute("SELECT threshold, n_cal, n_auto_cal, errors_cal, round(upper_bound, 4)"
                             " FROM stp.threshold_policy WHERE version = %s", (v,)).fetchone()
            print(f"proposed v{v}: threshold={p[0]} calibration n={p[1]} auto={p[2]} errors={p[3]} "
                  f"upper bound={p[4]} (target {a.alpha})")
            db.approve(conn, v)
            print("approved by", conn.execute("SELECT approved_by FROM stp.threshold_policy WHERE active").fetchone()[0])
            db.route_stream(conn, stream, texts)
            n, auto, aud = conn.execute("SELECT count(*), count(*) FILTER (WHERE route='auto'),"
                                        " count(*) FILTER (WHERE audit) FROM stp.decisions").fetchone()
            print(f"routed {n} messages: {auto} straight through, {aud} of them audited")
            before, after = conn.execute(
                "SELECT round(avg(is_error::int) FILTER (WHERE seq < %s), 4),"
                " round(avg(is_error::int) FILTER (WHERE seq >= %s), 4) FROM stp.audit_outcomes",
                (monitor.DRIFT_AT, monitor.DRIFT_AT)).fetchone()
            print(f"audited error rate before drift point: {before}, after: {after}")
            _, bound = monitor.calibrate(cal)
            m_alarm = db.manual_alarm_sql(conn, bound)
            if m_alarm is None:
                print("label-free monitor (share not straight through): no alarm")
            else:
                print(f"label-free monitor (share not straight through): alarm at message {m_alarm} "
                      f"({m_alarm - monitor.DRIFT_AT:+d} relative to the drift point)")
            alarm = db.audit_alarm_sql(conn, a.alpha)
            if alarm is None:
                print("audit monitor: no alarm")
            else:
                print(f"audit monitor: alarm at message {alarm} ({alarm - monitor.DRIFT_AT:+d} relative to the drift point)")


if __name__ == "__main__":
    main()
