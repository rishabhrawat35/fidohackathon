# node: instagram.research.store
"""The one data boundary. Every component reads and writes through this.

Single source of truth for persistence. A `Store` is a thin, dialect-agnostic
interface (connect / migrate / get / upsert / query / exec / close); `SqliteStore`
is the only implementation today. A Postgres/Supabase adapter satisfies the same
five methods later, so swapping the backend touches no component, metric, or view
(plan 9.4).

Portability is kept real by two rules:
  - the schema (migrations/*.sql) uses standard SQL only, and
  - upsert() emits `INSERT ... ON CONFLICT (pk) DO UPDATE`, which both SQLite
    (3.24+) and Postgres (9.5+) accept.

    from store import open_store
    s = open_store()            # path from config, WAL on, migrations applied
    s.upsert("competitors", {"username": "nike", "status": "active",
                             "added_at": now_iso()})
    row = s.get("competitors", {"username": "nike"})

CLI:  python -m competitor_research.store.store --migrate [--db PATH]
"""
import argparse
import datetime as _dt
import glob
import os
import sqlite3
import sys

_HERE = os.path.abspath(__file__)
_PKG = os.path.dirname(os.path.dirname(_HERE))            # .../competitor_research
_SRC = os.path.dirname(_PKG)                             # product/src
_MIGRATIONS = os.path.join(_PKG, "migrations")

# Reuse the single-source config for the db path, but degrade gracefully so the
# store (and its self-check) run with zero config present.
sys.path.insert(0, os.path.join(_SRC, "common"))
from dbmigrate import migrate_once  # noqa: E402
try:
    import config  # noqa: E402
except Exception:  # pragma: no cover - config is optional for the store itself
    config = None


def now_iso():
    """UTC now as an ISO-8601 string (the timestamp format every table uses)."""
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def default_db_path():
    """Per-account SQLite file (D2): .status/<account>/competitor_research.db.
    From config base if set, else a repo default; account-scoped either way."""
    if config is not None:
        p = config.setting("competitor_research.db_path")
        base = (p if os.path.isabs(p) else os.path.join(config.REPO_ROOT, p)) if p \
            else os.path.join(_PKG, ".status", "competitor_research.db")
        return config.account_scoped(base)
    return os.path.join(_PKG, ".status", "competitor_research.db")


class Store:
    """Backend-agnostic persistence interface. Postgres/Supabase can satisfy this."""

    def migrate(self):
        raise NotImplementedError

    def get(self, table, key):
        """Return one row dict matching the key dict, or None."""
        raise NotImplementedError

    def upsert(self, table, row):
        """Insert row (a dict), or update it on primary-key conflict."""
        raise NotImplementedError

    def query(self, sql, params=()):
        """Run a read query; return a list of row dicts."""
        raise NotImplementedError

    def exec(self, sql, params=()):
        """Run a write statement; return affected row count."""
        raise NotImplementedError

    def close(self):
        raise NotImplementedError

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class SqliteStore(Store):
    """SQLite implementation. WAL on, short transactions, single-writer discipline."""

    def __init__(self, db_path=None):
        self.db_path = db_path or default_db_path()
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        # WAL lets the scheduler and manual actions read/write concurrently.
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        # A 2nd concurrent writer (scheduler + background intake + a user write
        # can overlap under the web server) waits up to 5s instead of failing
        # immediately with "database is locked".
        self.conn.execute("PRAGMA busy_timeout=5000")

    # -- schema --
    def migrate(self):
        """Apply every migrations/*.sql not yet recorded, in filename order."""
        with migrate_once(self.db_path) as _do:   # RCA PRD2: once per db-path/process, race-serialized
            if not _do:
                return self
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(filename TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            done = {r["filename"] for r in self.query("SELECT filename FROM schema_migrations")}
            for path in sorted(glob.glob(os.path.join(_MIGRATIONS, "*.sql"))):
                name = os.path.basename(path)
                if name in done:
                    continue
                with open(path) as f:
                    self.conn.executescript(f.read())
                self.conn.execute(
                    "INSERT INTO schema_migrations (filename, applied_at) VALUES (?, ?)",
                    (name, now_iso()),
                )
                self.conn.commit()
        return self

    # -- helpers --
    def _pk_cols(self, table):
        """Primary-key columns for a table. (A Postgres adapter introspects its own way.)"""
        rows = self.query(f"PRAGMA table_info({table})")
        pk = [r for r in rows if r["pk"]]
        return [r["name"] for r in sorted(pk, key=lambda r: r["pk"])]

    # -- reads --
    def query(self, sql, params=()):
        cur = self.conn.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]

    def get(self, table, key):
        where = " AND ".join(f"{k} = ?" for k in key)
        rows = self.query(f"SELECT * FROM {table} WHERE {where}", tuple(key.values()))
        return rows[0] if rows else None

    # -- writes --
    def exec(self, sql, params=()):
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur.rowcount

    def upsert(self, table, row):
        """Portable upsert: INSERT ... ON CONFLICT(pk) DO UPDATE SET non-pk cols."""
        cols = list(row)
        pk = self._pk_cols(table)
        if not pk:
            raise ValueError(f"{table} has no primary key; cannot upsert")
        placeholders = ", ".join("?" for _ in cols)
        updates = [c for c in cols if c not in pk]
        set_clause = ", ".join(f"{c} = excluded.{c}" for c in updates) or \
            f"{pk[0]} = excluded.{pk[0]}"  # all-PK row: no-op update, stays idempotent
        sql = (
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT ({', '.join(pk)}) DO UPDATE SET {set_clause}"
        )
        return self.exec(sql, tuple(row[c] for c in cols))

    def close(self):
        self.conn.close()


