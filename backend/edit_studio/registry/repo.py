# node: edit_studio.registry.repo
"""The thin repository surface the Build glue calls.

Everything is PRIVATE per account by physical isolation: each account's store is a
separate SQLite file (store.open_store scopes the path by account), so account B's
store simply cannot see account A's rows — no WHERE-account filter can be
forgotten. The `account` column is stored for provenance / defense-in-depth and is
taken from the store, never guessed.

The cache (find_cached): the seed is composer.snapshot_seed(resource + style@version
+ prompt + target + decisions). A Build computes it, create_job stores it; a later
Build with the same seed is a cache HIT → its plan_ref + newest asset come back and
nothing is re-rendered. Re-render replays that plan_ref; Regenerate (regenerate=True)
bypasses the cache so a fresh plan is authored.

    from edit_studio.engine.composer import snapshot_seed
    from edit_studio.registry import store, repo, sync
    s = store.open_store()                       # active account
    sync.sync_styles(s)                          # catalog -> db (idempotent)
    seed = snapshot_seed(composer_input, decisions)
    hit = repo.find_cached(s, seed)
    if hit is None:
        job = repo.create_job(s, style_ids=["mg.liquid@0.1.0"], prompt=p,
                              content_type="reel", target_aspect="9:16",
                              seed=seed, plan_ref="cas://plan/…")
        repo.record_asset(s, job["id"], kind="video", drive_ref="drive://…",
                          duration=22.0, aspect="9:16")
        repo.settle_job(s, job["id"], "done")
"""
from __future__ import annotations

import json
import uuid

from edit_studio.registry.store import now_iso

# Re-export so callers have one import surface; the seed is engine-owned logic.
from edit_studio.engine.composer import snapshot_seed  # noqa: F401
from edit_studio.registry.sync import sync_styles, styles_feed  # noqa: F401


def _id():
    return uuid.uuid4().hex


def _loads(v, default):
    return json.loads(v) if v else default


# --------------------------------------------------------------------------- jobs
def create_job(store, *, style_ids, prompt, content_type, target_aspect,
               seed, plan_ref=None, status="pending", job_kind="build"):
    """Record one Build. style_ids are "id@version" strings (version-pinned so a
    retired style stays resolvable). seed (LOCKED) is the cache key; plan_ref
    (LOCKED) points at the stored EDL (may be filled later by settle). job_kind
    ('build'|'tool') structurally separates the Build and tool-run keyspaces so a
    tool-run lookup can never return a Build job. -> job dict."""
    row = {
        "id": _id(), "account": store.account, "style_ids": json.dumps(list(style_ids)),
        "prompt": prompt, "content_type": content_type, "target_aspect": target_aspect,
        "plan_ref": plan_ref, "seed": seed, "status": status, "job_kind": job_kind,
        "created_at": now_iso(),
    }
    store.upsert("edit_jobs", row)
    return _job_out(row)


def settle_job(store, job_id, status, plan_ref=None):
    """Move a job to a terminal/intermediate status (done|failed|rendering) and,
    optionally, pin the authored plan_ref. -> the updated job dict, or None."""
    row = store.get("edit_jobs", {"id": job_id})
    if not row:
        return None
    row["status"] = status
    if plan_ref is not None:
        row["plan_ref"] = plan_ref
    store.upsert("edit_jobs", row)
    return _job_out(row)


# --------------------------------------------------------------------------- cache
def find_cached(store, seed, regenerate=False):
    """Cache lookup by seed. Returns {"job": job, "asset": newest_asset_or_None} for
    the newest job with that seed, else None (a miss). regenerate=True always misses
    (the user asked for a fresh authoring). A hit's job carries plan_ref for replay."""
    if regenerate:
        return None
    # Only a DONE job is a cache hit — a failed/building job with the same seed must not block a retry.
    # job_kind='build' structurally excludes tool-run rows that share the seed keyspace (R-8 guard).
    rows = store.query(
        "SELECT * FROM edit_jobs WHERE seed = ? AND status = 'done' AND job_kind = 'build' "
        "ORDER BY created_at DESC LIMIT 1", (seed,))
    if not rows:
        return None
    job = _job_out(rows[0])
    assets = store.query(
        "SELECT * FROM edit_assets WHERE job_id = ? ORDER BY created_at DESC LIMIT 1",
        (job["id"],))
    return {"job": job, "asset": assets[0] if assets else None}


