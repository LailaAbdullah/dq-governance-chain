"""Connection to the centralized PostgreSQL baseline.

Each NDMO actor has its own database account (dq_executive, dq_analyst,
dq_steward, dq_compliance). Every call runs as that account with
SET SESSION AUTHORIZATION, which simulates the actor logging in with their own
credentials. The user that connects must be a PostgreSQL superuser (the
default user of Postgres.app is one). That user plays the database
administrator, the insider tested in Part 5.

Connection settings come from the usual PostgreSQL environment variables
(PGHOST, PGPORT, PGUSER, PGPASSWORD). Defaults: localhost, port 5432, your
system user name, no password. The database name is dq_baseline.
"""
import os
import time
from pathlib import Path

try:
    import psycopg2
    from psycopg2 import sql
except ImportError:
    raise SystemExit("psycopg2 is not installed. Run:  pip install psycopg2-binary")

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = Path(__file__).resolve().parent / "schema.sql"
DBNAME = os.environ.get("DQ_DB", "dq_baseline")

ACCOUNT = {"executive": "dq_executive", "analyst": "dq_analyst",
           "steward": "dq_steward", "compliance": "dq_compliance"}
ROLE = {"executive": "BUSINESS_DATA_EXECUTIVE", "steward": "BUSINESS_DATA_STEWARD"}
ROLE_LABEL = {
    "admin": "Database administrator",
    "executive": "Business Data Executive",
    "analyst": "Data Quality Analyst",
    "steward": "Business Data Steward",
    "compliance": "Compliance Officer",
}
# audit_log table -> the matching blockchain event, so the two trails can be compared
EVENT = {"account_roles": "RoleGranted", "datasets": "DatasetRegistered",
         "assessments": "AssessmentSubmitted", "issues": "IssueRaised",
         "issue_resolutions": "IssueResolved", "approvals": "AssessmentApproved"}


def _connect(dbname: str):
    host = os.environ.get("PGHOST", "localhost")
    try:
        conn = psycopg2.connect(dbname=dbname, host=host)
    except psycopg2.OperationalError as e:
        msg = str(e)
        if "rejected" in msg and "trust" in msg:
            hint = ("Postgres.app refused the connection. Open Postgres.app > Settings and allow\n"
                    "this app (Terminal / Visual Studio Code / python), then run again.")
        elif "does not exist" in msg and "role" in msg:
            hint = "The PostgreSQL user does not exist. Set PGUSER to your PostgreSQL user name."
        else:
            hint = ("Cannot reach PostgreSQL on " + host + ". Open Postgres.app and make sure the\n"
                    "server is running (press Start).")
        raise SystemExit(hint + "\n\nDetails: " + msg.strip())
    conn.autocommit = True
    return conn


class BaselineClient:
    def __init__(self, reset: bool = True):
        # create the database the first time
        admin = _connect("postgres")
        with admin.cursor() as cur:
            cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            if not cur.fetchone()[0]:
                raise SystemExit("The PostgreSQL user must be a superuser (it plays the database administrator).")
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DBNAME,))
            if cur.fetchone() is None:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DBNAME)))
        admin.close()

        self.conn = _connect(DBNAME)
        with self.conn.cursor() as cur:
            cur.execute("SELECT current_user, version()")
            self.admin_user, self.version = cur.fetchone()
        self.role_of = {account: role for role, account in ACCOUNT.items()}
        self.role_of[self.admin_user] = "admin"
        if reset:
            self.reset()
        self.tx_log = []  # one entry per governance call: function, role, latency

    # ------------------------------------------------------------------
    def reset(self) -> None:
        """Drop and recreate the baseline schema (fresh, empty records)."""
        with self.conn.cursor() as cur:
            cur.execute("SET client_min_messages = warning")
            cur.execute(SCHEMA.read_text(encoding="utf-8"))
            cur.execute("RESET search_path")

    def call(self, role: str, fn_name: str, *args):
        """Call a governance function as the database account of `role`. Returns its result."""
        query = sql.SQL("SELECT dq.{}({})").format(
            sql.Identifier(fn_name), sql.SQL(", ").join(sql.Placeholder() * len(args)))
        with self.conn.cursor() as cur:
            cur.execute(sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier(ACCOUNT[role])))
            try:
                start = time.perf_counter()
                cur.execute(query, args)
                result = cur.fetchone()[0]
                latency_ms = (time.perf_counter() - start) * 1000
            finally:
                cur.execute("RESET SESSION AUTHORIZATION")
        self.tx_log.append({"function": fn_name, "role": role, "latency_ms": round(latency_ms, 3)})
        return result

    def try_call(self, role: str, fn_name: str, *args) -> str | None:
        """Call a function that is expected to be rejected. Returns the reason, or None if it passed."""
        try:
            self.call(role, fn_name, *args)
            return None
        except psycopg2.Error as e:
            return f"'{e.diag.message_primary}'"

    def try_statement(self, role: str, statement: str, params=()) -> str | None:
        """Run a raw SQL statement as an actor's account (used to show direct writes are blocked)."""
        with self.conn.cursor() as cur:
            cur.execute(sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier(ACCOUNT[role])))
            try:
                cur.execute(statement, params)
                return None
            except psycopg2.Error as e:
                return f"'{e.diag.message_primary}'"
            finally:
                cur.execute("RESET SESSION AUTHORIZATION")

    def query(self, statement: str, params=()) -> list[tuple]:
        """Read as the administrator."""
        with self.conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall()

    def audit_trail(self) -> list[dict]:
        """All rows of the audit log, in order."""
        rows = self.query("SELECT log_id, logged_at, table_name, operation, actor FROM dq.audit_log ORDER BY log_id")
        return [{"log_id": log_id, "time": logged_at.isoformat(), "table": table, "operation": op,
                 "event": EVENT.get(table, table), "actor": ROLE_LABEL.get(self.role_of.get(actor, ""), actor)}
                for log_id, logged_at, table, op, actor in rows]
