"""PostgreSQL side: propose and approve a threshold, route a message stream, audit, monitor from SQL."""

from __future__ import annotations

import math
import os
from pathlib import Path

import psycopg

from . import monitor
from .stats import ltt_threshold

ROOT = Path(__file__).resolve().parents[2]


def dsn() -> str:
    return os.environ.get("STP_DSN", "postgresql://postgres:pw@127.0.0.1:15510/stp")


def connect():
    return psycopg.connect(dsn(), autocommit=False)


def setup(conn) -> None:
    conn.execute((ROOT / "sql/schema.sql").read_text())
    conn.commit()


def propose(conn, policy: str, cal_rows: list[dict], alpha: float, delta: float) -> int:
    t = ltt_threshold([r["score"] for r in cal_rows], [r["error"] for r in cal_rows], alpha, delta)
    thr = None if t["threshold"] == math.inf else t["threshold"]
    row = conn.execute(
        "INSERT INTO stp.threshold_policy (policy, alpha, delta, threshold, n_cal, n_auto_cal, errors_cal, upper_bound)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING version",
        (policy, alpha, delta, thr, len(cal_rows), t["n_auto"], t["errors"], t["upper"])).fetchone()
    conn.commit()
    return row[0]


def approve(conn, version: int) -> None:
    """Activate a proposed threshold as role stp_approver; the database stamps the approver."""
    with conn.transaction():
        conn.execute("SET LOCAL ROLE stp_approver")
        conn.execute("UPDATE stp.threshold_policy SET active = false WHERE active AND version <> %s", (version,))
        conn.execute("UPDATE stp.threshold_policy SET active = true WHERE version = %s", (version,))
    conn.commit()


def route_stream(conn, stream: list[tuple[dict, bool, bool]], texts: dict[str, str]) -> None:
    """Insert messages, the router's decisions (as stp_router) and audits (as stp_reviewer)."""
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO stp.messages (seq, item_id, body) VALUES (%s,%s,%s)",
                        [(i, row["id"], texts[row["id"]]) for i, (row, _, _) in enumerate(stream)])
    conn.commit()
    with conn.transaction():
        conn.execute("SET LOCAL ROLE stp_router")
        version, threshold = conn.execute(
            "SELECT version, threshold FROM stp.threshold_policy WHERE active").fetchone()
        thr = math.inf if threshold is None else float(threshold)
        rows = []
        for i, (row, audited, _) in enumerate(stream):
            score = None if row["score"] == -math.inf else row["score"]
            auto = score is not None and score >= thr
            rows.append((i, version, row["process"], score, "auto" if auto else "manual", auto and audited))
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO stp.decisions (seq, policy_version, process, score, route, audit)"
                            " VALUES (%s,%s,%s,%s,%s,%s)", rows)
    with conn.transaction():
        conn.execute("SET LOCAL ROLE stp_reviewer")
        todo = conn.execute("SELECT seq FROM stp.decisions WHERE audit ORDER BY seq").fetchall()
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO stp.audits (seq, correct_process) VALUES (%s,%s)",
                            [(s, stream[s][0]["label"]) for (s,) in todo])
    conn.commit()


def audit_alarm_sql(conn, alpha: float) -> int | None:
    """The audit monitor, reading outcomes from the database (same rule as monitor.audit_alarm)."""
    outcomes = conn.execute("SELECT seq, is_error FROM stp.audit_outcomes ORDER BY seq").fetchall()
    window: list[int] = []
    for seq, is_error in outcomes:
        window.append(int(is_error))
        if len(window) > monitor.AUDIT_WINDOW:
            window.pop(0)
        if len(window) >= monitor.AUDIT_MIN and sum(window) >= monitor.critical_k(len(window), monitor.AUDIT_DELTA, alpha):
            return seq
    return None


def manual_alarm_sql(conn, bound: float) -> int | None:
    """The label-free monitor from the database: share of messages not sent straight through."""
    manual = [int(r == "manual") for (r,) in conn.execute("SELECT route FROM stp.decisions ORDER BY seq")]
    k_crit = monitor.critical_k(monitor.MANUAL_WINDOW, monitor.MANUAL_DELTA, bound)
    for i in range(monitor.MANUAL_WINDOW - 1, len(manual), monitor.MANUAL_EVERY):
        if sum(manual[i - monitor.MANUAL_WINDOW + 1:i + 1]) >= k_crit:
            return i
    return None