# ----------------------------------------------------------------------- tool runs (D9/D11)
def tool_seed(input_hash: str, tool_id: str, version: str, params: dict | None) -> str:
    """The tool-run cache key: hash(input + tool@version + params). A tool VERSION bump alone
    misses the cache (so a re-onboarded tool never serves a stale artifact)."""
    blob = json.dumps({"in": input_hash, "tool": f"{tool_id}@{version}", "params": params or {}},
                      sort_keys=True, separators=(",", ":"))
    return "tool:" + __import__("hashlib").sha256(blob.encode()).hexdigest()[:16]


def find_cached_tool(store, seed):
    """Tool-run cache lookup by seed. Returns {"job", "artifact_ref"} for the newest DONE tool run
    with that seed, else None. job_kind='tool' so a Build job can never be returned here."""
    rows = store.query(
        "SELECT * FROM edit_jobs WHERE seed = ? AND status = 'done' AND job_kind = 'tool' "
        "ORDER BY created_at DESC LIMIT 1", (seed,))
    if not rows:
        return None
    job = _job_out(rows[0])
    assets = store.query(
        "SELECT * FROM edit_assets WHERE job_id = ? ORDER BY created_at DESC LIMIT 1", (job["id"],))
    ref = assets[0]["drive_ref"] if assets else None
    return {"job": job, "artifact_ref": ref}


def record_tool_run(store, *, tool_id, version, seed, artifact_ref, artifact_type):
    """Persist one successful tool run: a DONE tool-kind edit_job + an edit_asset holding the typed
    artifact's cas ref (kind='artifact'). Reuses the existing job/asset tables (no new tables)."""
    job = create_job(store, style_ids=[f"{tool_id}@{version}"], prompt=None,
                     content_type=artifact_type, target_aspect=None, seed=seed,
                     plan_ref=None, status="rendering", job_kind="tool")
    record_asset(store, job["id"], kind="artifact", drive_ref=artifact_ref)
    settle_job(store, job["id"], "done")
    return {"job": job, "artifact_ref": artifact_ref}


# --------------------------------------------------------------------------- assets
def record_asset(store, job_id, *, kind, drive_ref, duration=None, aspect=None, local_path=None):
    """Record one hosted output for a job. -> asset dict. `local_path` is the rendered MP4 on this
    box (so /asset can stream it inline); `drive_ref` is the durable Drive copy."""
    row = {
        "id": _id(), "job_id": job_id, "account": store.account, "kind": kind,
        "drive_ref": drive_ref, "local_path": local_path, "duration": duration, "aspect": aspect,
        "created_at": now_iso(),
    }
    store.upsert("edit_assets", row)
    return row


# --------------------------------------------------------------------------- feedback
def add_feedback(store, asset_id, *, rating, note=None):
    """Record 👍/👎/report on an asset. rating: 'up'|'down'|'report'. -> feedback dict."""
    row = {
        "id": _id(), "asset_id": asset_id, "account": store.account,
        "rating": rating, "note": note, "created_at": now_iso(),
    }
    store.upsert("edit_feedback", row)
    return row


# --------------------------------------------------------------------------- styles
def list_styles(store, content_type=None):
    """The catalog visible to THIS account: every live (non-retired) public style
    plus this account's own private ones, optionally filtered to a content_type.
    Retired versions are hidden from the picker but still resolve for prior jobs."""
    rows = store.query(
        "SELECT * FROM styles WHERE retired_at IS NULL "
        "AND (visibility = 'public' OR owner = ?) ORDER BY id, version",
        (store.account,))
    out = [_style_out(r) for r in rows]
    if content_type:
        out = [r for r in out if content_type in r["content_types"]]
    return out


