# node: edit_studio.web.routes
"""The `/api/edit/*` router — the clickable product surface over the Edit Studio backend.

Thin FastAPI adapter, same shape as trend_radar.web.routes: every handler opens the active
account's store, calls ONE backend function, closes it. No rendering/scoring/persistence logic lives
here — the registry (repo), recommender (recommend) and build glue (build) are the single sources of
truth. Mounted at prefix `/api/edit` by competitor_research/web/app.py, so paths here are bare.

Build is the one expensive step: /build renders ~30s in a BACKGROUND thread and returns a job_id
immediately; the UI polls /jobs/{id} while building. The authoritative, durable record of a build is
the edit_jobs DB row (build() writes it); `_JOBS` below is just the in-process request status for the
poll — PER PROCESS, so a job started on one worker isn't visible to another (fine for the single
local serve; a durable status read would join edit_jobs by seed).
"""
from __future__ import annotations

import json
import os
import pathlib
import threading
import uuid

from fastapi import APIRouter, Body, File, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from edit_studio import build as build_mod
from edit_studio import recommend as recommend_mod
from edit_studio.engine.composer import ComposerInput
from edit_studio.registry import repo, sync
from edit_studio.registry import tools as tools_sync
from edit_studio.registry.store import open_store
from edit_studio.resource import normalize as normalize_mod
from edit_studio.resource import tool_run
from edit_studio.styles import harness
from edit_studio.web import uploads as uploads_mod

# Multipart (File/UploadFile) needs python-multipart — a requirements.txt dep, but gate it like
# competitor_research so a missing install degrades to a clear 501, not an import-time mount failure.
try:
    import multipart as _multipart  # noqa: F401
    _HAVE_MULTIPART = True
except Exception:  # noqa: BLE001
    _HAVE_MULTIPART = False

router = APIRouter()

_STYLES_DIR = pathlib.Path(os.path.dirname(os.path.abspath(harness.__file__)))

# In-process {job_id: {status, asset, cached, error}} — the poll's status (see module docstring).
_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()


# --------------------------------------------------------------------------- helpers
def _open():
    """Active account's store, with the catalog synced in (idempotent; the tree is the SoT).

    ponytail: sync_styles walks the styles tree on every call; it's idempotent and ~80 small dirs, so
    it's fine at local volume. Add a per-account dirty-check if /styles latency shows up."""
    s = open_store()
    sync.sync_styles(s)
    return s


def _slug(style_id: str) -> str:
    return style_id.split(".", 1)[-1]


_DIR_BY_ID: dict[str, pathlib.Path] | None = None


def _dir_by_id() -> dict[str, pathlib.Path]:
    """{manifest id -> style folder}, scanned once. The manifest id drops hyphens
    (lemo.swissmotion) while the folder keeps them (lemo__swiss-motion), so the dir can't be derived
    from the id by string munging — the manifest is the join. All values are inside the styles tree by
    construction, so a lookup of attacker input is a dict miss, never a path escape."""
    global _DIR_BY_ID
    if _DIR_BY_ID is None:
        m: dict[str, pathlib.Path] = {}
        for d in _STYLES_DIR.iterdir():
            if not d.is_dir() or d.name.startswith("_"):
                continue
            mf = d / "manifest.json"
            if not mf.is_file():
                continue
            try:
                sid = json.loads(mf.read_text()).get("id")
            except Exception:  # noqa: BLE001 — a malformed manifest just isn't resolvable
                sid = None
            if sid:
                m[sid] = d
        _DIR_BY_ID = m
    return _DIR_BY_ID


def _style_dir(style_id: str) -> pathlib.Path | None:
    """The style's on-disk folder, resolved via its manifest id. None for an unknown/crafted id."""
    return _dir_by_id().get(style_id)


def _style_card(r: dict) -> dict:
    """Shape a synced style row for the gallery. `name`/`tags` aren't stored on the row, so name is
    the title-cased slug and tags are the engine stack (real, useful filter chips already on the row).
    ponytail: read manifest.name/tags only if curators want display names that diverge from the slug."""
    sid = r["id"]
    name = _slug(sid).replace("-", " ").replace("_", " ").title()
    return {
        "id": sid,
        "name": name,
        "version": r.get("version"),
        "shape": r.get("shape"),
        "content_types": r.get("content_types", []),
        "engine_stack": r.get("engine_stack", []),
        "thumbnail_url": f"/api/edit/styles/{sid}/thumbnail",
        "tags": r.get("engine_stack", []),
        # Gallery grouping (account-agnostic): parent_repo is the key, parent_label the
        # section name the UI collapses on. "General" for unparented/base styles.
        "parent_repo": r.get("parent_repo"),
        "parent_label": r.get("parent_label") or "General",
    }


# --------------------------------------------------------------------------- styles
@router.get("/styles")
def styles(content_type: str = None):
    s = _open()
    try:
        rows = repo.list_styles(s, content_type=content_type)
    finally:
        s.close()
    return [_style_card(r) for r in rows]


@router.get("/styles/{style_id}/thumbnail")
def thumbnail(style_id: str):
    d = _style_dir(style_id)
    jpg = d / "thumbnail.jpg" if d else None
    if jpg is None or not jpg.is_file():
        return JSONResponse(status_code=404, content={"error": f"no thumbnail for {style_id}"})
    return FileResponse(str(jpg), media_type="image/jpeg")


