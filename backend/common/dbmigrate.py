# node: common.dbmigrate
"""One-migration-per-db-path-per-process guard for the SqliteStore copies.

Every store's `open_store()` used to re-run `migrate()` (executescript + ADD COLUMN) on EVERY open.
Two costs the RCA flagged: (1) steady-state churn — DDL on every call; (2) a race — N threads
first-opening the same fresh db all run the schema DDL/ALTER at once → "database is locked" /
"duplicate column". This guard fixes both with no schema-version counter to maintain:

    with migrate_once(self.db_path) as do:
        if do:
            ...run the existing migrate body...

`do` is True exactly once per (db_path, process), under a process-wide lock, so the first open
migrates while any concurrent opener waits and then skips. A new process (deploy / schema change)
re-migrates. Tests use fresh temp paths, so they always migrate.
"""
import contextlib
import threading

_done: set[str] = set()
_lock = threading.Lock()


@contextlib.contextmanager
def migrate_once(db_path):
    """Yield True to the FIRST caller for this db_path in this process (holding a lock across the
    migration so concurrent first-openers serialize), False to every caller after it succeeds."""
    if db_path in _done:
        yield False
        return
    with _lock:
        if db_path in _done:
            yield False
            return
        yield True                 # caller runs the migration under the lock
        _done.add(db_path)         # only reached if the body did not raise → mark done


def _self_check():
    import tempfile
    import os
    p = os.path.join(tempfile.mkdtemp(), "x.db")
    calls = []
    for _ in range(3):
        with migrate_once(p) as do:
            if do:
                calls.append(1)
    assert len(calls) == 1, "migrate body runs exactly once per db_path"
    # a failed migration does NOT mark done (so a retry can migrate)
    q = os.path.join(tempfile.mkdtemp(), "y.db")
    try:
        with migrate_once(q) as do:
            assert do
            raise ValueError("boom")
    except ValueError:
        pass
    with migrate_once(q) as do:
        assert do, "after a failed migration, the next call retries"
    print("common.dbmigrate: ok")


if __name__ == "__main__":
    _self_check()
