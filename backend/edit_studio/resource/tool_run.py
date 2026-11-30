# node: edit_studio.resource
"""Tool-run orchestration (Developer ask 11) — run processing tools in the normalize/brief layer and
thread their TYPED artifacts onto the normalized resource.

This is the one place that DECIDES which tools to run on a resource (matching a tool's declared
input_kinds against the resource kind, gated by the user's selection) and RUNS them, cache-first,
recording each as a tool-kind edit job keyed hash(input + tool@version + params). The composer never
runs a tool — it reads the finished normalized_resource (whose `artifacts` block this fills) BY TYPE.

Contract it keeps (same as resource.normalize):
  - a missing/uninstalled tool → a tool-scoped `runtime_blocked` status, WITHOUT flipping an
    otherwise-ok base resource and without crashing;
  - a real tool failure (the runner raises) → routed to the Error Log via common.obs, then re-raised
    so the worker settles the job failed;
  - a tool blocked on one brief part leaves the others intact (the caller runs orchestrate per part).

Seams for the offline self-check: `run_tool` (the per-tool runner), `tools` (the registry list) and
the `store` (the cache) are all injectable, so the check runs with no ffmpeg, no DB file, no network.

    python -m edit_studio.resource.tool_run        # assert-based self-check (offline, fakes)
"""
from __future__ import annotations

import hashlib
import importlib
import os

from edit_studio.registry import repo
from edit_studio.registry.tools import list_tools
from edit_studio.tools import artifacts as artifacts_mod


def _hash_file(path: str) -> str:
    """Content hash of the raw input — the determinism anchor of the tool-run cache key. Streamed so
    a large clip doesn't load into memory."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:32]


def _runner(entrypoint: str):
    """Resolve a tool's entrypoint "<slug>:run" to the vendored runner callable."""
    slug = (entrypoint or "").split(":", 1)[0]
    mod = importlib.import_module(f"edit_studio.tools.{slug}.runner")
    return mod.run


def run_tool(store, tool, input_path, *, input_hash, params, artifact_root, run=None, account=None):
    """Run ONE tool on an input, cache-first. Returns a result dict:
      {tool_id, artifact_type, status: ok|runtime_blocked, ref?, data?, cached, reason?}.
    - cache HIT (same input+tool@version+params) → the stored artifact, no re-run;
    - runtime_blocked (tool not installed) → status propagated, nothing cached, base untouched;
    - the runner raising → obs-captured then re-raised (a real failure the worker settles failed)."""
    seed = repo.tool_seed(input_hash, tool["id"], tool["version"], params)
    hit = repo.find_cached_tool(store, seed)
    if hit and hit["artifact_ref"]:
        art = artifacts_mod.load_artifact(artifact_root, hit["artifact_ref"])
        if art:
            return {"tool_id": tool["id"], "artifact_type": tool["artifact_type"], "status": "ok",
                    "ref": art["ref"], "data": art["payload"], "cached": True,
                    "blob_path": _blob_path(art["dir"], art["payload"])}

    run = run or _runner(tool["entrypoint"])
    try:
        res = run(input_path, params)
    except Exception as e:  # noqa: BLE001 — a real tool failure: capture to the Error Log, then re-raise
        _capture(f"tool {tool['id']} failed on {os.path.basename(input_path)}: {type(e).__name__}: {e}",
                 account)
        raise

    if (res or {}).get("status") != "ok":
        # not installed / nothing to do → a tool-scoped degrade; never cached, base resource untouched.
        return {"tool_id": tool["id"], "artifact_type": tool["artifact_type"],
                "status": "runtime_blocked", "cached": False,
                "reason": (res or {}).get("reason", "tool unavailable")}

    payload = res["payload"]
    # Phase 3: a tool may return a binary sidecar (normalized-audio's WAV blob) alongside its JSON
    # payload — thread it to the store so the cas artifact carries the bytes, resolvable off its dir.
    handle = artifacts_mod.store_artifact(
        artifact_root, tool["artifact_type"], payload, blob_path=res.get("blob_path"),
        provenance={"tool": tool["id"], "version": tool["version"], "input_hash": input_hash,
                    "params": params, "source": tool.get("source")})
    repo.record_tool_run(store, tool_id=tool["id"], version=tool["version"], seed=seed,
                         artifact_ref=handle["ref"], artifact_type=tool["artifact_type"])
    return {"tool_id": tool["id"], "artifact_type": tool["artifact_type"], "status": "ok",
            "ref": handle["ref"], "data": payload, "cached": False,
            "blob_path": _blob_path(handle["dir"], payload)}


def _blob_path(artifact_dir: str, payload: dict) -> str | None:
    """Absolute path of a typed artifact's binary sidecar (e.g. normalized-audio's WAV), or None when
    the artifact is JSON-only. Threaded onto the attached artifact so a render-time consumer (the audio
    mux) can read the blob off the plan without re-resolving the tool artifact store."""
    blob = (payload or {}).get("blob")
    return os.path.join(artifact_dir, str(blob)) if blob else None