# --------------------------------------------------------------------------- recommend
@router.post("/recommend")
def recommend(body: dict = Body(default={})):
    body = body or {}
    ctx = dict(body.get("resource") or {})
    # Feed the prompt as a free resource signal so token overlap can order same-type styles.
    if body.get("prompt"):
        ctx.setdefault("topic", body["prompt"])
    ct = body.get("content_type")
    s = _open()
    try:
        return recommend_mod.recommend(s, ctx, content_type=ct, top_n=6,
                                       allow_pick_content_type=not ct)
    finally:
        s.close()


# --------------------------------------------------------------------------- tools (footage tidy)
@router.get("/tools")
def tools(input_kind: str = "footage"):
    """The processing tools applicable to a resource kind + whether each can run on THIS box, so the
    tidy toggle can show a per-tool unavailable state rather than failing the build (D13)."""
    s = _open()
    try:
        tools_sync.sync_tools(s)
        rows = tools_sync.list_tools(s, input_kind=input_kind)
    finally:
        s.close()
    return [{**tool_run.availability(t), "params_schema": t.get("params_schema", {})} for t in rows]


@router.post("/tidy/preview")
def tidy_preview(body: dict = Body(default={})):
    """Run the (cheap) tidy detectors on an uploaded footage ref and return the cut/scene decisions
    for the CART before the user builds (D13). Cached as tool runs, so the subsequent Build reuses
    them. The frame store is NOT built here — the detectors read the raw clip directly."""
    body = body or {}
    ref = body.get("asset_ref")
    if not ref:
        return JSONResponse(status_code=400, content={"error": "tidy/preview needs an asset_ref"})
    account = _active_account()
    try:
        raw_path = uploads_mod.path_for(account, ref)
    except FileNotFoundError:
        return JSONResponse(status_code=404, content={"error": f"unknown upload {ref}"})
    s = _open()
    try:
        tools_sync.sync_tools(s)
        norm = {"kind": "footage"}
        tool_run.orchestrate(
            s, norm, kind="footage", input_path=raw_path,
            selection=_tidy_selection({"tidy_enabled": True, "tidy_params": body.get("params") or {},
                                       "tidy_tools": body.get("tools") or []}),
            artifact_root=_work_dir(s, os.path.join("tool_work", "artifacts")), account=account)
    except Exception as e:  # noqa: BLE001 — a real detector failure shouldn't 500 the preview
        return JSONResponse(status_code=200, content={"decisions": None, "error": f"{type(e).__name__}: {e}"})
    finally:
        s.close()
    return {"decisions": _decisions_out(norm)}


# --------------------------------------------------------------------------- build (background)
def _spawn(target, args):
    """The background-render seam (the self-check swaps it for a synchronous runner)."""
    threading.Thread(target=target, args=args, daemon=True).start()


@router.post("/build")
def build(body: dict = Body(default={})):
    body = body or {}
    style_ids = body.get("style_ids") or []
    if not style_ids:
        return JSONResponse(status_code=400, content={"error": "build needs at least one style_id"})
    content_type = body.get("content_type") or "reel"
    params = {
        "style_ids": list(style_ids),
        "prompt": body.get("prompt") or "",
        "content_type": content_type,
        "target_aspect": body.get("target_aspect"),
        "captions_enabled": body.get("captions_enabled", True),
        "mode": body.get("mode") or "specific",
        # The portable BRIEF BUNDLE: text + uploaded-asset refs + links — never laptop paths.
        "script": body.get("script") or "",
        "asset_refs": list(body.get("asset_refs") or []),
        "links": list(body.get("links") or []),
        "comments": body.get("comments") or "",
        "carousel": body.get("carousel") or None,
        "resource": body.get("resource"),          # legacy single-resource (back-compat)
        "regenerate": bool(body.get("regenerate", False)),
        # Footage-tidy rail (D13): the toggle + its silence-floor / dead-air params. Folded into the
        # build seed (via decisions) so a tidy-on build never cache-hits a tidy-off build.
        "tidy_enabled": bool(body.get("tidy_enabled", False)),
        "tidy_params": dict(body.get("tidy_params") or {}),
        "tidy_tools": list(body.get("tidy_tools") or []),   # optional subset; [] = all applicable
        # Speech-synced captions (Developer ask 14, Phase 2): "authored_in" (default) | "from_timing".
        # from_timing runs the word_timing tool on the uploaded clip and burns word-synced captions;
        # the mode + burn params fold into the seed so it never cache-hits an authored_in build.
        "captions_mode": body.get("captions_mode") or "authored_in",
        "caption_params": dict(body.get("caption_params") or {}),
        # Audio muxing (Developer ask 15, Phase 3): "include audio" + an optional "normalize loudness"
        # toggle. When on, the uploaded clip's audio runs through edit.audio_normalize → a normalized-
        # audio artifact, which the render muxes (segment-aligned) into the output. The audio-on +
        # normalize-on flags fold into the seed so audio-on/off (and normalized/raw) don't collide.
        "audio_enabled": bool(body.get("audio_enabled", False)),
        "audio_params": dict(body.get("audio_params") or {}),
    }
    import config
    try:
        account = config.active_account_key()   # the request's bound account (middleware set it)
    except Exception:  # noqa: BLE001 — labeling only; None = the default account the worker binds
        account = None
    job_id = uuid.uuid4().hex
    with _JOBS_LOCK:
        _JOBS[job_id] = {"status": "building", "asset": None, "cached": False, "error": None,
                         "decisions": None}
    _spawn(_do_build, (job_id, account, params))
    return {"job_id": job_id, "status": "building"}


