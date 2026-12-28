-- Routing decisions, threshold approvals and audits in PostgreSQL.
-- The database, not the router, enforces that only an approved threshold with a calibration bound
-- at or below its target is active, and that a message goes straight through only if its score
-- reaches the active threshold.

DROP SCHEMA IF EXISTS stp CASCADE;
CREATE SCHEMA stp;

CREATE TABLE stp.messages (
    seq         bigint PRIMARY KEY,
    item_id     text NOT NULL,          -- which Banking77 message arrived (streams draw with replacement)
    body        text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE stp.threshold_policy (
    version       serial PRIMARY KEY,
    policy        text NOT NULL,
    alpha         numeric NOT NULL CHECK (alpha > 0 AND alpha < 1),
    delta         numeric NOT NULL CHECK (delta > 0 AND delta < 1),
    threshold     numeric,             -- NULL: nothing goes straight through
    n_cal         int NOT NULL,
    n_auto_cal    int NOT NULL,
    errors_cal    int NOT NULL,
    upper_bound   numeric,             -- one-sided Clopper-Pearson bound on the error of auto cases
    proposed_by   text NOT NULL DEFAULT current_user,
    proposed_at   timestamptz NOT NULL DEFAULT now(),
    approved_by   text,
    approved_at   timestamptz,
    active        boolean NOT NULL DEFAULT false,
    CHECK (NOT active OR (approved_by IS NOT NULL AND approved_by <> proposed_by
                          AND (threshold IS NULL OR upper_bound <= alpha)))
);
CREATE UNIQUE INDEX one_active_policy ON stp.threshold_policy (active) WHERE active;

-- whoever activates a threshold is recorded as its approver, whatever the client sends
CREATE FUNCTION stp.stamp_approval() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.active AND NOT OLD.active THEN
        NEW.approved_by := current_user;
        NEW.approved_at := now();
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER approval_stamp BEFORE UPDATE ON stp.threshold_policy
    FOR EACH ROW EXECUTE FUNCTION stp.stamp_approval();

CREATE TABLE stp.decisions (
    seq            bigint PRIMARY KEY REFERENCES stp.messages,
    policy_version int NOT NULL REFERENCES stp.threshold_policy,
    process        text NOT NULL,
    score          numeric,            -- NULL when the router answered "other"
    route          text NOT NULL CHECK (route IN ('auto', 'manual')),
    audit          boolean NOT NULL DEFAULT false,
    decided_by     text NOT NULL DEFAULT current_user,
    decided_at     timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION stp.check_decision() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = stp, pg_temp AS $$
DECLARE p stp.threshold_policy;
BEGIN
    SELECT * INTO p FROM stp.threshold_policy WHERE active;
    IF p.version IS NULL OR p.version <> NEW.policy_version THEN
        RAISE EXCEPTION 'decision must use the active threshold policy';
    END IF;
    IF NEW.route = 'auto' AND (NEW.process = 'other' OR NEW.score IS NULL OR p.threshold IS NULL
                               OR NEW.score < p.threshold) THEN
        RAISE EXCEPTION 'score % below active threshold %: message % must go to a person',
            NEW.score, p.threshold, NEW.seq;
    END IF;
    IF NEW.route = 'manual' AND NEW.audit THEN
        RAISE EXCEPTION 'only auto-processed messages are sampled for audit';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER decision_guard BEFORE INSERT OR UPDATE ON stp.decisions
    FOR EACH ROW EXECUTE FUNCTION stp.check_decision();

CREATE TABLE stp.audits (
    seq             bigint PRIMARY KEY REFERENCES stp.decisions,
    correct_process text NOT NULL,
    reviewer        text NOT NULL DEFAULT current_user,
    reviewed_at     timestamptz NOT NULL DEFAULT now()
);

-- audited auto-processed messages in arrival order, with the outcome
CREATE VIEW stp.audit_outcomes AS
SELECT d.seq, d.policy_version, d.process, a.correct_process, (d.process <> a.correct_process) AS is_error
FROM stp.decisions d JOIN stp.audits a USING (seq)
WHERE d.route = 'auto';

-- straight-through share per 500 messages
CREATE VIEW stp.stp_rate AS
SELECT seq / 500 AS block, count(*) AS messages,
       round(avg((route = 'auto')::int), 4) AS stp_share
FROM stp.decisions GROUP BY 1;

DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'stp_router') THEN CREATE ROLE stp_router; END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'stp_reviewer') THEN CREATE ROLE stp_reviewer; END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'stp_approver') THEN CREATE ROLE stp_approver; END IF;
END $$;

GRANT USAGE ON SCHEMA stp TO stp_router, stp_reviewer, stp_approver;
GRANT SELECT ON stp.messages, stp.threshold_policy TO stp_router;
GRANT INSERT ON stp.decisions TO stp_router;
GRANT SELECT ON stp.messages, stp.decisions, stp.audit_outcomes, stp.stp_rate, stp.threshold_policy TO stp_reviewer;
GRANT INSERT ON stp.audits TO stp_reviewer;
GRANT SELECT ON stp.threshold_policy, stp.audit_outcomes, stp.stp_rate TO stp_approver;
GRANT UPDATE (approved_by, approved_at, active) ON stp.threshold_policy TO stp_approver;
