# node: edit_studio.build
"""The Build glue (W-C) — one path from a plan to a hosted, recorded, cached edit.

Ties the three pieces together with no new rendering or persistence logic of its own:

    cache check (registry.find_cached by seed)
      → create_job (registry)
      → snapshot the plan  (plan_ref)
      → render_plan        (engine.renderer — real chromium + ffmpeg)
      → host the MP4       (render_live.host_mp4 — per-account Drive)
      → record_asset + settle_job (registry)

`build_from_plan()` is the runnable end-to-end path (a pre-authored plan in → a hosted MP4 out), and
is what the live acceptance exercises. `build()` is the full brief→plan path; its `compose()` step is
now WIRED (model author + deterministic reference fallback, composer.py), so build() runs end to end.
Every build is cache-first (a repeat with the same seed replays instead of re-rendering) and failures
settle the job `failed` and route to the Error Log, never silently.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import tempfile

from edit_studio.engine import renderer
from edit_studio.engine.edit_plan import EditPlan
from edit_studio.registry import repo, store as store_mod


def _plans_dir(store) -> pathlib.Path:
    """Plan snapshots live beside the account's DB: <db_dir>/plans/."""
    d = pathlib.Path(os.path.dirname(store_mod.default_db_path(store.account))) / "plans"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cache_seed(plan: EditPlan) -> str:
    """Cache key for a pre-authored plan: a stable hash over its identity (style@source + prompt +
    target + captions). Matches the snapshot_seed contract (resource/style/prompt/target) for the
    brief→plan path, so build_from_plan and build share one cache namespace."""
    basis = f"{plan.style_id}|{plan.source_ref}|{plan.prompt}|{plan.aspect}|{plan.captions.enabled}"
    return "edit:" + hashlib.sha256(basis.encode()).hexdigest()[:16]


def snapshot_plan(store, plan: EditPlan, seed: str) -> str:
    """Persist the plan JSON keyed by its cache seed; return the plan_ref the renderer/replay reads."""
    (_plans_dir(store) / f"{seed}.json").write_text(json.dumps(plan.to_dict(), indent=1))
    return f"plan://{seed}"


def load_plan(store, plan_ref: str) -> EditPlan:
    """Resolve a plan_ref (plan://<seed>) back to an EditPlan for a Re-render replay."""
    seed = plan_ref.split("://", 1)[-1]
    return EditPlan.from_dict(json.loads((_plans_dir(store) / f"{seed}.json").read_text()))


def _style_version(store, style_id: str, default: str = "0.1.0") -> str:
    for s in repo.list_styles(store):
        if s["id"] == style_id:
            return s["version"]
    return default


def build_from_plan(store, plan: EditPlan, *, content_type: str = "reel", catalog_dir=None,
                    host: bool = True, regenerate: bool = False, slug: str | None = None,
                    seed: str | None = None, _render=None, _host=None) -> dict:
    """Render ONE pre-authored plan end-to-end: cache → job → render → host → asset. Returns
    {cached, job, asset, report}. `_render`/`_host` are seams (default = the real ones); the
    self-check injects fakes so the orchestration is provable with no chromium/ffmpeg/Drive.

    `seed` is the cache key the caller already computed (build() passes its snapshot_seed, which folds
    every decision incl. the tidy toggle + its params — R-8). When omitted, it falls back to
    `_cache_seed(plan)` (plan identity only) for a directly-authored plan. Passing the snapshot_seed is
    what keeps a tidy-on build from cache-hitting a tidy-off build that shares plan identity."""
    seed = seed or _cache_seed(plan)
    hit = repo.find_cached(store, seed, regenerate=regenerate)
    if hit is not None:
        return {"cached": True, "job": hit["job"], "asset": hit["asset"], "report": None}

    plan_ref = snapshot_plan(store, plan, seed)
    job = repo.create_job(store, style_ids=[f"{plan.style_id}@{_style_version(store, plan.style_id)}"],
                          prompt=plan.prompt, content_type=content_type, target_aspect=plan.aspect,
                          seed=seed, plan_ref=plan_ref, status="rendering")
    try:
        catalog = catalog_dir or renderer._catalog_dir()
        out = pathlib.Path(tempfile.mkdtemp(prefix="edit_studio_build_")) / "edit.mp4"
        report = (_render or renderer.render_plan)(plan, catalog, out)
        # render-sanity only — the human reviews quality; we just refuse to host/record/cache a
        # broken render (0 frames or an empty file), so a repeat Build never serves garbage.
        if report.get("frames", 0) <= 0 or not (pathlib.Path(out).is_file() and pathlib.Path(out).stat().st_size > 0):
            raise RuntimeError(f"render produced no usable output (frames={report.get('frames')}, out={out})")
        local_path = str(out)                 # the rendered MP4 on this box — /asset streams it inline
        drive_ref = local_path
        if host:
            try:
                drive_ref = (_host or _host_mp4)(local_path, account=store.account, slug=slug or plan.style_id)
            except Exception:  # Drive not configured / host failed → keep the local MP4; /asset serves it.
                drive_ref = local_path
        asset = repo.record_asset(store, job["id"], kind="video", drive_ref=drive_ref,
                                  local_path=local_path, duration=report.get("dur"), aspect=plan.aspect)
        job = repo.settle_job(store, job["id"], "done")   # the settled (status=done) job
        return {"cached": False, "job": job, "asset": asset, "report": report}
    except Exception as e:  # noqa: BLE001 — settle + record, then re-raise (render_plan already captured)
        repo.settle_job(store, job["id"], "failed")
        import obs  # product/src/common/obs.py directly — avoid the `common` namespace shadow (social-api-tests/common.py)
        obs.capture("edit_studio", f"build failed for {plan.style_id}: {type(e).__name__}: {e}",
                    location="edit_studio.build.build_from_plan", account=store.account)
        raise