def _do_build(job_id, account, params, *, store_factory=None, build_fn=None, normalize_fn=None):
    """The render worker: bind the account, normalize the resource, author a ComposerInput per the
    chosen style(s), run build() (cache-first), and record the terminal status in `_JOBS`. Every
    failure settles the job 'failed' with a message — never a crash, never a silent success."""
    build_fn = build_fn or build_mod.build
    normalize_fn = normalize_fn or normalize_mod.normalize
    try:
        if store_factory is None:
            import config
            config.use_account(account)          # bind THIS account (not bootstrap) — see memory
            store = open_store()
        else:
            store = store_factory()
        sync.sync_styles(store)
        tools_sync.sync_tools(store)                  # tool catalog (idempotent), like styles
        try:
            norm = _normalize_brief(params, account, normalize_fn, store=store)
            ci, decisions = _composer_input(store, params, norm)
            res = build_fn(store, ci, decisions, content_type=params["content_type"],
                           regenerate=params.get("regenerate", False))
            asset = _asset_out(res.get("asset"))
            with _JOBS_LOCK:
                _JOBS[job_id] = {"status": "done", "asset": asset,
                                 "cached": bool(res.get("cached")), "error": None,
                                 "decisions": _decisions_out(norm)}   # cut/scene decisions + tool availability
        finally:
            store.close()
    except Exception as e:  # noqa: BLE001 — the request-status trust boundary; build() already obs-captured
        with _JOBS_LOCK:
            _JOBS[job_id] = {"status": "failed", "asset": None, "cached": False,
                             "error": f"{type(e).__name__}: {e}", "decisions": None}


def _burn_on(params) -> bool:
    return params.get("captions_mode") == "from_timing"


def _audio_on(params) -> bool:
    return bool(params.get("audio_enabled"))


def _tidy_selection(params):
    """The tool-run selection for a footage build (D13 tidy + Phase-2 caption-burn + Phase-3 audio).
    `params` carry the silence-floor / dead-air / scene thresholds + the audio normalize flag, routed
    per-tool over the schema defaults.

    Which tools run:
      - tidy ON  → the tidy tools (silence/scene/word), `tidy_tools` subset or all applicable;
      - tidy OFF but caption-burn ON → `edit.word_timing` (we need the timings, not the trims);
      - audio ON → ALSO `edit.audio_normalize` (the normalized-audio artifact the mux consumes);
      - all OFF → nothing (`enabled` False)."""
    tidy, burn, audio = params.get("tidy_enabled"), _burn_on(params), _audio_on(params)
    if not (tidy or burn or audio):
        return {"enabled": False}
    if tidy:
        tools = params.get("tidy_tools") or None             # None = all footage-applicable (incl. word_timing)
        if burn and tools is not None and "edit.word_timing" not in tools:
            tools = [*tools, "edit.word_timing"]
    elif burn:
        tools = ["edit.word_timing"]                          # caption-burn only: just the timings
    else:
        tools = []                                            # audio-only: filled below
    # Audio mux needs the normalized-audio artifact; add its tool whenever audio is on. (When `tools`
    # is None = all applicable, edit.audio_normalize is already included.)
    if audio and tools is not None and "edit.audio_normalize" not in tools:
        tools = [*tools, "edit.audio_normalize"]
    ap = params.get("audio_params") or {}
    p = params.get("tidy_params") or {}
    return {
        "enabled": True,
        "tools": tools,
        "params": {
            "edit.silence_cut": {k: p[k] for k in ("floor_db", "gap_s") if k in p},
            "edit.scene_detect": {k: p[k] for k in ("threshold",) if k in p},
            "edit.audio_normalize": _audio_tool_params(ap),
        },
    }


def _audio_tool_params(ap: dict) -> dict:
    """Route the audio control's params onto edit.audio_normalize's schema. `normalize` (loudness on/
    off) + the loudnorm targets; unset keys fall to the tool's schema defaults."""
    out = {}
    if "normalize" in ap:
        out["normalize"] = bool(ap["normalize"])
    for k in ("target_i", "target_tp", "target_lra", "sample_rate", "channels"):
        if k in ap:
            out[k] = ap[k]
    return out


def _work_dir(store, sub):
    """A per-account working dir beside the account's DB (frame store + tool artifacts live here)."""
    from edit_studio.registry import store as store_mod
    d = pathlib.Path(os.path.dirname(store_mod.default_db_path(store.account))) / sub
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def _footage_tidy_norm(params, account, normalize_fn, store):
    """Build a footage frame store from the FIRST uploaded footage clip and run the tidy tools on the
    raw clip (audio-aware silence/scene detection — the frame store is picture-only). Returns the
    footage normalized_resource with the typed artifacts attached BY TYPE, or None if there is no
    footage to tidy. ponytail: Phase-1 tidies the first clip; multi-clip tidy is a later extension."""
    video_ref = next((r for r in (params.get("asset_refs") or [])
                      if uploads_mod.kind_for(r) == "video"), None)
    if not video_ref:
        return None
    raw_path = uploads_mod.path_for(account, video_ref)
    fs_dir = _work_dir(store, os.path.join("tool_work", "frames"))
    norm = normalize_fn({"kind": "footage",
                         "clips": [{"clip": "upload", "src": raw_path, "license": "owned"}]},
                        out_dir=fs_dir, account=account)
    tool_run.orchestrate(store, norm, kind="footage", input_path=raw_path,
                         selection=_tidy_selection(params),
                         artifact_root=_work_dir(store, os.path.join("tool_work", "artifacts")),
                         account=account)
    return norm


