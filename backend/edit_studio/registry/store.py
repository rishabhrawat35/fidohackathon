# node: edit_studio.registry.store
"""Per-account SQLite store for Edit Studio.

Reuses competitor_research.store.store.SqliteStore wholesale (WAL, pragmas,
portable upsert/get/query/exec) — the only thing special here is WHERE the file
lives (one DB per account, like the rest of the platform) and WHICH migrations
apply. No second persistence implementation; a Postgres adapter later satisfies
the same `Store` interface for both features.

    from edit_studio.registry import store
    s = store.open_store()                 # active account's db, migrated
    s = store.open_store(account="acme")   # a named account's db
    s = store.open_store(db_path="/tmp/x.db", account="acme")  # explicit file (tests)
"""
from __future__ import annotations

import glob
import os

from competitor_research.store.store import SqliteStore, now_iso
from dbmigrate import migrate_once  # noqa: E402  # common/ on PYTHONPATH

try:
    import config  # common/config.py (on PYTHONPATH as per selfcheck_all / common.env)
except Exception:  # pragma: no cover - config is optional; tests pass db_path explicitly
    config = None

_PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # .../edit_studio
_MIGRATIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")


def default_db_path(account=None):
    """Per-account SQLite file: .status/<account>/edit_studio.db (account_scoped),
    mirroring competitor_research. Degrades to an un-scoped repo-local file when
    config is absent, so the store (and its self-check) run with zero config."""
    base = os.path.join(_PKG, ".status", "edit_studio.db")
    if config is not None:
        return config.account_scoped(base, account)
    return base


class EditStore(SqliteStore):
    """SqliteStore pointed at the Edit Studio migrations, carrying its account key."""

    def __init__(self, db_path=None, account=None):
        super().__init__(db_path)
        self.account = account

    def migrate(self):
        """Apply every migrations/*.sql not yet recorded, in filename order (same
        contract as competitor_research.store, but against THIS feature's dir)."""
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


def open_store(account=None, db_path=None):
    """Open the active (or named) account's Edit Studio store and migrate it.

    account resolution, when not given explicitly: config.active_account_key()
    (the ContextVar set by use_account / request middleware), so a caller that did
    config.use_account(key) gets that account's file with zero query rewrites."""
    if account is None and config is not None:
        account = config.active_account_key()
    return EditStore(db_path or default_db_path(account), account=account).migrate()
