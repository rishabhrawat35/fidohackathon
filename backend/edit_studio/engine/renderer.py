"""Renderer — W5. Drives the shared page/runtime contract headless and replays an Edit Plan.

The renderer is written ONCE and drives every shape, because the page contract is byte-identical
across all four (STYLE_ENGINE_CONTRACT.md §1). The driver does not know or care whether the page is
WebGL or canvas2d, one file or a module folder, synthetic or footage — it only touches the globals:

    load render/index.html in chromium-headless-shell
    poll until window.READY === true
    dur = window.DUR ?? plan.duration          # inline-single omits DUR → fall back to the plan
    for t in 0, 1/fps, 2/fps, ... < dur:
        await window.render(t)                 # await: footage render(t) is async
        capture the canvas
    pipe frames → ffmpeg → MP4

The browser is behind the `Page` protocol so the WHOLE driver is unit-testable against the contract
with a FakePage — no chromium, no GPU, no ffmpeg needed to prove the loop is correct (that is what
the default self-check does). The real seams are WIRED (engine/render_live.py): `_default_page_factory`
→ ChromiumPage (headless Chrome via engine/_bridge.mjs), `_ffmpeg_encode` → libx264 MP4. A live
end-to-end render + determinism proof runs under EDIT_STUDIO_REAL_RENDER=1 (see `_real_render_check`).

Three per-plan decisions the driver makes (each pure + tested):
  - gpu_mode(plan)      — webgl2 ∈ stack ⇒ needs ANGLE (Metal preferred, swiftshader CPU fallback
                          acceptable for batch, decision 3); pure canvas2d ⇒ no GPU.
  - load_url(plan)      — appends the captions toggle when captions are disabled (decision 1); v1
                          never burns window.SUBS (authored-in only, decision 2).
  - frame_times(dur,fps)— the deterministic frame grid.

    python -m edit_studio.engine.renderer                    # FakePage self-check (no chromium)
    EDIT_STUDIO_REAL_RENDER=1 python -m edit_studio.engine.renderer   # + live render + determinism proof
"""
from __future__ import annotations

from typing import Protocol

from edit_studio.engine.edit_plan import EditPlan


class Page(Protocol):
    """The headless page the renderer drives — the ONLY surface it touches. ChromiumPage implements
    this against chromium-headless-shell; FakePage implements it in-memory for the self-check."""
    def load(self, url: str, *, gpu: str, size: tuple[int, int] | None = None) -> None: ...
    def ready(self) -> bool: ...
    def dur(self) -> float | None: ...        # window.DUR, or None when the style omits it
    def render(self, t: float) -> None: ...   # await window.render(t)
    def capture(self): ...                    # grab the rendered surface → a frame handle


# IG-standard capture px per aspect. The capture viewport IS the output size (the screenshot is not
# resampled), so this is the final PNG/MP4 dimension too. 16:9 is the native default.
ASPECT_PX = {"16:9": (1920, 1080), "9:16": (1080, 1920), "4:5": (1080, 1350)}


# --------------------------------------------------------------------------- pure per-plan decisions
def capture_size(plan: EditPlan) -> tuple[int, int]:
    """Viewport (= output) px for the plan's EFFECTIVE aspect: the target_aspect re-author if set
    (carousel 4:5 → 1080x1350, story 9:16 → 1080x1920), else the native aspect. An unknown aspect
    falls back to 16:9 1920x1080 so nothing regresses when target_aspect is absent."""
    return ASPECT_PX.get(plan.target_aspect or plan.aspect, (1920, 1080))
def gpu_mode(plan: EditPlan, *, prefer_metal: bool = True, host_has_gpu: bool = True) -> str:
    """'metal' | 'swiftshader' | 'none'. webgl2 needs an ANGLE backend; a host without a real GPU
    (CI/virtualised) falls back to swiftshader (~6× slower but acceptable for batch, decision 3).
    Pure canvas2d/svg styles need no GPU."""
    if "webgl2" not in (plan.engine.stack or []):
        return "none"
    if prefer_metal and host_has_gpu:
        return "metal"
    return "swiftshader"