def resolve_style(store, style_id, version):
    """Resolve one style version EVEN IF retired — a job that pinned it must still
    replay. -> style dict or None."""
    r = store.get("styles", {"id": style_id, "version": version})
    return _style_out(r) if r else None


def retire_style(store, style_id, version):
    """Soft-delete (retire) a style version. NEVER hard-deletes: a job that
    references this version keeps resolving it. -> the retired style dict or None."""
    r = store.get("styles", {"id": style_id, "version": version})
    if not r:
        return None
    r["retired_at"] = now_iso()
    store.upsert("styles", r)
    return _style_out(r)


# --------------------------------------------------------------------------- shaping
def _job_out(r):
    r = dict(r)
    r["style_ids"] = _loads(r.get("style_ids"), [])
    return r


def _style_out(r):
    r = dict(r)
    r["content_types"] = _loads(r.get("content_types"), [])
    r["engine_stack"] = _loads(r.get("engine_stack"), [])
    r["lineage"] = _loads(r.get("lineage"), None)
    return r


# --------------------------------------------------------------------------- self-check
def _self_check():
    import os
    import tempfile
    from edit_studio.registry import store as store_mod

    tmp = tempfile.mkdtemp()

    def _store(acct):
        # explicit db_path = one physical file per account (what account_scoped does
        # in production); keeps the check hermetic (no config.json needed).
        return store_mod.open_store(account=acct, db_path=os.path.join(tmp, acct, "edit_studio.db"))

    a = _store("acct_a")

    # 1. sync the REAL catalog -> styles rows; idempotent (re-sync = same count).
    n1 = sync_styles(a)
    assert n1 > 0, "sync should land styles from the tree"
    n2 = sync_styles(a)
    assert n1 == n2, ("sync must be idempotent", n1, n2)
    assert len(a.query("SELECT * FROM styles")) == n1, "re-sync must not duplicate rows"

    # a listed style carries the LOCKED fields decoded (shape + engine_stack).
    styles = list_styles(a)
    assert styles, "catalog should be visible"
    picked = next((s for s in styles if s["engine_stack"]), styles[0])
    assert isinstance(picked["engine_stack"], list) and isinstance(picked["content_types"], list)
    sid, sver = picked["id"], picked["version"]

    # parent grouping is populated for EVERY style (migration backfill + sync): a
    # vendored style carries its source.repo as parent_repo + a friendly label; no
    # style is left without a section (unparented => "General"). Account-agnostic.
    assert all(s["parent_label"] for s in styles), "every style must have a section label"
    lemo = [s for s in styles if s["parent_repo"] == "lemomo-ai/lemo-opuscar"]
    assert lemo and all(s["parent_label"] == "Lemo" for s in lemo), "known repo maps to its label"

    # content_type filter actually narrows.
    reels = list_styles(a, content_type="reel")
    assert all("reel" in s["content_types"] for s in reels), "filter must hold"

    # a PRIVATE style is visible only to its owner (the visibility clause).
    a.upsert("styles", {"id": "priv.one", "version": "1", "visibility": "private",
                        "owner": "acct_b", "content_types": "[\"reel\"]",
                        "engine_stack": "[]", "created_at": now_iso()})
    assert not any(s["id"] == "priv.one" for s in list_styles(a)), "acct_a must not see acct_b's private style"

    # 2. a Build: create a job, record an asset, settle it.
    seed = snapshot_seed(_fake_input(), {"beats": 8})
    job = create_job(a, style_ids=[f"{sid}@{sver}"], prompt="explain X",
                     content_type="reel", target_aspect="9:16", seed=seed,
                     plan_ref="cas://plan/aa")
    asset = record_asset(a, job["id"], kind="video", drive_ref="drive://v1",
                         duration=22.0, aspect="9:16")
    settle_job(a, job["id"], "done")
    assert create_job and job["account"] == "acct_a" and job["style_ids"] == [f"{sid}@{sver}"]

    # 3. same seed => cache HIT (plan_ref + asset come back); Regenerate bypasses.
    hit = find_cached(a, seed)
    assert hit and hit["job"]["plan_ref"] == "cas://plan/aa", "same seed must hit"
    assert hit["asset"]["id"] == asset["id"], "hit returns the newest asset"
    assert find_cached(a, seed, regenerate=True) is None, "Regenerate must bypass the cache"
    assert find_cached(a, "edit:nope") is None, "an unknown seed is a miss"

    # 4. feedback round-trips.
    fb = add_feedback(a, asset["id"], rating="up", note="clean")
    assert a.get("edit_feedback", {"id": fb["id"]})["rating"] == "up"

    # 5. cross-account isolation: account B (own file) sees NONE of A's job/asset/feedback.
    b = _store("acct_b")
    sync_styles(b)                                   # B has its own catalog copy
    assert b.query("SELECT * FROM edit_jobs WHERE seed = ?", (seed,)) == [], "B must not see A's job"
    assert find_cached(b, seed) is None, "cache is per account"
    assert b.get("edit_assets", {"id": asset["id"]}) is None, "B must not see A's asset"
    assert b.get("edit_feedback", {"id": fb["id"]}) is None, "B must not see A's feedback"

    # 5b. tool-run keyspace is structurally separated from Builds (R-8): a tool run and a Build may
    #     share a seed string, but find_cached (build) and find_cached_tool never cross.
    collide = "edit:collide-seed"
    bjob = create_job(a, style_ids=["s@1"], prompt="b", content_type="reel", target_aspect="9:16",
                      seed=collide, plan_ref="plan://b")
    record_asset(a, bjob["id"], kind="video", drive_ref="drive://b")
    settle_job(a, bjob["id"], "done")
    record_tool_run(a, tool_id="edit.silence_cut", version="v1", seed=collide,
                    artifact_ref="cas://tool/cut-list/sha256-xx", artifact_type="cut-list")
    bhit = find_cached(a, collide)
    thit = find_cached_tool(a, collide)
    assert bhit and bhit["job"]["job_kind"] == "build", "build lookup returns the build job"
    assert thit and thit["job"]["job_kind"] == "tool", "tool lookup returns the tool run"
    assert thit["artifact_ref"] == "cas://tool/cut-list/sha256-xx", thit
    assert bhit["job"]["id"] != thit["job"]["id"], "the two keyspaces never cross on a shared seed"
    # tool_seed: a version bump alone misses (different key).
    assert tool_seed("h", "t", "1", {"x": 1}) != tool_seed("h", "t", "2", {"x": 1}), "version bump misses"
    assert tool_seed("h", "t", "1", {"x": 1}) == tool_seed("h", "t", "1", {"x": 1}), "stable key"

    # 6. a RETIRED style keeps a referencing job resolvable (soft-delete, never hard).
    retire_style(a, sid, sver)
    assert all(not (s["id"] == sid and s["version"] == sver) for s in list_styles(a)), \
        "retired version must leave the picker"
    assert resolve_style(a, sid, sver) is not None, "but the pinned version still resolves for its job"
    assert a.get("styles", {"id": sid, "version": sver}) is not None, "retire must not hard-delete"

    a.close()
    b.close()
    print("edit_studio.registry.repo self-check: OK")


def _fake_input():
    """A minimal ComposerInput the self-check can seed from without the engine's model."""
    from edit_studio.engine.composer import ComposerInput
    return ComposerInput(style_spec="…", reference_code=[{"path": "film.js", "sha": "aa"}],
                         prompt="explain X", content_type="reel", target_aspect="9:16")


if __name__ == "__main__":
    _self_check()