def orchestrate(store, normalized, *, kind, input_path, selection, artifact_root,
                run_tool_fn=None, tools=None, account=None):
    """Decide + run the applicable tools for ONE resource and thread their typed artifacts onto
    `normalized` (mutated + returned). `selection` gates which tools run and carries their params:

        {"enabled": bool, "tools": ["edit.silence_cut", ...]|None (None = all applicable),
         "params": {"edit.silence_cut": {"floor_db": -30, "gap_s": 0.5}, ...}}

    When `enabled` is false (or no tool matches) nothing runs and `normalized` is returned unchanged —
    an un-tidied build. Otherwise every applicable tool runs cache-first; `normalized["artifacts"]`
    gets one {type, ref, data} per OK tool (read by type downstream) and `normalized["tools"]` records
    every tool's availability ({status, reason?}) so the UI can show a per-tool unavailable state. A
    runtime_blocked tool does NOT flip the base resource. A runner raising propagates (job fails)."""
    normalized = normalized or {}
    selection = selection or {}
    normalized.setdefault("tools", {})
    if not selection.get("enabled"):
        return normalized

    applicable = [t for t in (tools if tools is not None else list_tools(store, input_kind=kind))]
    want = selection.get("tools")
    if want:
        applicable = [t for t in applicable if t["id"] in want]
    if not applicable:
        return normalized

    input_hash = _hash_file(input_path)
    run_tool_fn = run_tool_fn or run_tool
    arts = list(normalized.get("artifacts") or [])
    for t in applicable:
        params = _params_for(t, (selection.get("params") or {}).get(t["id"]))
        res = run_tool_fn(store, t, input_path, input_hash=input_hash, params=params,
                          artifact_root=artifact_root, account=account)
        normalized["tools"][t["id"]] = {"status": res["status"], "artifact_type": t["artifact_type"],
                                        "reason": res.get("reason"), "cached": res.get("cached", False)}
        if res["status"] == "ok":
            art = {"type": res["artifact_type"], "ref": res["ref"], "data": res["data"]}
            if res.get("blob_path"):          # a binary sidecar (normalized-audio) → carry its path
                art["blob_path"] = res["blob_path"]
            arts.append(art)
    normalized["artifacts"] = arts
    return normalized


def _params_for(tool: dict, override: dict | None) -> dict:
    """Resolve params from the tool's params_schema DEFAULTS + the user's overrides (defaults, not
    hardcoded constants — D13). An override for an unknown param is dropped."""
    schema = tool.get("params_schema") or {}
    params = {k: v.get("default") for k, v in schema.items() if isinstance(v, dict)}
    for k, v in (override or {}).items():
        if k in schema:
            params[k] = v
    return params


def availability(tool: dict) -> dict:
    """Cheap pre-run probe (no execution) of whether a tool can run on THIS box — for the UI's
    per-tool unavailable state. A tool is available if any of its runtime tokens resolves on PATH;
    the ffmpeg-backed tidy tools are available whenever ffmpeg is (the frame store already needs it).
    Returns {id, artifact_type, available, reason}."""
    import shutil
    from edit_studio.resource import framestore
    runtime = tool.get("runtime") or []
    have_ffmpeg = framestore.have_ffmpeg()
    avail = any(shutil.which(tok) for tok in runtime) or ("ffmpeg" in runtime and have_ffmpeg)
    # word-timings runs through the whisper.cpp seam (competitor_research transcribe), whose real
    # binary (whisper-cli/whisper-cpp) is NOT the manifest's conceptual runtime token — probe it for real.
    if not avail and tool.get("artifact_type") == "word-timings":
        avail = _word_timing_live()
    reason = None if avail else f"none of {runtime} installed"
    return {"id": tool["id"], "name": tool.get("name"), "artifact_type": tool["artifact_type"],
            "available": bool(avail), "reason": reason}


def _word_timing_live() -> bool:
    """True when the whisper.cpp seam can actually produce timings on this box (binary + model both
    present) OR whisperx is installed. Mirrors the runner's own order of preference without running it."""
    import shutil
    if shutil.which("whisperx"):
        return True
    try:
        import os as _os
        from competitor_research.ai import transcribe as tr
        model = tr._common.cfg("competitor_research.whisper.model", "ggml-small")
        return bool(tr._whisper_bin()) and _os.path.exists(tr._model_path(model))
    except Exception:  # noqa: BLE001 — any import/probe failure = not available (degrade, never crash)
        return False