def _decisions_out(norm):
    """Surface the cut/scene decisions + per-tool availability from a normalized resource for the UI
    (shown in the cart/result). None when there was no footage-tidy on this build."""
    if not isinstance(norm, dict):
        return None
    arts = norm.get("artifacts") or []
    tools = norm.get("tools") or {}
    if not arts and not tools:
        return None
    by_type = {a["type"]: a.get("data") for a in arts if isinstance(a, dict)}
    cut = by_type.get("cut-list") or {}
    words = (by_type.get("word-timings") or {}).get("words")
    return {
        "tools": tools,
        "cut_list": cut.get("segments"),
        "removed_s": cut.get("removed_s"),
        "source_dur": cut.get("source_dur"),
        "scenes": (by_type.get("scenes") or {}).get("scenes"),
        "kept_segments": sum(1 for s in (cut.get("segments") or []) if s.get("keep")),
        # Phase 2: how many speech words the caption-burn has to work with (None ⇒ no timing artifact,
        # so the burn degrades and the UI can say captions are unavailable rather than silently empty).
        "caption_words": len(words) if words is not None else None,
        # Phase 3: whether a normalized-audio artifact was produced (so the result can say the clip is
        # audible). None/False ⇒ the mux degraded to silent (tool unavailable or the clip had no audio).
        "audio_ready": "normalized-audio" in by_type,
        "audio_duration": (by_type.get("normalized-audio") or {}).get("duration"),
    }


def _normalize_brief(params, account, normalize_fn, store=None):
    """Assemble the portable brief bundle into ONE `normalized_resource` the composer reads.

    When the footage-tidy toggle is on and the brief carries uploaded footage, the footage goes
    through a frame store + the tidy tools (D11/D13) and that footage resource is returned directly,
    so the composer renders inline-footage with the tidied segments.

    Each part runs through resource.normalize: script->beats, each link->scrape, each uploaded ref->
    (video transcript | image OCR), carousel slides pass through with their optional image normalized.
    Uploaded assets arrive as PORTABLE refs — resolved to a local path HERE (server-side) via the
    per-account upload store, never trusted from the client. A legacy single `resource` (no brief
    fields) normalizes alone (back-compat). Returns None for a text-only prompt (nothing to normalize).

    Shape handed to the composer:
        {"kind": "brief", "script": <script-norm|None>, "parts": [<link|video|screenshots norms>],
         "comments": str, "carousel": {"slide_count": int|None, "slides": [{text, part|None}]}|None}
    A normalize failure raises (NormalizationError, obs-captured) → the worker settles the job failed.
    """
    script = (params.get("script") or "").strip()
    links = params.get("links") or []
    asset_refs = params.get("asset_refs") or []
    comments = (params.get("comments") or "").strip()
    carousel = params.get("carousel") or None
    legacy = params.get("resource")

    # Footage rail: when footage was uploaded and EITHER the tidy toggle OR speech-synced captions is
    # on, this footage resource (frame store + typed artifacts: cut-list/scenes and/or word-timings)
    # IS the normalized resource — the inline-footage render of the clip, which the caption-burn pass
    # then captions from its word-timings artifact (Phase 2).
    if store is not None and (params.get("tidy_enabled") or _burn_on(params) or _audio_on(params)):
        tidied = _footage_tidy_norm(params, account, normalize_fn, store)
        if tidied is not None:
            return tidied

    if not (script or links or asset_refs or comments or carousel):
        return normalize_fn(legacy, account=account) if legacy else None

    def _norm_ref(ref):
        # Resolve the portable ref to a real local path (traversal-proof, account-scoped), then
        # normalize by kind. A bad/foreign ref raises FileNotFoundError → job fails, never a 500.
        path = uploads_mod.path_for(account, ref)
        kind = uploads_mod.kind_for(ref)
        if kind == "video":
            return normalize_fn({"kind": "video", "path": path}, account=account)
        if kind == "image":
            return normalize_fn({"kind": "screenshots", "paths": [path]}, account=account)
        raise ValueError(f"upload ref {ref!r} is not a video or image")

    out = {"kind": "brief", "script": None, "parts": [], "comments": comments, "carousel": None}
    if script:
        out["script"] = normalize_fn({"kind": "script", "text": script}, account=account)
    for url in links:
        out["parts"].append(normalize_fn({"kind": "link", "url": url}, account=account))
    for ref in asset_refs:
        out["parts"].append(_norm_ref(ref))
    if legacy:
        out["parts"].append(normalize_fn(legacy, account=account))
    if carousel:
        slides = []
        for sl in carousel.get("slides") or []:
            part = _norm_ref(sl["asset_ref"]) if sl.get("asset_ref") else None
            slides.append({"text": sl.get("text", ""), "part": part})
        out["carousel"] = {"slide_count": carousel.get("slide_count") or (len(slides) or None),
                           "slides": slides}
    return out