def load_url(plan: EditPlan, base_url: str) -> str:
    """The URL to load. authored_in captions are drawn INSIDE the render; when the user turned them
    off we append the style's query toggle so the page draws itself captions-off. For from_timing
    (Phase 2) the base render is ALSO forced captions-off (the toggle) because captions are burned
    externally in a post-pass — this guarantees a single caption source (no double-burn)."""
    base_draws_captions = plan.captions.enabled and plan.captions.mode != "from_timing"
    if base_draws_captions:
        return base_url
    toggle = plan.captions.toggle or "?nosub"
    sep = "&" if "?" in base_url else ("" if toggle.startswith("?") else "?")
    return base_url + (toggle if sep == "" else sep + toggle.lstrip("?&"))


def frame_times(dur: float, fps: int) -> list[float]:
    """The deterministic frame grid: 0, 1/fps, 2/fps, … strictly < dur. Integer stepping (i/fps)
    avoids float drift accumulating over a long film."""
    if dur <= 0 or fps <= 0:
        return []
    n = int(dur * fps - 1e-9)  # frames strictly before dur; epsilon guards an exact multiple
    return [i / fps for i in range(n + 1)]


def still_times(n: int, dur: float) -> list[float]:
    """Capture time for each of `n` settled slide-holds over a `dur`-second plan: slide i owns the
    window [i/n, (i+1)/n) of the timeline and is frozen 80% into its window (by then the style's
    reveal has settled and the slide is held). A pure function of (n, dur), like frame_times.

    ponytail: even-grid hold assumption — a still content_type authors each slide to occupy its 1/n
    window and settle inside it (AUTHORING_PROMPT.md "STILLS" note), so the renderer never needs to
    ask the page where a slide settles. Upgrade path: read a `window.slideTime(i)` off the page for
    non-even timings if a style ever needs it."""
    if n <= 0 or dur <= 0:
        return []
    return [round((i + 0.8) / n * dur, 4) for i in range(n)]


# --------------------------------------------------------------------------- the driver
def drive(page: Page, plan: EditPlan, base_url: str, sink, *,
          ready_timeout_polls: int = 600, host_has_gpu: bool = True) -> dict:
    """Run the render loop for one plan against `page`, pushing each captured frame to `sink(frame)`.

    Returns a render report {frames, dur, dur_source, gpu, url, captions}. Raises TimeoutError if the
    page never reports READY. This is the shape-agnostic core — the SAME code for all four shapes."""
    gpu = gpu_mode(plan, host_has_gpu=host_has_gpu)
    url = load_url(plan, base_url)
    page.load(url, gpu=gpu, size=capture_size(plan))

    polls = 0
    while not page.ready():
        polls += 1
        if polls > ready_timeout_polls:
            raise TimeoutError(f"page never reported READY for {plan.style_id} (url={url})")

    # window.DUR is an optional override of the plan's duration (contract §1). inline-single omits
    # DUR → we fall back to plan.duration, which is authoritative there (contract §2/§4).
    page_dur = page.dur()
    dur = page_dur if page_dur is not None else plan.duration
    dur_source = "window.DUR" if page_dur is not None else "plan.duration"

    frames = 0
    for t in frame_times(dur, plan.fps):
        page.render(t)              # ChromiumPage awaits the (maybe-async) window.render(t)
        sink(page.capture())
        frames += 1

    return {"frames": frames, "dur": dur, "dur_source": dur_source,
            "gpu": gpu, "url": url, "captions": plan.captions.enabled}