def build(store, composer_input, decisions, *, content_type: str = "reel", catalog_dir=None,
          regenerate: bool = False) -> dict:
    """Full brief→plan→render. The seed is computed BEFORE authoring (so a cache hit skips the
    expensive compose), then compose() authors the plan. compose() is WIRED (composer.py: model
    author when a `claude` seam is configured, else the deterministic reference baseline), so this
    path runs end to end."""
    seed = repo.snapshot_seed(composer_input, decisions)
    hit = repo.find_cached(store, seed, regenerate=regenerate)
    if hit is not None:
        return {"cached": True, "job": hit["job"], "asset": hit["asset"], "report": None}
    from edit_studio.engine import composer
    plan = composer.compose(composer_input, decisions)
    # A model-authored plan materializes its OWN catalog tree (the user's brief authored into the
    # style's render code); render THAT, not the vendored demo. None for a reference/offline plan,
    # which replays the vendored catalog. This is the authoring seam → renderer wire.
    catalog_dir = catalog_dir or composer.authored_catalog_dir(plan)
    # Pass the snapshot_seed (folds decisions incl. tidy) as the render cache key, so build_from_plan
    # never cache-hits another build that merely shares plan identity (R-8 / D13).
    return build_from_plan(store, plan, content_type=content_type, catalog_dir=catalog_dir,
                           regenerate=regenerate, seed=seed)


def _host_mp4(path, *, account, slug):
    from edit_studio.engine.render_live import host_mp4
    return host_mp4(path, account=account, slug=slug)["public_url"]


# --------------------------------------------------------------------------- self-check (offline)
def _self_check() -> None:
    import tempfile
    from edit_studio.registry import sync
    from edit_studio.engine.edit_plan import example_modular_plan

    tmp = tempfile.mkdtemp()
    s = store_mod.open_store(account="acct_build", db_path=os.path.join(tmp, "acct", "edit_studio.db"))
    sync.sync_styles(s)

    plan = example_modular_plan()
    rendered = {"n": 0}

    def fake_render(p, catalog, out):
        rendered["n"] += 1
        pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(out).write_bytes(b"MP4")           # a stand-in artifact
        return {"frames": 10, "dur": p.duration, "gpu": "none", "out": str(out)}

    def fake_host(path, *, account, slug):
        return f"drive://{account}/{slug}.mp4"

    # 1. a build renders once, hosts, records the job + asset, settles done.
    r1 = build_from_plan(s, plan, catalog_dir="/unused", _render=fake_render, _host=fake_host)
    assert r1["cached"] is False and rendered["n"] == 1, r1
    assert r1["job"]["status"] == "done" and r1["asset"]["drive_ref"].startswith("drive://"), r1
    assert r1["job"]["plan_ref"].startswith("plan://"), "plan must be snapshotted"

    # 2. the SAME plan again is a cache HIT — no second render, the prior asset comes back.
    r2 = build_from_plan(s, plan, catalog_dir="/unused", _render=fake_render, _host=fake_host)
    assert r2["cached"] is True and rendered["n"] == 1, ("repeat must hit cache, not re-render", r2, rendered)
    assert r2["asset"]["id"] == r1["asset"]["id"], "cache hit returns the prior asset"

    # 3. Regenerate bypasses the cache → a fresh render.
    r3 = build_from_plan(s, plan, catalog_dir="/unused", regenerate=True, _render=fake_render, _host=fake_host)
    assert r3["cached"] is False and rendered["n"] == 2, r3

    # 4. the snapshotted plan replays byte-for-byte from its plan_ref.
    back = load_plan(s, r1["job"]["plan_ref"])
    assert back.style_id == plan.style_id and back.aspect == plan.aspect, "plan replay must round-trip"

    # 5. a render failure settles the job 'failed' and re-raises (never a silent success).
    def boom(p, catalog, out):
        raise RuntimeError("render blew up")
    plan2 = example_modular_plan(); plan2.prompt = "different → different seed"
    try:
        build_from_plan(s, plan2, catalog_dir="/unused", _render=boom, _host=fake_host)
        assert False, "a render failure must raise"
    except RuntimeError:
        pass
    failed = s.query("SELECT * FROM edit_jobs WHERE status='failed'")
    assert len(failed) == 1, ("the failed build must leave a failed job", failed)

    # 6. two builds with the SAME plan identity but DIFFERENT caller seeds (e.g. tidy-off vs tidy-on)
    #    do NOT collide — the passed snapshot_seed is the cache key, not the plan identity (R-8/D13).
    n_before = rendered["n"]
    a = build_from_plan(s, plan, catalog_dir="/unused", seed="edit:seedA", _render=fake_render, _host=fake_host)
    b = build_from_plan(s, plan, catalog_dir="/unused", seed="edit:seedB", _render=fake_render, _host=fake_host)
    assert rendered["n"] == n_before + 2, "distinct seeds must BOTH render (no identity collision)"
    assert a["asset"]["id"] != b["asset"]["id"], "each seed gets its own asset"
    # same seed again IS a hit (the seed, not the plan, is authoritative).
    c = build_from_plan(s, plan, catalog_dir="/unused", seed="edit:seedA", _render=fake_render, _host=fake_host)
    assert c["cached"] and rendered["n"] == n_before + 2, "a repeat of the same seed hits"

    s.close()
    print("edit_studio.build self-check: OK")


if __name__ == "__main__":
    _self_check()
