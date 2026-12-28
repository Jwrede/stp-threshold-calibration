"""PostgreSQL integration: approval rules, the threshold guard, roles, and the audit monitor from SQL."""
import os

import psycopg
import pytest

from stp import db, monitor

pytestmark = pytest.mark.skipif(not os.environ.get("STP_TEST_DB"), reason="set STP_TEST_DB=1 and STP_DSN")


def rows(n, score, error_every=0, pool="known"):
    out = []
    for i in range(n):
        err = int(bool(error_every) and i % error_every == 0)
        out.append({"id": f"x{i}", "pool": pool, "label": "card_arrival", "process": "card_linking" if err else "card_arrival",
                    "score": score, "error": err})
    return out


@pytest.fixture
def conn():
    with db.connect() as c:
        db.setup(c)
        yield c


def test_threshold_cannot_be_activated_without_approver_or_with_weak_bound(conn):
    v = db.propose(conn, "p", rows(300, 5.0), 0.05, 0.05)
    with pytest.raises(psycopg.errors.CheckViolation):          # proposer activates own threshold
        conn.execute("UPDATE stp.threshold_policy SET active = true, approved_by = proposed_by WHERE version = %s", (v,))
        conn.commit()
    conn.rollback()
    conn.execute("INSERT INTO stp.threshold_policy (policy, alpha, delta, threshold, n_cal, n_auto_cal, errors_cal, upper_bound)"
                 " VALUES ('weak', 0.05, 0.05, 1, 40, 40, 1, 0.11)")
    conn.commit()
    with pytest.raises(psycopg.errors.CheckViolation):          # bound above target
        db.approve(conn, v + 1)
    conn.rollback()
    db.approve(conn, v)
    who, active = conn.execute("SELECT approved_by, active FROM stp.threshold_policy WHERE version = %s", (v,)).fetchone()
    assert who == "stp_approver" and active


def test_router_cannot_send_low_scores_straight_through_or_touch_thresholds(conn):
    v = db.propose(conn, "p", rows(300, 5.0), 0.05, 0.05)
    db.approve(conn, v)
    conn.execute("INSERT INTO stp.messages (seq, item_id, body) VALUES (1, 'x', 'hello'), (2, 'y', 'hi')")
    conn.commit()
    with pytest.raises(psycopg.errors.RaiseException, match="must go to a person"):
        with conn.transaction():
            conn.execute("SET LOCAL ROLE stp_router")
            conn.execute("INSERT INTO stp.decisions (seq, policy_version, process, score, route) VALUES (1, %s, 'card_arrival', 4, 'auto')", (v,))
    with pytest.raises(psycopg.errors.RaiseException, match="must go to a person"):
        with conn.transaction():
            conn.execute("SET LOCAL ROLE stp_router")
            conn.execute("INSERT INTO stp.decisions (seq, policy_version, process, score, route) VALUES (1, %s, 'other', NULL, 'auto')", (v,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with conn.transaction():
            conn.execute("SET LOCAL ROLE stp_router")
            conn.execute("UPDATE stp.threshold_policy SET threshold = 0")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with conn.transaction():
            conn.execute("SET LOCAL ROLE stp_router")
            conn.execute("INSERT INTO stp.audits (seq, correct_process) VALUES (1, 'x')")
    with conn.transaction():
        conn.execute("SET LOCAL ROLE stp_router")
        conn.execute("INSERT INTO stp.decisions (seq, policy_version, process, score, route) VALUES (1, %s, 'card_arrival', 5, 'auto')", (v,))
        conn.execute("INSERT INTO stp.decisions (seq, policy_version, process, score, route) VALUES (2, %s, 'card_arrival', 4, 'manual')", (v,))
    assert conn.execute("SELECT count(*) FROM stp.decisions").fetchone()[0] == 2


def test_decision_must_use_active_policy(conn):
    v1 = db.propose(conn, "p", rows(300, 5.0), 0.05, 0.05)
    db.approve(conn, v1)
    v2 = db.propose(conn, "p", rows(300, 5.0), 0.05, 0.05)
    db.approve(conn, v2)
    conn.execute("INSERT INTO stp.messages (seq, item_id, body) VALUES (1, 'x', 'hello')")
    conn.commit()
    with pytest.raises(psycopg.errors.RaiseException, match="active threshold policy"):
        with conn.transaction():
            conn.execute("SET LOCAL ROLE stp_router")
            conn.execute("INSERT INTO stp.decisions (seq, policy_version, process, score, route) VALUES (1, %s, 'a', 5, 'auto')", (v1,))
    assert conn.execute("SELECT count(*) FROM stp.threshold_policy WHERE active").fetchone()[0] == 1


def test_sql_monitor_equals_python_monitor_on_a_drift_stream(conn):
    # calibration: 300 clean high-score rows; production: clean rows, then from DRIFT_AT a third are errors
    cal = rows(300, 5.0)
    good = rows(50, 5.0)
    bad = rows(50, 5.0, error_every=1, pool="new_product")
    v = db.propose(conn, "p", cal, 0.05, 0.05)
    db.approve(conn, v)
    stream = monitor.make_stream(good, bad, seed=7, share=0.3)
    texts = {r["id"]: "text" for r in good + bad}
    db.route_stream(conn, stream, texts)
    expected = monitor.audit_alarm(stream, 5.0, alpha=0.05)
    assert expected is not None and expected >= monitor.DRIFT_AT
    assert db.audit_alarm_sql(conn, 0.05) == expected
    assert db.manual_alarm_sql(conn, 0.2) == monitor.manual_alarm(stream, 5.0, 0.2)