def _composer_input(store, params, norm):
    """Author a ComposerInput from the first chosen style's manifest + STYLE.md + render source ref.
    For hybrid (mode 'hybrid', >1 style) decisions['hybrid'] carries the style set as a gap-free
    candidate timeline (base canvas + an even pinned slice per chosen style), which compose() arbitrates.

    ponytail: reference_code is the style's source identity (commit+path), not a per-file content hash —
    enough to key the cache per style; swap to a render-tree hash if cache granularity ever needs it."""
    style_ids = params["style_ids"]
    base_id = style_ids[0]
    d = _style_dir(base_id)
    if d is None:
        raise ValueError(f"unknown style {base_id!r}")
    manifest = json.loads((d / "manifest.json").read_text())
    style_spec = (d / "STYLE.md").read_text() if (d / "STYLE.md").is_file() else ""
    src = manifest.get("source") or {}
    ref = [{"path": src.get("path") or "render",
            "sha": (src.get("commit") or manifest.get("version") or "0")[:12]}]

    ci = ComposerInput(
        style_spec=style_spec, reference_code=ref, prompt=params.get("prompt", ""),
        content_type=params["content_type"], captions_enabled=bool(params.get("captions_enabled", True)),
        target_aspect=params.get("target_aspect"), normalized_resource=norm,
        account=store.account, manifest=manifest,
    )

    decisions: dict = {}
    # D13: fold the tidy toggle + its params into the seed. The tidied SEGMENTS live in the
    # normalized resource (not in the seed, which only folds frame_store_ref), so without this a
    # tidy-on build would cache-hit the tidy-off build and serve the un-tidied asset. snapshot_seed
    # folds `decisions`, so putting the selection here makes tidy-on vs tidy-off compute different seeds.
    if params.get("tidy_enabled"):
        decisions["tidy"] = _tidy_selection(params)
    # Phase 2: the speech-synced caption-burn mode + its params ride decisions → fold into the seed
    # (so from_timing never cache-hits authored_in) and set the plan's caption mode (composer._assemble).
    if _burn_on(params):
        cp = params.get("caption_params") or {}
        decisions["captions"] = {"mode": "from_timing",
                                 "position": cp.get("position", "bottom"),
                                 "font_scale": cp.get("font_scale", 1.0)}
    # Phase 3: fold the audio-mux control (include-audio + normalize-loudness) into decisions → the
    # seed (so audio-on never cache-hits audio-off, and normalized vs raw differ) and the plan's
    # engine.audio ("mux"), which the renderer keys the audio-mux pass on (composer._assemble).
    if _audio_on(params):
        ap = params.get("audio_params") or {}
        decisions["audio"] = {"enabled": True, "normalize": bool(ap.get("normalize", True))}
    if params.get("mode") == "hybrid" and len(style_ids) > 1:
        dur = 20.0
        n = len(style_ids)
        seg = dur / n
        hybrid = [{"t0": 0.0, "t1": dur, "style_id": base_id, "source": "base"}]
        for i, sid in enumerate(style_ids):
            hybrid.append({"t0": round(i * seg, 3), "t1": round((i + 1) * seg, 3),
                           "style_id": sid, "source": "user_pin"})
        decisions["hybrid"] = hybrid
        decisions["duration"] = dur
    return ci, decisions


def _asset_out(asset):
    """Shape a recorded asset for the client. The player ALWAYS streams from /asset/{id} (a range
    response over the local MP4) — never the Drive /d/ link, which browsers can't play inline. Drive
    stays the durable copy; /asset falls back to redirecting there only if the local file is gone."""
    if not asset:
        return None
    return {"id": asset["id"], "url": f"/api/edit/asset/{asset['id']}",
            "duration": asset.get("duration"), "aspect": asset.get("aspect")}


@router.get("/jobs/{job_id}")
def job_status(job_id: str):
    with _JOBS_LOCK:
        j = _JOBS.get(job_id)
    if j is None:
        return JSONResponse(status_code=404, content={"error": f"unknown job {job_id}"})
    return {"status": j["status"], "asset": j["asset"], "cached": j["cached"], "error": j["error"],
            "decisions": j.get("decisions")}


@router.get("/asset/{asset_id}")
def asset_file(asset_id: str):
    """Stream the rendered MP4 so the <video> plays inline. FileResponse serves a range (206)
    response from the LOCAL file the build produced; only if that file is gone do we redirect to the
    durable Drive copy. (Drive /d/ links can't be streamed into a <video>, hence we stream here.)"""
    s = open_store()
    try:
        row = s.get("edit_assets", {"id": asset_id})
    finally:
        s.close()
    if not row:
        return JSONResponse(status_code=404, content={"error": f"unknown asset {asset_id}"})
    local = row.get("local_path") or ""
    if local and os.path.isfile(local):
        return FileResponse(local, media_type="video/mp4")      # streamable range response
    ref = row.get("drive_ref") or ""
    if ref.startswith(("http://", "https://")):
        return RedirectResponse(ref)                            # local render gone → durable copy
    if os.path.isfile(ref):                                     # legacy rows: drive_ref was a path
        return FileResponse(ref, media_type="video/mp4")
    return JSONResponse(status_code=404, content={"error": "asset file not found locally"})


# --------------------------------------------------------------------------- creations (the library)
def _creation_out(job: dict, asset: dict | None) -> dict:
    """Shape one Build for the Creations list: date + style label + a one-line summary make the row,
    the full script + the finished video fill the dropdown."""
    prompt = job.get("prompt") or ""
    styles = [_slug((x or "").split("@", 1)[0]).replace("_", " ").replace("-", " ").title()
              for x in json.loads(job.get("style_ids") or "[]")]
    first = next((ln.strip() for ln in prompt.splitlines() if ln.strip()), "")
    return {
        "id": job["id"],
        "created_at": job.get("created_at"),
        "content_type": job.get("content_type"),
        "status": job.get("status"),
        "styles": styles,
        "style_label": ", ".join(styles) or "—",
        "summary": first[:120],
        "script": prompt,
        "asset": _asset_out(asset),
    }