def render_plan(plan: EditPlan, catalog_dir, out_path, *, page_factory=None, encode=None,
                mux=None, host_has_gpu: bool = True) -> dict:
    """Render a plan end-to-end: drive the page → collect frames → ffmpeg → MP4 at out_path.

    `page_factory() -> Page`, `encode(frames, fps, out, aspect)` and `mux(plan, out, account=)` are
    seams. Defaults wire the real ChromiumPage + ffmpeg + audio-mux; the self-check injects fakes.
    Failures route to the Error Log (never swallowed silently) via common.obs, matching the rest of
    the system."""
    from edit_studio.engine.edit_plan import validate_plan
    errs = validate_plan(plan.to_dict())
    if errs:
        raise ValueError(f"cannot render an invalid plan: {errs}")

    base_url = _render_index_url(plan, catalog_dir)
    page = (page_factory or _default_page_factory)()
    frames: list = []
    try:
        report = drive(page, plan, base_url, frames.append, host_has_gpu=host_has_gpu)
        # Phase 2 (Developer ask 14): burn word-synced captions from the word-timings artifact onto the
        # captured frames BEFORE encode. A pure function of (timings + params + frame grid) → the render
        # stays deterministic. Absent/empty timings degrade to runtime_blocked (never crash, never a
        # silent empty burn). Only runs for from_timing; authored_in is unchanged.
        report["caption_burn"] = _burn_captions(plan, frames, account=plan.account)
        (encode or _ffmpeg_encode)(frames, plan.fps, out_path, plan.aspect)
        # Phase 3 (Developer ask 15): mux the footage's audio (normalized-audio artifact, cut to the
        # kept segments) INTO the just-encoded silent MP4. Video is copied byte-for-byte, so this never
        # disturbs the determinism anchor. Only runs when engine.audio=="mux"; absent/zero-length audio
        # degrades to silent (runtime_blocked, no crash); a real mux ffmpeg failure re-raises (job fails).
        report["audio_mux"] = (mux or _mux_audio)(plan, out_path, account=plan.account)
        # Objective post-render gate (common.verify_media): the render must be COMPLETE + CFR — never
        # ship a truncated or variable-rate render. Hard-refuse: verify_output raises OutputRejected
        # (per config common.verify.enforce) and the except below logs it + re-raises. Guarded on a real
        # output file so the hermetic self-check (fake encode, no file) is untouched. Video is silent.
        import os as _os
        if _os.path.isfile(out_path):
            try:
                import verify_media as _vm  # product/src/common on sys.path at runtime (cf. obs below)
            except Exception:
                _vm = None
            if _vm is not None:
                report["verify"] = _vm.verify_output(
                    str(out_path), expect_frames=len(frames), fps=int(plan.fps),
                    require_no_clip=False, require_no_gaps=False)
    except Exception as e:  # noqa: BLE001 — render runs off the request path; record then re-raise
        import obs  # product/src/common/obs.py directly — avoid the `common` namespace shadow
        obs.capture("edit_studio", f"render failed for {plan.style_id}: {type(e).__name__}: {e}",
                    location="edit_studio.engine.renderer.render_plan", account=plan.account)
        raise
    finally:
        # ALWAYS close the page — a ChromiumPage holds a node bridge + headless Chrome + a static
        # server; leaking it (on success OR error) blocks the next render's port/resources → READY
        # timeout. FakePage has no close(), so guard it.
        try:
            _close = getattr(page, "close", None)
            if _close:
                _close()
        except Exception:
            pass
    report["out"] = str(out_path)
    return report


def render_stills(plan: EditPlan, catalog_dir, out_dir, slide_times, *, page_factory=None,
                  host_has_gpu: bool = True) -> dict:
    """Render a plan to STILL PNGs — the image path the video `render_plan` never had.

    Loads the style's render page ONCE, then for each t in `slide_times` calls window.render(t) and
    captures the surface, writing slide-01.png, slide-02.png, ... into `out_dir`. No ffmpeg, no encode.
    `slide_times` is `still_times(n, dur)` for a carousel of n slides (one time for a single story).

    Same `page_factory` seam as render_plan, so the FakePage self-check proves the capture loop with no
    chromium. Failures route to the Error Log then re-raise, matching render_plan. The page's capture
    returns a PNG path, which we copy out BEFORE close() (ChromiumPage deletes its own frames dir)."""
    import pathlib
    import shutil
    from edit_studio.engine.edit_plan import validate_plan
    errs = validate_plan(plan.to_dict())
    if errs:
        raise ValueError(f"cannot render an invalid plan: {errs}")
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    base_url = _render_index_url(plan, catalog_dir)
    page = (page_factory or _default_page_factory)()
    gpu = gpu_mode(plan, host_has_gpu=host_has_gpu)
    url = load_url(plan, base_url)
    paths: list[str] = []
    try:
        page.load(url, gpu=gpu, size=capture_size(plan))
        polls = 0
        while not page.ready():
            polls += 1
            if polls > 600:
                raise TimeoutError(f"page never reported READY for {plan.style_id} (url={url})")
        for i, t in enumerate(slide_times, 1):
            page.render(t)
            frame = page.capture()
            dst = out / f"slide-{i:02d}.png"
            shutil.copyfile(str(frame), str(dst))
            paths.append(str(dst))
    except Exception as e:  # noqa: BLE001 — off the request path; record then re-raise
        import obs
        obs.capture("edit_studio", f"still render failed for {plan.style_id}: {type(e).__name__}: {e}",
                    location="edit_studio.engine.renderer.render_stills", account=plan.account)
        raise
    finally:
        try:
            _close = getattr(page, "close", None)
            if _close:
                _close()
        except Exception:
            pass
    return {"paths": paths, "frames": len(paths), "gpu": gpu, "url": url}


