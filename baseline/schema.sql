-- =====================================================================
-- Centralized baseline for the comparison in Section VI
-- ---------------------------------------------------------------------
-- The same governance records and rules (R1-R4) as DQGovernance.sol,
-- built in PostgreSQL the strongest usual way, so the comparison is fair:
--
--   * each NDMO actor has its own database account, so identity is
--     checked by the database (dq_executive, dq_analyst, dq_steward,
--     dq_compliance)
--   * actors can only call the governance functions below; they have no
--     INSERT, UPDATE or DELETE rights on any table
--   * rules R1-R3 are checked inside the functions, in the same order
--     and with the same messages as the smart contract
--   * R4: triggers reject UPDATE, DELETE and TRUNCATE on every
--     governance table
--   * every change is written to an audit log (audit_log), which is
--     also append-only
--
-- What this design cannot stop is the database administrator
-- (superuser). An administrator can disable the triggers and then change
-- or delete any row, including the rows of the audit log. That insider is
-- the adversary tested in the experiments (Part 5).
--
-- Running this file resets the baseline: it drops and recreates schema dq.
-- =====================================================================

-- One database account per NDMO actor (cluster-wide, created once)
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['dq_executive', 'dq_analyst', 'dq_steward', 'dq_compliance'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('CREATE ROLE %I NOLOGIN', r);
    END IF;
  END LOOP;
END $$;

DROP SCHEMA IF EXISTS dq CASCADE;
CREATE SCHEMA dq;
SET search_path = dq;

-- ---------------------------------------------------------------------
-- Tables (same records as the contract structs)
-- ---------------------------------------------------------------------
CREATE TABLE account_roles (                      -- NDMO DG.4 roles per account
  account name NOT NULL,
  role    text NOT NULL CHECK (role IN ('BUSINESS_DATA_EXECUTIVE', 'DATA_QUALITY_ANALYST',
                                        'BUSINESS_DATA_STEWARD', 'COMPLIANCE_OFFICER')),
  PRIMARY KEY (account, role)
);

CREATE TABLE datasets (
  dataset_id    text PRIMARY KEY,
  data_hash     text NOT NULL,
  executive     name NOT NULL,
  registered_at timestamptz NOT NULL
);

CREATE TABLE assessments (                        -- DQ.2.1
  assessment_id integer GENERATED ALWAYS AS IDENTITY (START WITH 0 MINVALUE 0) PRIMARY KEY,
  dataset_id    text NOT NULL REFERENCES datasets,
  report_hash   text NOT NULL,
  score         smallint NOT NULL CHECK (score BETWEEN 0 AND 100),
  assessor      name NOT NULL,
  submitted_at  timestamptz NOT NULL
);

CREATE TABLE issues (                             -- DQ.2.2
  issue_id         integer GENERATED ALWAYS AS IDENTITY (START WITH 0 MINVALUE 0) PRIMARY KEY,
  assessment_id    integer NOT NULL REFERENCES assessments,
  description_hash text NOT NULL,
  raised_by        name NOT NULL,
  raised_at        timestamptz NOT NULL
);

-- Append-only design: a resolution is a new row, not an update of the issue
CREATE TABLE issue_resolutions (                  -- DQ.2.3
  issue_id         integer PRIMARY KEY REFERENCES issues,
  remediation_hash text NOT NULL CHECK (remediation_hash <> ''),
  resolved_by      name NOT NULL,
  resolved_at      timestamptz NOT NULL
);

CREATE TABLE approvals (
  assessment_id integer NOT NULL REFERENCES assessments,
  role          text NOT NULL CHECK (role IN ('BUSINESS_DATA_EXECUTIVE', 'BUSINESS_DATA_STEWARD')),
  approver      name NOT NULL,
  approved_at   timestamptz NOT NULL,
  PRIMARY KEY (assessment_id, role),              -- one approval per role
  UNIQUE (assessment_id, approver)                -- R3: two distinct accounts
);

CREATE TABLE audit_log (
  log_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  logged_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
  table_name text NOT NULL,
  operation  text NOT NULL,
  actor      name NOT NULL,                       -- database account that made the change
  row_data   jsonb NOT NULL
);

-- Current state of each assessment, derived from the append-only records
CREATE VIEW assessment_status AS
SELECT a.assessment_id,
       (SELECT count(*) FROM issues i
         WHERE i.assessment_id = a.assessment_id
           AND NOT EXISTS (SELECT 1 FROM issue_resolutions r WHERE r.issue_id = i.issue_id))::int AS open_issues,
       EXISTS (SELECT 1 FROM approvals p WHERE p.assessment_id = a.assessment_id
                AND p.role = 'BUSINESS_DATA_EXECUTIVE') AS executive_approved,
       EXISTS (SELECT 1 FROM approvals p WHERE p.assessment_id = a.assessment_id
                AND p.role = 'BUSINESS_DATA_STEWARD')   AS steward_approved,
       (SELECT count(*) FROM approvals p WHERE p.assessment_id = a.assessment_id) = 2 AS approved
  FROM assessments a;

-- ---------------------------------------------------------------------
-- Audit log and append-only triggers (R4)
-- ---------------------------------------------------------------------
CREATE FUNCTION audit_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO dq.audit_log (table_name, operation, actor, row_data)
  VALUES (TG_TABLE_NAME, TG_OP, session_user,
          to_jsonb(CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END));
  RETURN NULL;
END $$;

CREATE FUNCTION reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'records are append-only (% on %)', TG_OP, TG_TABLE_NAME;
END $$;

DO $$
DECLARE t text;
BEGIN
  -- every change to a governance table is logged
  FOREACH t IN ARRAY ARRAY['account_roles', 'datasets', 'assessments', 'issues',
                           'issue_resolutions', 'approvals'] LOOP
    EXECUTE format('CREATE TRIGGER %I AFTER INSERT OR UPDATE OR DELETE ON dq.%I
                    FOR EACH ROW EXECUTE FUNCTION dq.audit_change()', t || '_audit', t);
  END LOOP;
  -- governance records and the audit log cannot be changed or deleted
  FOREACH t IN ARRAY ARRAY['datasets', 'assessments', 'issues', 'issue_resolutions',
                           'approvals', 'audit_log'] LOOP
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON dq.%I
                    FOR EACH ROW EXECUTE FUNCTION dq.reject_change()', t || '_append_only', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON dq.%I
                    FOR EACH STATEMENT EXECUTE FUNCTION dq.reject_change()', t || '_no_truncate', t);
  END LOOP;
END $$;

-- Role assignment by the administrator (logged in audit_log)
INSERT INTO account_roles VALUES
  ('dq_executive',  'BUSINESS_DATA_EXECUTIVE'),   -- DG.4.8
  ('dq_analyst',    'DATA_QUALITY_ANALYST'),      -- DQ.2.1
  ('dq_steward',    'BUSINESS_DATA_STEWARD'),     -- DG.4.9
  ('dq_compliance', 'COMPLIANCE_OFFICER');        -- DG.4.6

-- ---------------------------------------------------------------------
-- Governance functions (same checks, order and messages as the contract)
-- The caller is session_user: the database account that is logged in.
-- ---------------------------------------------------------------------
CREATE FUNCTION has_role(p_account name, p_role text) RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT EXISTS (SELECT 1 FROM dq.account_roles WHERE account = p_account AND role = p_role)
$$;

-- Same as onlyRole(role) in the contract
CREATE FUNCTION require_role(p_role text) RETURNS name LANGUAGE plpgsql AS $$
BEGIN
  IF NOT dq.has_role(session_user, p_role) THEN
    RAISE EXCEPTION 'account does not hold the required role';
  END IF;
  RETURN session_user;
END $$;

CREATE FUNCTION register_dataset(p_dataset_id text, p_data_hash text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = dq, pg_temp AS $$
DECLARE v_actor name := require_role('BUSINESS_DATA_EXECUTIVE');
BEGIN
  IF EXISTS (SELECT 1 FROM datasets WHERE dataset_id = p_dataset_id) THEN
    RAISE EXCEPTION 'dataset already registered';
  END IF;
  INSERT INTO datasets VALUES (p_dataset_id, p_data_hash, v_actor, clock_timestamp());
END $$;

CREATE FUNCTION submit_assessment(p_dataset_id text, p_report_hash text, p_score integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = dq, pg_temp AS $$
DECLARE
  v_actor name := require_role('DATA_QUALITY_ANALYST');
  v_id integer;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM datasets WHERE dataset_id = p_dataset_id) THEN
    RAISE EXCEPTION 'unknown dataset';
  END IF;
  IF p_score < 0 OR p_score > 100 THEN
    RAISE EXCEPTION 'score must be 0-100';
  END IF;
  INSERT INTO assessments (dataset_id, report_hash, score, assessor, submitted_at)
  VALUES (p_dataset_id, p_report_hash, p_score, v_actor, clock_timestamp())
  RETURNING assessment_id INTO v_id;
  RETURN v_id;
END $$;

CREATE FUNCTION raise_issue(p_assessment_id integer, p_description_hash text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = dq, pg_temp AS $$
DECLARE
  v_actor name := require_role('DATA_QUALITY_ANALYST');
  v_id integer;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM assessments WHERE assessment_id = p_assessment_id) THEN
    RAISE EXCEPTION 'unknown assessment';
  END IF;
  IF (SELECT approved FROM assessment_status WHERE assessment_id = p_assessment_id) THEN
    RAISE EXCEPTION 'assessment already approved';
  END IF;
  INSERT INTO issues (assessment_id, description_hash, raised_by, raised_at)
  VALUES (p_assessment_id, p_description_hash, v_actor, clock_timestamp())
  RETURNING issue_id INTO v_id;
  RETURN v_id;
END $$;

CREATE FUNCTION resolve_issue(p_issue_id integer, p_remediation_hash text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = dq, pg_temp AS $$
DECLARE v_actor name := require_role('BUSINESS_DATA_STEWARD');
BEGIN
  IF NOT EXISTS (SELECT 1 FROM issues WHERE issue_id = p_issue_id) THEN
    RAISE EXCEPTION 'unknown issue';
  END IF;
  IF EXISTS (SELECT 1 FROM issue_resolutions WHERE issue_id = p_issue_id) THEN
    RAISE EXCEPTION 'issue already resolved';
  END IF;
  IF coalesce(p_remediation_hash, '') = '' THEN
    RAISE EXCEPTION 'remediation record required';
  END IF;
  INSERT INTO issue_resolutions VALUES (p_issue_id, p_remediation_hash, v_actor, clock_timestamp());
END $$;

-- Returns true when this approval makes the assessment final (both roles approved)
CREATE FUNCTION approve_assessment(p_assessment_id integer, p_role text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = dq, pg_temp AS $$
DECLARE
  v_actor    name := require_role(p_role);
  v_assessor name;
  s          record;
BEGIN
  IF p_role NOT IN ('BUSINESS_DATA_EXECUTIVE', 'BUSINESS_DATA_STEWARD') THEN
    RAISE EXCEPTION 'role cannot approve';
  END IF;
  SELECT assessor INTO v_assessor FROM assessments WHERE assessment_id = p_assessment_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'unknown assessment';
  END IF;
  -- R1: separation of duties
  IF v_actor = v_assessor THEN
    RAISE EXCEPTION 'assessor cannot approve own work';
  END IF;
  IF has_role(v_actor, 'COMPLIANCE_OFFICER') THEN
    RAISE EXCEPTION 'compliance officer cannot approve';
  END IF;
  SELECT * INTO s FROM assessment_status WHERE assessment_id = p_assessment_id;
  -- R2: no approval while issues are open
  IF s.open_issues > 0 THEN
    RAISE EXCEPTION 'open issues';
  END IF;
  IF s.approved THEN
    RAISE EXCEPTION 'already approved';
  END IF;
  -- R3: two distinct accounts, one per approving role
  IF EXISTS (SELECT 1 FROM approvals WHERE assessment_id = p_assessment_id AND approver = v_actor) THEN
    RAISE EXCEPTION 'account already approved';
  END IF;
  IF p_role = 'BUSINESS_DATA_EXECUTIVE' AND s.executive_approved THEN
    RAISE EXCEPTION 'executive already approved';
  END IF;
  IF p_role = 'BUSINESS_DATA_STEWARD' AND s.steward_approved THEN
    RAISE EXCEPTION 'steward already approved';
  END IF;
  INSERT INTO approvals VALUES (p_assessment_id, p_role, v_actor, clock_timestamp());
  RETURN (p_role = 'BUSINESS_DATA_EXECUTIVE' AND s.steward_approved)
      OR (p_role = 'BUSINESS_DATA_STEWARD' AND s.executive_approved);
END $$;

CREATE FUNCTION verify_report(p_assessment_id integer, p_report_hash text) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = dq, pg_temp AS $$
DECLARE v_hash text;
BEGIN
  SELECT report_hash INTO v_hash FROM assessments WHERE assessment_id = p_assessment_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'unknown assessment';
  END IF;
  RETURN v_hash = p_report_hash;
END $$;

CREATE FUNCTION verify_dataset(p_dataset_id text, p_data_hash text) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = dq, pg_temp AS $$
DECLARE v_hash text;
BEGIN
  SELECT data_hash INTO v_hash FROM datasets WHERE dataset_id = p_dataset_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'unknown dataset';
  END IF;
  RETURN v_hash = p_data_hash;
END $$;

-- ---------------------------------------------------------------------
-- Privileges: actors may read everything and call the functions, nothing else
-- ---------------------------------------------------------------------
REVOKE ALL ON SCHEMA dq FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA dq FROM PUBLIC;
GRANT USAGE ON SCHEMA dq TO dq_executive, dq_analyst, dq_steward, dq_compliance;
GRANT SELECT ON ALL TABLES IN SCHEMA dq TO dq_executive, dq_analyst, dq_steward, dq_compliance;
GRANT EXECUTE ON FUNCTION
  register_dataset(text, text), submit_assessment(text, text, integer),
  raise_issue(integer, text), resolve_issue(integer, text),
  approve_assessment(integer, text), verify_report(integer, text), verify_dataset(text, text)
  TO dq_executive, dq_analyst, dq_steward, dq_compliance;