@router.get("/creations")
def creations():
    """Every Build this account has made, newest first — the durable library behind the live poll."""
    s = open_store()
    try:
        jobs = s.query("SELECT * FROM edit_jobs WHERE job_kind = 'build' "
                       "ORDER BY created_at DESC LIMIT 200")
        out = []
        for j in jobs:
            a = (s.query("SELECT * FROM edit_assets WHERE job_id = ? AND kind = 'video' "
                         "ORDER BY created_at DESC LIMIT 1", (j["id"],))
                 or s.query("SELECT * FROM edit_assets WHERE job_id = ? "
                            "ORDER BY created_at DESC LIMIT 1", (j["id"],)))
            out.append(_creation_out(j, a[0] if a else None))
    finally:
        s.close()
    return out


@router.delete("/creations/{job_id}")
def delete_creation(job_id: str):
    """Delete one creation and everything tied to it — the job row, its video asset(s) incl. the
    rendered MP4 on disk, and any feedback."""
    s = open_store()
    try:
        if not s.get("edit_jobs", {"id": job_id}):
            return JSONResponse(status_code=404, content={"error": f"unknown creation {job_id}"})
        files_removed = 0
        for a in s.query("SELECT * FROM edit_assets WHERE job_id = ?", (job_id,)):
            lp = a.get("local_path") or ""
            if lp and os.path.isfile(lp):
                try:
                    os.remove(lp)
                    files_removed += 1
                except OSError:
                    pass
            s.exec("DELETE FROM edit_feedback WHERE asset_id = ?", (a["id"],))
        s.exec("DELETE FROM edit_assets WHERE job_id = ?", (job_id,))
        s.exec("DELETE FROM edit_jobs WHERE id = ?", (job_id,))
    finally:
        s.close()
    return {"ok": True, "deleted": job_id, "files_removed": files_removed}


# --------------------------------------------------------------------------- uploads (brief bundle)
if _HAVE_MULTIPART:
    @router.post("/upload")
    def upload(file: UploadFile = File(...)):
        """Store one uploaded brief asset (footage video / image) in the active account's store and
        return a PORTABLE ref — never a laptop path. The build takes refs + links + text only."""
        account = _active_account()
        try:
            rec = uploads_mod.save(account, file.filename or "upload", file.file)
        except ValueError as e:
            return JSONResponse(status_code=400, content={"error": str(e)})
        finally:
            file.file.close()
        return rec
else:
    @router.post("/upload")
    def upload():
        return JSONResponse(status_code=501,
                            content={"error": "upload needs python-multipart (pip install python-multipart)"})


@router.get("/upload/{ref}")
def upload_get(ref: str):
    """Serve an uploaded asset back (preview). Account-scoped + traversal-proof via path_for."""
    try:
        path = uploads_mod.path_for(_active_account(), ref)
    except FileNotFoundError:
        return JSONResponse(status_code=404, content={"error": f"unknown upload {ref}"})
    return FileResponse(path)


def _active_account():
    import config
    try:
        return config.active_account_key()
    except Exception:  # noqa: BLE001 — None = the default account
        return None


# --------------------------------------------------------------------------- feedback
@router.post("/feedback")
def feedback(body: dict = Body(default={})):
    body = body or {}
    asset_id = body.get("asset_id")
    rating = body.get("rating")
    if not asset_id or rating not in ("up", "down", "report"):
        return JSONResponse(status_code=400,
                            content={"error": "feedback needs asset_id + rating (up|down|report)"})
    s = open_store()
    try:
        fb = repo.add_feedback(s, asset_id, rating=rating, note=body.get("note"))
    finally:
        s.close()
    return {"ok": True, "id": fb["id"]}