def open_store(db_path=None):
    """Open the SQLite store and apply migrations. The normal entry point."""
    return SqliteStore(db_path).migrate()


def _self_check():
    """Assert-based: schema applies, upsert inserts then updates, keys append."""
    import tempfile
    db = os.path.join(tempfile.mkdtemp(), "selfcheck.db")
    s = open_store(db)

    # migrate() is idempotent.
    s.migrate()
    tables = {r["name"] for r in s.query(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    for t in ("competitors", "account_snapshots", "post_snapshots",
              "transcripts", "jobs", "metric_configs"):
        assert t in tables, f"missing table {t}"

    # upsert inserts...
    s.upsert("competitors", {"username": "acme", "name": "Acme",
                             "status": "active", "added_at": now_iso()})
    assert s.get("competitors", {"username": "acme"})["name"] == "Acme"
    # ...and updates on PK conflict (not a duplicate row).
    s.upsert("competitors", {"username": "acme", "name": "Acme Inc",
                             "status": "active", "added_at": now_iso()})
    rows = s.query("SELECT * FROM competitors WHERE username = ?", ("acme",))
    assert len(rows) == 1 and rows[0]["name"] == "Acme Inc", "upsert should update, not duplicate"

    # composite-key RAW snapshots APPEND (momentum), never overwrite.
    for fa, likes in (("2026-01-01T00:00:00+00:00", 10), ("2026-01-02T00:00:00+00:00", 25)):
        s.upsert("post_snapshots", {"post_id": "p1", "fetched_at": fa,
                                    "competitor": "acme", "like_count": likes})
    snaps = s.query("SELECT like_count FROM post_snapshots WHERE post_id='p1' ORDER BY fetched_at")
    assert [r["like_count"] for r in snaps] == [10, 25], "snapshots must append over fetched_at"

    s.close()
    print("store self-check OK:", db)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="competitor_research.store.store")
    ap.add_argument("--migrate", action="store_true", help="apply migrations to the db")
    ap.add_argument("--db", default=None, help="db path (default: from config)")
    ap.add_argument("--self-check", action="store_true", help="run the assert-based self-check")
    args = ap.parse_args()
    if args.self_check:
        _self_check()
    elif args.migrate:
        s = open_store(args.db)
        print("migrated:", s.db_path)
        s.close()
    else:
        ap.print_help()