def _burn_captions(plan: EditPlan, frames: list, *, account=None) -> dict | None:
    """Run the caption-burn consumer when the plan asks for from_timing captions. Reads the
    word-timings artifact BY TYPE off the plan (Phase-1 artifacts[] seam), overlays speech-synced
    captions onto the captured frames. Returns a status dict for the render report, or None for the
    authored_in path (no burn). Degrades to runtime_blocked on absent timings or any burn error —
    the render still ships (captions-off), matching the per-tool degrade contract."""
    if plan.captions.mode != "from_timing":
        return None
    from edit_studio.engine.edit_plan import artifacts_by_type
    words = (artifacts_by_type(plan.to_dict()).get("word-timings") or {}).get("words") or []
    if not words:
        return {"status": "runtime_blocked", "reason": "no word-timings artifact (timing engine unavailable)"}
    try:
        from edit_studio.engine import caption_burn
        res = caption_burn.overlay_captions(
            frames, plan.fps, words,
            position=plan.captions.position, font_scale=plan.captions.font_scale)
        return {"status": "ok", **res}
    except Exception as e:  # noqa: BLE001 — a burn failure degrades the captions, never the whole render
        try:
            import obs
            obs.capture("edit_studio", f"caption burn failed for {plan.style_id}: {type(e).__name__}: {e}",
                        location="edit_studio.engine.renderer._burn_captions", account=account)
        except Exception:
            pass
        return {"status": "runtime_blocked", "reason": f"burn failed: {type(e).__name__}: {e}"}


def _mux_audio(plan: EditPlan, out_path, *, account=None) -> dict | None:
    """Mux the footage's audio into the just-encoded silent MP4 (Phase 3). Reads the normalized-audio
    artifact BY TYPE off the plan (its WAV sidecar path rides the artifact dict), cuts it to the kept
    segments (audio_mux.plan_audio_spans → in sync with the trimmed video) and muxes it in with the
    video copied byte-for-byte. Returns a status dict for the render report, or None when audio muxing
    is off.

    Degrade contract (spec): audio-on with no artifact / unresolvable ref / zero-length audio →
    runtime_blocked, output stays the silent MP4 (never fails the job). A real mux failure (ffmpeg)
    re-raises so the worker settles the job failed."""
    if getattr(plan.engine, "audio", "none") != "mux":
        return None
    from edit_studio.engine import audio_mux
    spans = audio_mux.plan_audio_spans(plan)
    if not spans:
        # Non-footage / generated piece (no source audio) — audio tier is a no-op, not a crash.
        return {"status": "skipped", "reason": "no footage segments (audio is a no-op for this piece)"}
    art = next((a for a in (plan.artifacts or []) if isinstance(a, dict)
                and a.get("type") == "normalized-audio"), None)
    audio_path = (art or {}).get("blob_path")
    import os as _os
    if not (audio_path and _os.path.isfile(audio_path) and _os.path.getsize(audio_path) > 0):
        return {"status": "runtime_blocked",
                "reason": "no usable normalized-audio artifact (normalize tool unavailable or zero-length)"}
    import pathlib
    sr = int((art.get("data") or {}).get("sample_rate") or 48000)
    ch = int((art.get("data") or {}).get("channels") or 2)
    tmp_out = str(pathlib.Path(out_path).with_suffix(".muxed.mp4"))
    try:
        res = audio_mux.mux(str(out_path), audio_path, spans, tmp_out, sample_rate=sr, channels=ch)
    except Exception as e:  # noqa: BLE001 — a real mux failure fails the job (spec: mux-step-fails)
        try:
            import obs
            obs.capture("edit_studio", f"audio mux failed for {plan.style_id}: {type(e).__name__}: {e}",
                        location="edit_studio.engine.renderer._mux_audio", account=account)
        except Exception:
            pass
        raise
    _os.replace(tmp_out, out_path)       # swap the audible MP4 in for the silent one
    return {"status": "ok", **res}