# --------------------------------------------------------------------------- self-check (gate)
def _self_check() -> None:
    """Exercise the routes against a temp store with build()'s heavy steps (chromium/Drive) stubbed:
    styles list, recommend, the build job lifecycle (building -> done via a stubbed pipeline), feedback."""
    import tempfile

    from edit_studio.registry import store as store_mod

    global open_store, _spawn
    tmp = tempfile.mkdtemp()

    def _factory():
        return store_mod.open_store(account="acct_edit",
                                    db_path=os.path.join(tmp, "acct_edit", "edit_studio.db"))

    orig_open, orig_spawn, orig_build, orig_dob = open_store, _spawn, build_mod.build, _do_build
    open_store = _factory                         # routes call the module global
    _spawn = lambda target, args: target(*args)   # run the worker synchronously

    mp4 = os.path.join(tmp, "edit.mp4")
    open(mp4, "wb").write(b"\x00\x00MP4")            # a real local file so /asset can stream it

    def _fake_build(store, ci, decisions, *, content_type="reel", regenerate=False):
        # Prove the orchestration without rendering: record a real job + asset, settle done.
        seed = repo.snapshot_seed(ci, decisions)
        job = repo.create_job(store, style_ids=[ci.manifest["id"]], prompt=ci.prompt,
                              content_type=content_type, target_aspect=ci.target_aspect,
                              seed=seed, plan_ref="plan://x")
        asset = repo.record_asset(store, job["id"], kind="video", drive_ref="https://drive/x",
                                  local_path=mp4, duration=20.0, aspect="9:16")
        repo.settle_job(store, job["id"], "done")
        return {"cached": False, "job": job, "asset": asset, "report": {"frames": 10}}

    build_mod.build = _fake_build
    try:
        # 1. styles list: a real synced catalog, cards carry the gallery fields; content_type narrows.
        cards = styles()
        assert cards and all({"id", "name", "shape", "content_types", "thumbnail_url"} <= set(c) for c in cards), cards
        assert all(c["parent_label"] for c in cards), "every card carries a gallery section label"
        reels = styles(content_type="reel")
        assert all("reel" in c["content_types"] for c in reels), "content_type filter must hold"
        assert reels and len(reels) <= len(cards)

        # thumbnail: a real style serves a file; a bogus id 404s (and can't escape the tree).
        real_id = cards[0]["id"]
        assert isinstance(thumbnail(real_id), FileResponse), "a real style has a thumbnail"
        assert getattr(thumbnail("../../etc"), "status_code", None) == 404, "path-escape must 404"

        # 2. recommend: a reel resource scores (not fallback), every candidate carries reasons.
        rec = recommend({"prompt": "explain compound interest", "content_type": "reel"})
        assert not rec["fallback"] and rec["ranking"], rec
        assert all(c["reasons"] for c in rec["ranking"]), "reasons on every candidate"

        # 3a. the render worker (store_factory bypasses the config account binding): a stubbed
        #     pipeline drives the job building -> done with a local-serve asset url.
        jid = uuid.uuid4().hex
        with _JOBS_LOCK:
            _JOBS[jid] = {"status": "building", "asset": None, "cached": False, "error": None}
        _do_build(jid, "acct_edit",
                  {"style_ids": [real_id], "prompt": "why saving loses to investing",
                   "content_type": "reel", "mode": "specific", "captions_enabled": True},
                  store_factory=_factory, build_fn=_fake_build, normalize_fn=lambda *a, **k: None)
        st = job_status(jid)
        assert st["status"] == "done" and st["asset"] and st["asset"]["url"], st
        assert st["asset"]["url"].startswith("/api/edit/asset/"), "player always streams from /asset"

        # 3c. inline playback: /asset streams the LOCAL file (even though drive_ref is an http Drive
        #     link), so the <video> gets a real MP4, not a black Drive /d/ page.
        resp = asset_file(st["asset"]["id"])
        assert isinstance(resp, FileResponse) and resp.path == mp4, ("must stream the local mp4", resp)

        # 3b. the /build handler wires a job_id + 'building' + spawns the worker (stubbed here).
        globals()["_do_build"] = lambda job_id, account, params: _JOBS.__setitem__(
            job_id, {"status": "done", "asset": None, "cached": False, "error": None})
        try:
            out = build({"style_ids": [real_id], "prompt": "p", "content_type": "reel"})
            assert out["status"] == "building" and out["job_id"], out
            assert job_status(out["job_id"])["status"] == "done", "sync spawn ran the worker"
        finally:
            globals()["_do_build"] = orig_dob
        # a build with no styles is a 400, not a crash; an unknown job id is a 404.
        assert getattr(build({"style_ids": []}), "status_code", None) == 400
        assert getattr(job_status("nope"), "status_code", None) == 404

        # 4. feedback round-trips on the built asset; a bad rating is a 400.
        fb = feedback({"asset_id": st["asset"]["id"], "rating": "up", "note": "clean"})
        assert fb["ok"] and fb["id"], fb
        assert getattr(feedback({"asset_id": st["asset"]["id"], "rating": "meh"}), "status_code", None) == 400

        # 5. hybrid: >1 style builds a gap-free candidate timeline the composer can arbitrate.
        if len(cards) > 1:
            ci, dec = _composer_input(_factory(), {"style_ids": [cards[0]["id"], cards[1]["id"]],
                                                   "prompt": "p", "content_type": "reel", "mode": "hybrid"}, None)
            segs = dec["hybrid"]
            assert any(s["source"] == "base" for s in segs) and dec["duration"] == 20.0, dec

        # 5b. D13 tidy fold: tidy-ON vs tidy-OFF compute DIFFERENT build seeds, so a tidy-on build
        #     never cache-hits the tidy-off build (the tidied segments live in the resource, not the
        #     seed — the fold through decisions is what separates them).
        from edit_studio.engine.composer import snapshot_seed
        base_params = {"style_ids": [real_id], "prompt": "same brief", "content_type": "reel", "mode": "specific"}
        ci_off, dec_off = _composer_input(_factory(), base_params, None)
        ci_on, dec_on = _composer_input(_factory(),
            {**base_params, "tidy_enabled": True, "tidy_params": {"floor_db": -30, "gap_s": 0.5}}, None)
        assert "tidy" not in dec_off and dec_on.get("tidy", {}).get("enabled"), (dec_off, dec_on)
        assert snapshot_seed(ci_on, dec_on) != snapshot_seed(ci_off, dec_off), "tidy must change the seed"
        # the floor/gap params are IN the seed too: a different floor ⇒ a different seed.
        _, dec_on2 = _composer_input(_factory(),
            {**base_params, "tidy_enabled": True, "tidy_params": {"floor_db": -40, "gap_s": 0.5}}, None)
        assert snapshot_seed(ci_on, dec_on2) != snapshot_seed(ci_on, dec_on), "param change must change the seed"

        # 5bb. Phase 2 caption-burn fold: captions_mode=from_timing adds decisions['captions'] and
        #      keys a DIFFERENT seed than authored_in; the selection runs ONLY word_timing when tidy
        #      is off (we want the timings, not the trims), and includes it alongside tidy when both on.
        ci_cap, dec_cap = _composer_input(_factory(),
            {**base_params, "captions_mode": "from_timing", "caption_params": {"position": "center"}}, None)
        assert dec_cap["captions"] == {"mode": "from_timing", "position": "center", "font_scale": 1.0}, dec_cap
        assert snapshot_seed(ci_cap, dec_cap) != snapshot_seed(ci_off, dec_off), "from_timing must change the seed"
        assert _tidy_selection({"captions_mode": "from_timing"})["tools"] == ["edit.word_timing"], "burn-only = word_timing only"
        sel_both = _tidy_selection({"tidy_enabled": True, "tidy_tools": ["edit.silence_cut"], "captions_mode": "from_timing"})
        assert "edit.word_timing" in sel_both["tools"] and "edit.silence_cut" in sel_both["tools"], sel_both
        assert _tidy_selection({})["enabled"] is False, "neither tidy nor burn → nothing runs"

        # 5bc. Phase 3 audio fold: audio_enabled adds decisions['audio'] + flips the plan's engine.audio
        #      to "mux"; a DIFFERENT seed than audio-off, and normalized-on vs off differ too. The
        #      selection runs edit.audio_normalize (audio-only → just that tool).
        ci_aud, dec_aud = _composer_input(_factory(),
            {**base_params, "audio_enabled": True, "audio_params": {"normalize": True}}, None)
        assert dec_aud["audio"] == {"enabled": True, "normalize": True}, dec_aud
        assert snapshot_seed(ci_aud, dec_aud) != snapshot_seed(ci_off, dec_off), "audio-on must change the seed"
        _, dec_raw = _composer_input(_factory(),
            {**base_params, "audio_enabled": True, "audio_params": {"normalize": False}}, None)
        assert snapshot_seed(ci_aud, dec_raw) != snapshot_seed(ci_aud, dec_aud), "normalize on/off differ"
        assert _tidy_selection({"audio_enabled": True})["tools"] == ["edit.audio_normalize"], "audio-only = audio tool"
        sel_ta = _tidy_selection({"tidy_enabled": True, "tidy_tools": ["edit.silence_cut"], "audio_enabled": True})
        assert "edit.audio_normalize" in sel_ta["tools"] and "edit.silence_cut" in sel_ta["tools"], sel_ta
        # the audio tool is in the footage tools list with availability (ffmpeg-backed → available here).
        assert "edit.audio_normalize" in {t["id"] for t in tools("footage")}, "audio tool listed"

        # 5c. /tools: footage tools list with per-tool availability (silence/scene run on ffmpeg here).
        tl = tools("footage")
        ids = {t["id"] for t in tl}
        assert {"edit.silence_cut", "edit.scene_detect", "edit.word_timing"} <= ids, tl
        sc = next(t for t in tl if t["id"] == "edit.silence_cut")
        assert "available" in sc and "params_schema" in sc and "floor_db" in sc["params_schema"], sc
        assert getattr(tidy_preview({}), "status_code", None) == 400, "preview needs an asset_ref"

        # 6. the portable brief bundle: script + a link + an uploaded footage ref + a carousel slide
        #    with an image, each normalized into ONE normalized_resource. Uploads resolve by REF
        #    (never a client path), proving the portability contract end to end.
        from edit_studio.registry import store as _store_mod
        orig_dbp = _store_mod.default_db_path
        _store_mod.default_db_path = lambda account=None: os.path.join(tmp, account or "d", "edit_studio.db")
        try:
            vref = uploads_mod.save("acct_edit", "me.mp4", b"vid")["ref"]
            iref = uploads_mod.save("acct_edit", "slide.png", b"img")["ref"]
            echo = lambda res, account=None: {"kind": res["kind"], **res}   # stand-in normalizer
            brief = _normalize_brief(
                {"script": "Hook.\n\nPoint one.", "links": ["https://e.com"], "asset_refs": [vref],
                 "comments": "keep it punchy",
                 "carousel": {"slide_count": 2, "slides": [{"text": "s1", "asset_ref": iref}, {"text": "s2"}]}},
                "acct_edit", echo)
            assert brief["kind"] == "brief" and brief["script"]["kind"] == "script", brief
            kinds = [p["kind"] for p in brief["parts"]]
            assert kinds == ["link", "video"], ("link scraped, upload transcribed", kinds)
            assert brief["comments"] == "keep it punchy"
            assert brief["carousel"]["slide_count"] == 2
            assert brief["carousel"]["slides"][0]["part"]["kind"] == "screenshots", "slide image OCR'd"
            assert brief["carousel"]["slides"][1]["part"] is None, "text-only slide carries no part"
            # a crafted/foreign upload ref fails the assembly (would settle the job failed), not escape.
            try:
                _normalize_brief({"asset_refs": ["../etc.mp4"]}, "acct_edit", echo)
                assert False, "bad ref must raise"
            except FileNotFoundError:
                pass
            # a text-only prompt (no brief fields) normalizes to None — nothing to feed the composer.
            assert _normalize_brief({"prompt": "just a prompt"}, "acct_edit", echo) is None
        finally:
            _store_mod.default_db_path = orig_dbp
    finally:
        open_store, _spawn, build_mod.build = orig_open, orig_spawn, orig_build

    print("edit_studio.web.routes self-check: OK (styles, recommend, build lifecycle, "
          "brief bundle, inline stream, feedback)")


if __name__ == "__main__":
    _self_check()