def _capture(message: str, account) -> None:
    try:
        from common import obs
        obs.capture("edit_studio", message, location="edit_studio.resource.tool_run", account=account)
    except Exception:  # pragma: no cover
        pass


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    import tempfile
    from edit_studio.registry import store as store_mod
    from edit_studio.registry import tools as tools_mod

    tmp = tempfile.mkdtemp(prefix="edit_studio_toolrun_")
    art_root = os.path.join(tmp, "artifacts")
    s = store_mod.open_store(account="acct_tr", db_path=os.path.join(tmp, "a", "edit_studio.db"))
    tools_mod.sync_tools(s)

    # a stand-in "footage" input file (bytes hashed for the input id — no ffmpeg needed).
    clip = os.path.join(tmp, "clip.mp4")
    open(clip, "wb").write(b"\x00" * 4096)

    sc = next(t for t in list_tools(s, input_kind="footage") if t["id"] == "edit.silence_cut")

    # a fake runner: OK on the first call producing a cut-list, counting real runs (to prove caching).
    runs = {"n": 0}
    cutlist = {"segments": [{"t0": 0.0, "t1": 1.0, "keep": True}, {"t0": 1.0, "t1": 1.5, "keep": False}],
               "removed_s": 0.5}

    def fake_run(store, tool, path, *, input_hash, params, artifact_root, account=None):
        return run_tool(store, tool, path, input_hash=input_hash, params=params,
                        artifact_root=artifact_root, account=account,
                        run=lambda p, pr: (runs.__setitem__("n", runs["n"] + 1)
                                           or {"status": "ok", "payload": cutlist}))

    # 1. orchestrate (tidy ON): the cut-list is attached to the resource BY TYPE; availability recorded.
    norm = {"kind": "footage", "frames_manifest": {"a": {"frame_count": 25, "fps_src": 25}}}
    out = orchestrate(s, norm, kind="footage", input_path=clip,
                      selection={"enabled": True, "tools": ["edit.silence_cut"]},
                      artifact_root=art_root, run_tool_fn=fake_run, tools=[sc])
    arts = out["artifacts"]
    assert len(arts) == 1 and arts[0]["type"] == "cut-list" and arts[0]["data"]["removed_s"] == 0.5, arts
    assert out["tools"]["edit.silence_cut"]["status"] == "ok", out["tools"]
    assert runs["n"] == 1, ("ran once", runs)

    # 2. a RE-RUN on the same input+tool+params is a cache HIT — the runner is NOT called again.
    norm2 = {"kind": "footage"}
    out2 = orchestrate(s, norm2, kind="footage", input_path=clip,
                       selection={"enabled": True, "tools": ["edit.silence_cut"]},
                       artifact_root=art_root, run_tool_fn=fake_run, tools=[sc])
    assert out2["artifacts"][0]["data"] == cutlist and out2["tools"]["edit.silence_cut"]["cached"], out2
    assert runs["n"] == 1, ("cache hit must not re-run the tool", runs)

    # 3. a tool VERSION bump alone MISSES the cache (re-runs) — no stale artifact.
    sc_v2 = dict(sc, version="v2-bump")
    orchestrate(s, {"kind": "footage"}, kind="footage", input_path=clip,
                selection={"enabled": True, "tools": ["edit.silence_cut"]},
                artifact_root=art_root, run_tool_fn=fake_run, tools=[sc_v2])
    assert runs["n"] == 2, ("version bump must miss + re-run", runs)

    # 4. tidy OFF → nothing runs, no artifacts, base resource unchanged.
    off = orchestrate(s, {"kind": "footage", "frame_store_ref": "cas://frames/x"},
                      kind="footage", input_path=clip, selection={"enabled": False},
                      artifact_root=art_root, run_tool_fn=fake_run, tools=[sc])
    assert not off.get("artifacts") and off["frame_store_ref"] == "cas://frames/x", off

    # 5. a runtime_blocked tool DEGRADES per-tool without flipping the otherwise-ok base resource.
    def blocked_run(store, tool, path, *, input_hash, params, artifact_root, account=None):
        return {"tool_id": tool["id"], "artifact_type": tool["artifact_type"],
                "status": "runtime_blocked", "cached": False, "reason": "not installed"}
    base = {"kind": "footage", "frame_store_ref": "cas://frames/ok", "status": "ok"}
    db = orchestrate(s, base, kind="footage", input_path=clip,
                     selection={"enabled": True, "tools": ["edit.word_timing"]},
                     artifact_root=art_root, run_tool_fn=blocked_run,
                     tools=[next(t for t in list_tools(s) if t["id"] == "edit.word_timing")])
    assert db["status"] == "ok" and db["frame_store_ref"] == "cas://frames/ok", "base not flipped"
    assert db["tools"]["edit.word_timing"]["status"] == "runtime_blocked" and not db.get("artifacts"), db

    # 6. a runner that RAISES routes to the Error Log and propagates (the worker settles failed).
    import sys
    import types as _types
    captured = []
    fake_obs = _types.ModuleType("common.obs")
    fake_obs.capture = lambda *a, **k: captured.append((a, k))
    saved = sys.modules.get("common.obs")
    sys.modules["common.obs"] = fake_obs
    try:
        def boom(p, pr):
            raise RuntimeError("tool blew up")
        raised = False
        try:
            run_tool(s, sc, clip, input_hash="zz", params={}, artifact_root=art_root, run=boom)
        except RuntimeError:
            raised = True
        assert raised and captured, ("real failure must capture + raise", captured)
    finally:
        if saved is not None:
            sys.modules["common.obs"] = saved
        else:
            sys.modules.pop("common.obs", None)

    s.close()
    print("edit_studio.resource.tool_run self-check: OK "
          "(attach-by-type, cache hit, version-bump miss, tidy-off, per-tool degrade, failure routing)")


if __name__ == "__main__":
    _self_check()