def _render_index_url(plan: EditPlan, catalog_dir) -> str:
    """file:// URL of the style's vendored render/index.html inside the catalog tree.

    The folder is usually id.replace('.', '__'), but a style id can drop a hyphen the folder
    keeps (e.g. id 'lemo.swissmotion' vs folder 'lemo__swiss-motion'), so fall back to resolving
    the folder by its manifest id."""
    from pathlib import Path
    import json
    cat = Path(catalog_dir)
    guess = cat / plan.style_id.replace(".", "__") / "render" / "index.html"
    if guess.exists():
        return guess.as_uri()
    for mf in cat.glob("*/manifest.json"):
        try:
            if json.loads(mf.read_text()).get("id") == plan.style_id:
                return (mf.parent / "render" / "index.html").as_uri()
        except Exception:
            continue
    return guess.as_uri()  # not found — let the loader surface a clear 404


# --------------------------------------------------------------------------- real seams (live)
def _default_page_factory() -> Page:  # pragma: no cover - needs chromium (exercised by the REAL path)
    """A real headless-Chrome page driving the style's render/index.html (render_live.ChromiumPage).
    Needs node + playwright-core + system Chrome; the FakePage self-check never reaches here."""
    from edit_studio.engine.render_live import ChromiumPage
    return ChromiumPage()


def _ffmpeg_encode(frames, fps, out, aspect):  # pragma: no cover - needs ffmpeg + real frames
    from edit_studio.engine.render_live import ffmpeg_encode
    ffmpeg_encode(frames, fps, out, aspect)


# --------------------------------------------------------------------------- proof plans (in-scope)
def _catalog_dir():
    from pathlib import Path
    import os
    return Path(os.environ.get("EDIT_STUDIO_CATALOG") or (Path(__file__).resolve().parent.parent / "styles"))


def _blueprint_plan(fps: int = 8) -> EditPlan:
    """A real modular-webgl plan against the vendored lemo__blueprint render page (webgl2 → Metal).
    window.DUR (~46.7s) overrides plan.duration; fps is kept low so the proof render is quick."""
    from edit_studio.engine.edit_plan import Captions, Engine
    return EditPlan(
        style_id="lemo.blueprint", source_ref="9eb7739:styles/blueprint/demo", shape="modular-webgl",
        engine=Engine(stack=["canvas2d", "webgl2", "ffmpeg"], audio="none",
                      runtime=["node>=20", "ffmpeg>=7", "chromium-headless-shell"]),
        duration=46.7, fps=fps, aspect="16:9", seed="blueprint:3",
        captions=Captions(enabled=True),
        authored_code=[{"path": "render/main.js", "sha": "vendored"}],
        prompt="(proof) render the vendored blueprint reference film", account="shetalkswork")


def _swiss_plan(fps: int = 8) -> EditPlan:
    """A real modular-canvas2d plan against vendored lemo__swiss-motion (no GPU → fully deterministic;
    used for the determinism double-render)."""
    from edit_studio.engine.edit_plan import Captions, Engine, Timing
    return EditPlan(
        style_id="lemo.swiss-motion", source_ref="9eb7739:styles/swiss-motion/demo",
        shape="modular-canvas2d",
        engine=Engine(stack=["canvas2d", "ffmpeg"], audio="none",
                      runtime=["node>=20", "ffmpeg>=7", "chromium-headless-shell"]),
        duration=28.0, fps=fps, aspect="16:9", seed="swiss:fixed-timeline",
        captions=Captions(enabled=True),
        authored_code=[{"path": "render/main.js", "sha": "vendored"}],
        timing=Timing(score="render/score.json", score_bpm=120.0, dur="render/voices/dur.json",
                      words_rel="render/voices/words_rel.json"),
        prompt="(proof) render the vendored swiss-motion reference film", account="shetalkswork")


def _real_render_check() -> None:
    """Env-gated live end-to-end proof (EDIT_STUDIO_REAL_RENDER=1): render an in-scope plan to a real
    MP4, ffprobe it, re-render and assert the DECODED-FRAME hash is identical. Needs chromium+ffmpeg;
    kept out of the default self-check so `python -m edit_studio.engine.renderer` stays offline."""
    import os
    import tempfile
    import time
    from pathlib import Path
    from edit_studio.engine.render_live import decoded_hash, ffprobe

    catalog = _catalog_dir()
    fps = int(os.environ.get("EDIT_STUDIO_FPS", "8"))
    which = os.environ.get("EDIT_STUDIO_REAL_STYLE", "blueprint")
    plan = _blueprint_plan(fps) if which == "blueprint" else _swiss_plan(fps)
    out_dir = Path(os.environ.get("EDIT_STUDIO_OUT") or tempfile.mkdtemp(prefix="edit_studio_out_"))
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"REAL render: style={plan.style_id} shape={plan.shape} fps={fps} catalog={catalog}")
    t0 = time.time()
    out1 = out_dir / f"{which}_a.mp4"
    rep = render_plan(plan, catalog, out1)
    dt1 = time.time() - t0
    print(f"  render #1: {rep['frames']} frames, dur={rep['dur']}s ({rep['dur_source']}), "
          f"gpu={rep['gpu']}, {dt1:.1f}s wall → {out1}")
    probe = ffprobe(out1)
    print(f"  ffprobe: codec={probe['codec_name']} {probe['width']}x{probe['height']} "
          f"pix_fmt={probe['pix_fmt']} frames={probe.get('nb_read_frames')} dur={probe.get('duration')}s")
    assert probe["codec_name"] == "h264" and probe["width"] == 1920 and probe["height"] == 1080

    h1 = decoded_hash(out1)
    t1 = time.time()
    out2 = out_dir / f"{which}_b.mp4"
    render_plan(plan, catalog, out2)
    dt2 = time.time() - t1
    h2 = decoded_hash(out2)
    print(f"  render #2: {dt2:.1f}s wall → {out2}")
    print(f"  decoded-frame sha256 #1: {h1}")
    print(f"  decoded-frame sha256 #2: {h2}")
    assert h1 == h2, "re-render must be bit-stable on the decoded-frame hash"
    print("  determinism: IDENTICAL ✓")

    if os.environ.get("EDIT_STUDIO_HOST") == "1":
        from edit_studio.engine.render_live import host_mp4
        res = host_mp4(str(out1), account=plan.account, slug=which)
        print(f"  hosted: {res['public_url']}  ({res['folder_path']})")
    print("edit_studio.engine.renderer REAL-render check: OK")


def _self_check() -> None:
    from edit_studio.engine.edit_plan import example_modular_plan, stub_footage_plan

    # frame_times: deterministic grid, strictly < dur, no float drift at an exact multiple.
    assert frame_times(1.0, 4) == [0.0, 0.25, 0.5, 0.75], frame_times(1.0, 4)
    assert len(frame_times(10.0, 24)) == 240, "exact multiple → dur*fps frames, none past dur"
    assert frame_times(0, 24) == [] and frame_times(5, 0) == []

    # gpu_mode: webgl2 ⇒ metal (gpu host) / swiftshader (no gpu); canvas2d ⇒ none.
    webgl = example_modular_plan(); webgl.engine.stack = ["canvas2d", "webgl2", "ffmpeg"]
    assert gpu_mode(webgl, host_has_gpu=True) == "metal"
    assert gpu_mode(webgl, host_has_gpu=False) == "swiftshader"
    assert gpu_mode(example_modular_plan()) == "none", "pure canvas2d needs no GPU"

    # capture_size: target_aspect re-author drives IG-portrait px; no target ⇒ native aspect px.
    base = example_modular_plan(); base.target_aspect = None  # native 16:9, no re-author
    assert capture_size(base) == (1920, 1080), "no target_aspect ⇒ native 16:9 default"
    car = example_modular_plan(); car.target_aspect = "4:5"
    assert capture_size(car) == (1080, 1350), "carousel 4:5 ⇒ 1080x1350"
    sto = example_modular_plan(); sto.target_aspect = "9:16"
    assert capture_size(sto) == (1080, 1920), "story 9:16 ⇒ 1080x1920"
    nat = example_modular_plan(); nat.aspect = "9:16"; nat.target_aspect = None
    assert capture_size(nat) == (1080, 1920), "native 9:16 (no target) still sizes the viewport"

    # load_url: captions-on = clean; captions-off appends the toggle correctly on both URL shapes.
    on = example_modular_plan()
    assert load_url(on, "file:///x/index.html") == "file:///x/index.html"
    off = example_modular_plan(); off.captions.enabled = False  # toggle defaults to "?nosub"
    assert load_url(off, "file:///x/index.html") == "file:///x/index.html?nosub"
    assert load_url(off, "file:///x/index.html?poster=1") == "file:///x/index.html?poster=1&nosub"
    # from_timing: the base render is forced captions-off (burned externally → single caption source),
    # even with captions.enabled True — so the authored-in captions never ALSO draw (no double-burn).
    ft = example_modular_plan(); ft.captions.mode = "from_timing"; ft.captions.enabled = True
    assert load_url(ft, "file:///x/index.html") == "file:///x/index.html?nosub", "from_timing base = captions-off"

    # _burn_captions: authored_in = no burn; from_timing w/o a word-timings artifact degrades (no crash).
    assert _burn_captions(example_modular_plan(), []) is None, "authored_in never burns"
    deg = _burn_captions(ft, [])
    assert deg["status"] == "runtime_blocked", ("absent timings degrade, not crash", deg)

    # the driver, end to end, against a FakePage — no chromium. Proves the loop for a modular plan.
    class FakePage:
        def __init__(self, dur, ready_after=3):
            self._dur, self._ready_after, self._polls = dur, ready_after, 0
            self.loaded = None; self.rendered = []
        def load(self, url, *, gpu, size=None): self.loaded = (url, gpu, size)
        def ready(self):
            self._polls += 1
            return self._polls >= self._ready_after
        def dur(self): return self._dur
        def render(self, t): self.rendered.append(t)
        def capture(self): return ("frame", self.rendered[-1])

    # modular: window.DUR present → used; frame count = dur*fps; gpu forwarded to load().
    p = example_modular_plan(); p.duration = 2.0; p.fps = 10
    fake = FakePage(dur=2.0)
    sink = []
    rep = drive(fake, p, "file:///swiss/index.html", sink.append)
    assert rep["frames"] == 20 and len(sink) == 20, rep
    assert rep["dur_source"] == "window.DUR" and fake.loaded[1] == "none", rep
    assert fake.loaded[2] == capture_size(p), ("drive forwards the effective-aspect viewport", fake.loaded)
    assert fake.rendered == frame_times(2.0, 10), "driver must render exactly the frame grid"

    # inline-single: window.DUR ABSENT → fall back to plan.duration (contract §2).
    inline = example_modular_plan(); inline.shape = "inline-single-file"; inline.duration = 1.0; inline.fps = 24
    fake2 = FakePage(dur=None)
    rep2 = drive(fake2, inline, "file:///halftone/index.html", (lambda f: None))
    assert rep2["dur_source"] == "plan.duration" and rep2["frames"] == 24, rep2

    # captions-off is honoured through the driver: the toggled URL is what gets loaded.
    capoff = example_modular_plan(); capoff.captions.enabled = False; capoff.duration = 0.5; capoff.fps = 2
    fake3 = FakePage(dur=0.5)
    rep3 = drive(fake3, capoff, "file:///swiss/index.html", (lambda f: None))
    assert rep3["url"].endswith("?nosub") and rep3["captions"] is False, rep3

    # footage plan drives identically (same contract) — webgl? no, telestrator is canvas2d → none.
    foot = stub_footage_plan(); foot.duration = 1.0; foot.fps = 12
    fake4 = FakePage(dur=1.0)
    rep4 = drive(fake4, foot, "file:///tele/index.html", (lambda f: None))
    assert rep4["frames"] == 12 and rep4["gpu"] == "none", rep4

    # READY timeout raises rather than hanging.
    never = FakePage(dur=1.0, ready_after=10**9)
    try:
        drive(never, p, "file:///x/index.html", (lambda f: None), ready_timeout_polls=5)
        assert False, "should have timed out"
    except TimeoutError:
        pass

    # Phase 3 — the audio-mux consumer (_mux_audio) branches + the render_plan seam wiring (no ffmpeg).
    import pathlib
    import tempfile
    from edit_studio.engine.edit_plan import stub_footage_plan
    # audio OFF (engine.audio != "mux") → no mux at all.
    assert _mux_audio(example_modular_plan(), "/x.mp4") is None, "audio-off never muxes"
    # audio ON but a modular piece has NO footage segments → a no-op (document), not a crash.
    mp = example_modular_plan(); mp.engine.audio = "mux"
    assert _mux_audio(mp, "/x.mp4")["status"] == "skipped", "no footage ⇒ audio no-op"
    # audio ON for footage but NO normalized-audio artifact → runtime_blocked (silent fallback, no raise).
    fp = stub_footage_plan(); fp.engine.audio = "mux"
    assert _mux_audio(fp, "/x.mp4")["status"] == "runtime_blocked", "no artifact ⇒ degrade to silent"
    # a normalized-audio artifact whose blob path is missing on disk ALSO degrades (not a crash).
    fp.artifacts = [{"type": "normalized-audio", "ref": "cas://tool/normalized-audio/sha256-aa",
                     "data": {"blob": "audio.wav", "audio_sha256": "a" * 64}, "blob_path": "/nope/audio.wav"}]
    assert _mux_audio(fp, "/x.mp4")["status"] == "runtime_blocked", "unresolvable blob ⇒ degrade"

    # render_plan THREADS the mux seam: a fake page + fake encode + fake mux prove the wiring end-to-end
    # (the real ChromiumPage/ffmpeg/mux are exercised by the REAL-render + audio_mux self-checks).
    called = {}
    def fake_mux(plan, out, *, account=None):
        called["out"] = str(out)
        return {"status": "ok", "audio_spans": 2, "video_copied": True}
    outp = pathlib.Path(tempfile.mkdtemp(prefix="edit_studio_rp_")) / "e.mp4"
    def fake_encode(frames, fps, out, aspect):
        pathlib.Path(out).write_bytes(b"MP4")
    small = example_modular_plan(); small.duration = 0.5; small.fps = 4
    rep = render_plan(small, "/unused", outp, page_factory=lambda: FakePage(dur=0.5),
                      encode=fake_encode, mux=fake_mux)
    assert rep["audio_mux"]["status"] == "ok" and called["out"] == str(outp), ("mux seam wired", rep, called)

    # still_times: n settled holds over the duration, each captured 80% into its 1/n window; pure.
    assert still_times(1, 10.0) == [8.0], still_times(1, 10.0)
    assert still_times(5, 10.0) == [1.6, 3.6, 5.6, 7.6, 9.6], still_times(5, 10.0)
    assert still_times(0, 10.0) == [] and still_times(3, 0) == []
    assert all(0 < t < 10.0 for t in still_times(5, 10.0)), "every still time is strictly inside [0, dur)"

    # render_stills: load once, capture one PNG per slide_time, write slide-NN.png — no ffmpeg. The
    # fake page WRITES a real PNG per capture (ChromiumPage does the same), so the copy-out is exercised.
    class FakeStillPage:
        def __init__(self, scratch):
            self._scratch, self._i, self.rendered = pathlib.Path(scratch), 0, []
        def load(self, url, *, gpu, size=None): self.loaded = (url, gpu, size)
        def ready(self): return True
        def dur(self): return None
        def render(self, t): self.rendered.append(t)
        def capture(self):
            f = self._scratch / f"cap_{self._i:03d}.png"
            f.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(16))
            self._i += 1
            return f
    scratch = tempfile.mkdtemp(prefix="edit_studio_stillcap_")
    out_dir = pathlib.Path(tempfile.mkdtemp(prefix="edit_studio_stillout_"))
    sp = example_modular_plan(); sp.duration = 10.0; sp.content_type = "carousel"
    sp.target_aspect = "4:5"
    captured_page = {}
    def _mk_still_page():
        captured_page["p"] = FakeStillPage(scratch)
        return captured_page["p"]
    srep = render_stills(sp, "/unused", out_dir, still_times(4, sp.duration),
                         page_factory=_mk_still_page)
    assert captured_page["p"].loaded[2] == (1080, 1350), ("carousel loads the 4:5 viewport", captured_page["p"].loaded)
    assert srep["frames"] == 4 and len(srep["paths"]) == 4, srep
    assert [pathlib.Path(p).name for p in srep["paths"]] == \
        ["slide-01.png", "slide-02.png", "slide-03.png", "slide-04.png"], srep["paths"]
    assert all(pathlib.Path(p).is_file() for p in srep["paths"]), "each slide PNG written to out_dir"

    print("edit_studio.engine.renderer self-check: OK")


if __name__ == "__main__":
    import os
    _self_check()                                    # always: the offline FakePage contract check
    if os.environ.get("EDIT_STUDIO_REAL_RENDER") == "1":
        _real_render_check()                         # opt-in: the live chromium+ffmpeg end-to-end proof
