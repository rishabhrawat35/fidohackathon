"""Edit Plan (EDL) — W3. The snapshot the composer emits and the renderer replays.

ONE canonical plan shape drives *every* style shape (modular-webgl / modular-canvas2d /
inline-single-file / inline-footage), because the page/runtime contract is byte-identical
across all four (STYLE_ENGINE_CONTRACT.md §1). The only per-shape variation the plan carries is:
  - what `authored_code` the composer wrote (every shape),
  - a `footage` block that is present ONLY for inline-footage (contract §3/§4),
  - which `timing` files exist (present-or-absent, typed — contract §2).

Determinism model (contract §1): fixed seed + render(t) a pure function of t. The plan records
the seed; it is NOT passed at runtime. Regenerate = re-author (new plan); Re-render = replay this
plan → bit-stable pixels. For footage, the normalized frame store is PART of determinism, so it is
pinned by content ref, not inlined (resolved decision 5).

Dataclasses model a plan in Python (typed authoring surface + round-trips to/from the JSON the agent
actually emits). `validate_plan(dict)` is the real contract gate — it runs on the emitted JSON, the
way harness.validate_style runs on a manifest. Mirror of edit_studio.styles.harness.

    python -m edit_studio.engine.edit_plan        # assert-based self-check
"""
from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass, field

# Shape vocabulary — matches styles/_onboarding/catalog_analysis.json buckets exactly, so the
# plan's `shape` is the same string the catalog already uses. No translation layer.
SHAPES = {"modular-webgl", "modular-canvas2d", "inline-single-file", "inline-footage"}
FOOTAGE_SHAPES = {"inline-footage"}

# engine.stack vocab — copied verbatim from the style manifests (engine.stack) so the plan needs no
# translation from the manifest. GPU branching keys on "webgl2" ∈ stack (contract §2).
STACK_TOKENS = {"canvas2d", "webgl2", "svg", "ffmpeg", "yt-dlp", "audio"}

# Segment modes (contract §4): the canonical footage unit {t, clip, f0, f1, mode}.
SEG_MODES = {"cut", "freeze", "slowmo", "split"}

ASPECTS = {"16:9", "9:16", "4:5"}
# authored_in = captions drawn INSIDE the style's render (toggled on/off only, decision 2).
# from_timing (Phase 2, Developer ask 14) = captions BURNED externally from a word-timings artifact in
# a post-pass over the rendered frames — a genuinely new render consumer, visibly distinct.
CAPTION_MODES = {"authored_in", "from_timing"}
CAPTION_POSITIONS = {"bottom", "center", "top"}

# Typed artifact kinds a tool produces, read BY TYPE (Developer ask 12). Kept in sync with
# tools.artifacts.ARTIFACT_TYPES; duplicated here so the plan gate needs no tools import.
# normalized-audio (Phase 3, Developer ask 15) rides the same artifacts[] block; its data carries the
# audio content hash + sidecar name (the bytes live in the tool artifact store, not on the plan).
ARTIFACT_TYPES = {"cut-list", "scenes", "word-timings", "normalized-audio"}


# --------------------------------------------------------------------------- universal blocks
@dataclass
class Engine:
    """Which runtime this plan plays against; W5 branches GPU provisioning on `stack`."""
    stack: list[str]
    audio: str = "none"
    runtime: list[str] = field(default_factory=list)


@dataclass
class Captions:
    """Captions come from one of two sources (CAPTION_MODES), never both (no double-burn):
      - authored_in: drawn INSIDE the style's render; captions-OFF via the style's query toggle;
      - from_timing (Phase 2): BURNED externally in a post-pass over the rendered frames from a
        word-timings artifact (speech-synced). The base render is forced captions-OFF so the burn is
        the single caption source. The burn params (position/font_scale) are defaults, not hardcoded."""
    enabled: bool = True
    mode: str = "authored_in"
    toggle: str = "?nosub"              # query flag the renderer appends when the base draws no captions
    safe_zones_9x16: str = ""
    subs_exported: bool = True          # window.SUBS still emitted for later/optional use
    # from_timing burn params (ignored for authored_in). Defaults resolved per-plan, not in the renderer.
    position: str = "bottom"            # bottom | center | top — where the burned caption band sits
    font_scale: float = 1.0            # multiplier on the frame-height-derived base caption size


@dataclass
class Timing:
    """Present-or-absent beat/word timing (contract §2). Each is a ref into the authored assets, or
    None when the style has no such file. W4/W5 quantize motion+captions when present, free-run when
    absent. `score` doubles as the on-screen poster grid for swiss (one file, two consumers)."""
    score: str | None = None           # swiss only: bpm/grid (drives BEAT/E8/E16/BAR quantization)
    score_bpm: float | None = None     # pulled up so the renderer need not open the file to quantize
    dur: str | None = None             # blueprint + swiss: per-line narration duration
    words_rel: str | None = None       # swiss only: per-word onset offsets


# --------------------------------------------------------------------------- footage-only blocks
@dataclass
class Segment:
    """Canonical footage unit (contract §4) — a SUPERSET wrapper (resolved decision 1): the composer
    TRANSLATES whatever authored file a style uses (film.json / timeline.json) into this one shape.
    Modular/inline styles have no segments at all (footage block is None)."""
    t: float                           # timeline second this segment starts at
    clip: str                          # key into frames_manifest / frame store
    f0: int                            # source frame index, inclusive
    f1: int                            # source frame index; f0==f1 ⇒ freeze
    mode: str = "cut"                  # cut | freeze | slowmo | split
    alpha: float | None = None         # slowmo: cross-blend alpha for fractional-index tween
    frac: float | None = None          # slowmo: fractional source index
    second: list[int] | None = None    # split: the second [f0,f1] range
    crop: list[int] | None = None      # split: 960×1080 x-crop window [x,y,w,h]


@dataclass
class Footage:
    """The inline-footage delta (contract §3). Pinned by content ref — the normalized JPEG store is
    large and part of determinism, so it is content-addressed, not inlined (resolved decision 5)."""
    frame_store_ref: str               # content-addressed handle to assets/<clip>/NNN.jpg sequences
    frames_manifest: dict              # {clip: {frame_count, fps_src, src_w, src_h}}
    prep_chain: str                    # exact ffmpeg grade/scale filter string (byte-stable)
    fps_src: dict                      # {clip: fps_src} — part of determinism
    sources: str                       # ref to SOURCES.jsonl provenance ledger (REQUIRED, decision 6)
    segments: list[Segment] = field(default_factory=list)
    tracking: list[dict] = field(default_factory=list)   # source-pixel overlay keyframes (optional)
    homography: dict | None = None     # pitch.json perspective matrices (optional)


# --------------------------------------------------------------------------- the plan
@dataclass
class EditPlan:
    style_id: str
    source_ref: str                    # vendored render/ ref (commit / content hash) this plays against
    shape: str                         # one of SHAPES
    engine: Engine
    duration: float                    # authoritative when window.DUR is absent (inline-single)
    fps: int
    aspect: str                        # the aspect this plan was authored AT (native 16:9, or a port)
    seed: str                          # recorded, NOT passed at runtime
    captions: Captions
    # authored_code + assets: the fresh modules / inline index.html the composer wrote, snapshotted
    # verbatim. list of {path, sha} refs into the plan's content store.
    authored_code: list[dict] = field(default_factory=list)
    assets: list[dict] = field(default_factory=list)
    timing: Timing = field(default_factory=Timing)
    footage: Footage | None = None     # present ONLY for inline-footage
    # Optional typed artifacts (Developer ask 12): a non-footage piece can carry a cut-list, scenes
    # or word-timings read BY TYPE, not by the feature that made them. Absent OR empty ⇒ the plan
    # validates exactly as before. Each item: {type, ref, data}. Serialized as a plain list of dicts.
    artifacts: list[dict] = field(default_factory=list)
    target_aspect: str | None = None   # a re-author target (9:16/4:5); None ⇒ rendered at `aspect`
    content_type: str = "reel"
    prompt: str = ""                   # the brief that authored this plan (snapshot, for Regenerate)
    account: str | None = None         # owning account (config.use_account key); private per account
    plan_version: str = "1"

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "EditPlan":
        d = dict(d)
        d["engine"] = Engine(**d["engine"]) if isinstance(d.get("engine"), dict) else d["engine"]
        d["captions"] = Captions(**d["captions"]) if isinstance(d.get("captions"), dict) else d["captions"]
        d["timing"] = Timing(**d["timing"]) if isinstance(d.get("timing"), dict) else d.get("timing", Timing())
        f = d.get("footage")
        if isinstance(f, dict):
            f = dict(f)
            f["segments"] = [Segment(**s) if isinstance(s, dict) else s for s in f.get("segments", [])]
            d["footage"] = Footage(**f)
        return EditPlan(**d)


# --------------------------------------------------------------------------- the gate
def validate_plan(p: dict) -> list[str]:
    """Return contract violations for a plan dict (empty = clean). Runs on the emitted JSON — the
    plan is an agent-authored artifact feeding a renderer, so this is a real trust boundary."""
    errs: list[str] = []

    for k in ("style_id", "source_ref", "shape", "engine", "duration", "fps", "aspect", "seed",
              "captions", "authored_code"):
        if k not in p or p[k] in (None, "", []):
            errs.append(f"{k}: missing/empty (required for every shape)")
    if errs:
        return errs  # nothing else is checkable without the core fields

    shape = p["shape"]
    if shape not in SHAPES:
        errs.append(f"shape: {shape!r} not in {sorted(SHAPES)}")

    eng = p["engine"] or {}
    stack = eng.get("stack") or []
    if not stack:
        errs.append("engine.stack: empty — W5 cannot pick a GPU mode")
    bad = set(stack) - STACK_TOKENS
    if bad:
        errs.append(f"engine.stack: unknown {sorted(bad)} (allowed {sorted(STACK_TOKENS)})")

    if not isinstance(p["duration"], (int, float)) or p["duration"] <= 0:
        errs.append("duration: must be a positive number (authoritative when window.DUR absent)")
    if not isinstance(p["fps"], int) or p["fps"] <= 0:
        errs.append("fps: must be a positive int")
    if p["aspect"] not in ASPECTS:
        errs.append(f"aspect: {p['aspect']!r} not in {sorted(ASPECTS)}")
    if p.get("target_aspect") not in (None, *ASPECTS):
        errs.append(f"target_aspect: {p['target_aspect']!r} not in {sorted(ASPECTS)}")

    caps = p["captions"] or {}
    mode = caps.get("mode")
    if mode not in CAPTION_MODES:
        errs.append(f"captions.mode: {mode!r} not in {sorted(CAPTION_MODES)}")
    if not isinstance(caps.get("enabled"), bool):
        errs.append("captions.enabled: must be bool (the user-optional toggle)")
    if not caps.get("enabled", True) and not caps.get("toggle"):
        errs.append("captions.toggle: required when captions are disabled (how W5 renders captions-off)")
    # from_timing burn params are a render trust boundary (fed to the frame-overlay pass). An absent
    # word-timings artifact is NOT a plan error — it degrades at render time (runtime_blocked), per spec.
    if mode == "from_timing":
        if caps.get("position", "bottom") not in CAPTION_POSITIONS:
            errs.append(f"captions.position: {caps.get('position')!r} not in {sorted(CAPTION_POSITIONS)}")
        fs = caps.get("font_scale", 1.0)
        if not isinstance(fs, (int, float)) or fs <= 0:
            errs.append("captions.font_scale: must be a positive number")

    tim = p.get("timing") or {}
    if tim.get("score") and tim.get("score_bpm") in (None, 0):
        errs.append("timing.score_bpm: required when a score is present (drives beat quantization)")

    # footage block: required for inline-footage, forbidden otherwise.
    foot = p.get("footage")
    if shape in FOOTAGE_SHAPES:
        errs += _validate_footage(foot)
    elif foot not in (None, {}):
        errs.append(f"footage: must be absent for shape {shape!r} (only inline-footage carries it)")

    # Typed artifacts block (D12): optional, allowed on ANY shape — this is the relaxed coupling that
    # lets segment data (a cut-list, scenes, word-timings) ride a NON-footage piece. Absent or empty
    # ⇒ no change to validation; when present it is validated per-type (a trust boundary feeding the
    # renderer), so a malformed item returns a specific error rather than passing through.
    errs += _validate_artifacts(p.get("artifacts"))
    return errs


# Per-type shape checks for the typed artifacts block. The single schema source a consumer reads.
def _validate_artifacts(arts) -> list[str]:
    if arts in (None, []):
        return []                                        # absent == empty == unchanged validation
    if not isinstance(arts, list):
        return ["artifacts: must be a list of {type, ref, data}"]
    errs: list[str] = []
    for i, a in enumerate(arts):
        if not isinstance(a, dict):
            errs.append(f"artifacts[{i}]: must be an object {{type, ref, data}}")
            continue
        t = a.get("type")
        if t not in ARTIFACT_TYPES:
            errs.append(f"artifacts[{i}].type: {t!r} not in {sorted(ARTIFACT_TYPES)}")
            continue
        if not a.get("ref"):
            errs.append(f"artifacts[{i}].ref: missing (content-addressed handle)")
        data = a.get("data") or {}
        if t == "cut-list":
            errs += _check_rows(data.get("segments"), ("t0", "t1", "keep"), f"artifacts[{i}].data.segments")
        elif t == "scenes":
            errs += _check_rows(data.get("scenes"), ("t0", "t1"), f"artifacts[{i}].data.scenes")
        elif t == "word-timings":
            errs += _check_rows(data.get("words"), ("t0", "t1", "text"), f"artifacts[{i}].data.words")
        elif t == "normalized-audio":
            # The audio bytes live in the tool artifact store; the plan carries the blob name + the
            # audio content hash (determinism anchor) so the mux can resolve + verify it.
            for k in ("blob", "audio_sha256"):
                if not data.get(k):
                    errs.append(f"artifacts[{i}].data.{k}: missing (required for normalized-audio)")
    return errs


def _check_rows(rows, keys, where) -> list[str]:
    if not isinstance(rows, list) or not rows:
        return [f"{where}: missing/empty (required for this artifact type)"]
    for j, r in enumerate(rows):
        if not isinstance(r, dict) or any(k not in r for k in keys):
            return [f"{where}[{j}]: must carry {list(keys)}"]
    return []


def artifacts_by_type(p) -> dict:
    """{type: data} for a plan dict's typed artifacts block — the by-type read the composer/consumers
    use (Developer ask 12). Last wins if a type repeats (consumers expect one per type)."""
    arts = (p.get("artifacts") if isinstance(p, dict) else getattr(p, "artifacts", None)) or []
    return {a["type"]: a.get("data") or {} for a in arts if isinstance(a, dict) and a.get("type")}


def _validate_footage(foot) -> list[str]:
    if not foot:
        return ["footage: required for inline-footage (frame store + provenance + segments)"]
    errs = []
    for k in ("frame_store_ref", "frames_manifest", "prep_chain", "fps_src", "sources", "segments"):
        if not foot.get(k):
            errs.append(f"footage.{k}: missing (part of the determinism snapshot / shippable gate)")
    for i, s in enumerate(foot.get("segments") or []):
        if s.get("mode") not in SEG_MODES:
            errs.append(f"footage.segments[{i}].mode: {s.get('mode')!r} not in {sorted(SEG_MODES)}")
        for k in ("t", "clip", "f0", "f1"):
            if k not in s:
                errs.append(f"footage.segments[{i}].{k}: missing")
        if s.get("mode") == "split" and not (s.get("second") and s.get("crop")):
            errs.append(f"footage.segments[{i}]: split mode needs `second` range + `crop` window")
        if s.get("mode") == "slowmo" and s.get("alpha") is None:
            errs.append(f"footage.segments[{i}]: slowmo mode needs cross-blend `alpha`")
    # provenance is the shippable gate (contract §3): a plan without it is not legally shippable.
    return errs


# --------------------------------------------------------------------------- worked examples
def example_modular_plan() -> EditPlan:
    """A real modular-canvas2d plan (swiss-motion shape): authored code + present timing, no footage.
    Exercises text_brief only — the common case (58 of 66 catalog styles are modular)."""
    return EditPlan(
        style_id="lemo.swissmotion",
        source_ref="9eb7739a0fca4c6990fe966cb8b87b1930f7193a:styles/swiss-motion/demo",
        shape="modular-canvas2d",
        engine=Engine(stack=["canvas2d", "ffmpeg"], audio="none",
                      runtime=["node>=20", "ffmpeg>=7", "chromium-headless-shell"]),
        duration=28.0,
        fps=24,
        aspect="16:9",
        target_aspect="9:16",
        seed="swiss:fixed-timeline",
        captions=Captions(enabled=True, safe_zones_9x16="central 84% height; caption band y~1500..1720"),
        authored_code=[
            {"path": "render/film.js", "sha": "a1b2c3d4"},
            {"path": "render/data/timeline.json", "sha": "e5f6a7b8"},
        ],
        assets=[{"path": "render/data/score.json", "sha": "11aa22bb"}],
        timing=Timing(score="render/data/score.json", score_bpm=120.0,
                      dur="render/voices/dur.json", words_rel="render/voices/words_rel.json"),
        content_type="reel",
        prompt="Explain why compound interest beats saving, in a crisp Swiss-grid motion piece.",
        account="shetalkswork",
    )


def stub_footage_plan() -> EditPlan:
    """A stub inline-footage plan (telestrator shape). The frame store / provenance are refs, not
    bytes — content-addressed (decision 5). Shows the canonical {t,clip,f0,f1,mode} segments incl.
    freeze + split. Stub = refs are placeholders until W8 runs; structurally complete + valid."""
    return EditPlan(
        style_id="lemo.telestrator",
        source_ref="9eb7739a0fca4c6990fe966cb8b87b1930f7193a:styles/telestrator/demo",
        shape="inline-footage",
        engine=Engine(stack=["canvas2d", "ffmpeg", "yt-dlp"], audio="none",
                      runtime=["node>=20", "ffmpeg>=7", "chromium-headless-shell", "python3"]),
        duration=22.0,
        fps=24,
        aspect="16:9",
        seed="telestrator:timeline.json",
        captions=Captions(enabled=True, safe_zones_9x16="re-author HUD into central 84% height"),
        authored_code=[{"path": "render/index.html", "sha": "deadbeef"}],
        timing=Timing(dur="render/timeline.vo"),  # VO lines drive subtitle timing; no score/words_rel
        footage=Footage(
            frame_store_ref="cas://frames/sha256-0ac1…",   # content-addressed, pinned
            frames_manifest={"play1": {"frame_count": 540, "fps_src": 25, "src_w": 1280, "src_h": 720}},
            prep_chain="hqdn3d=deblock,scale=1920:1080:flags=lanczos,unsharp,eq=…,colorbalance=…",
            fps_src={"play1": 25},
            sources="render/SOURCES.jsonl",
            segments=[
                Segment(t=0.0, clip="play1", f0=0, f1=120, mode="cut"),
                Segment(t=5.0, clip="play1", f0=120, f1=120, mode="freeze"),     # f0==f1 ⇒ freeze
                Segment(t=7.5, clip="play1", f0=120, f1=300, mode="slowmo", alpha=0.5, frac=0.5),
                Segment(t=14.0, clip="play1", f0=300, f1=420, mode="split",
                        second=[60, 180], crop=[480, 0, 960, 1080]),
            ],
            tracking=[{"t": 7.5, "px": [640, 360]}],
            homography={"play1": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]},
        ),
        content_type="reel",
        prompt="Break down the winning goal with telestrator callouts and a freeze-frame.",
        account="shetalkswork",
    )


def _self_check() -> None:
    # 1. the modular example round-trips through JSON and validates clean.
    m = example_modular_plan()
    d = json.loads(json.dumps(m.to_dict()))
    assert validate_plan(d) == [], f"modular example must be clean, got: {validate_plan(d)}"
    assert EditPlan.from_dict(d).style_id == "lemo.swissmotion", "round-trip must reconstruct"

    # 2. the footage stub validates clean and carries the canonical segment superset.
    fp = stub_footage_plan().to_dict()
    assert validate_plan(fp) == [], f"footage stub must be clean, got: {validate_plan(fp)}"
    modes = {s["mode"] for s in fp["footage"]["segments"]}
    assert {"cut", "freeze", "slowmo", "split"} <= modes, modes

    # 3. a modular plan carrying a footage block is rejected (shape/footage coupling).
    bad = m.to_dict()
    bad["footage"] = stub_footage_plan().to_dict()["footage"]
    assert any("footage" in e for e in validate_plan(bad)), "modular+footage must fail"

    # 4. an inline-footage plan MISSING provenance is rejected (shippable gate, contract §3).
    nofoot = stub_footage_plan().to_dict()
    nofoot["footage"]["sources"] = ""
    assert any("sources" in e for e in validate_plan(nofoot)), "footage w/o provenance must fail"

    # 5. captions-off without a toggle is rejected (W5 needs the path to render captions-off).
    noToggle = m.to_dict()
    noToggle["captions"]["enabled"] = False
    noToggle["captions"]["toggle"] = ""
    assert any("toggle" in e for e in validate_plan(noToggle)), "captions-off needs a toggle"

    # 6. a score present without a bpm is rejected (quantization needs the grid).
    nobpm = m.to_dict()
    nobpm["timing"]["score_bpm"] = None
    assert any("score_bpm" in e for e in validate_plan(nobpm)), "score w/o bpm must fail"

    # 7. a split segment missing its crop window is rejected.
    nocrop = stub_footage_plan().to_dict()
    for s in nocrop["footage"]["segments"]:
        if s["mode"] == "split":
            s["crop"] = None
    assert any("split" in e for e in validate_plan(nocrop)), "split w/o crop must fail"

    # 8. D12 typed artifacts block.
    #    (a) the baseline: a plan with no block validates byte-identically to before (absent==empty).
    base_errs = validate_plan(m.to_dict())
    m_empty = m.to_dict(); m_empty["artifacts"] = []
    assert validate_plan(m_empty) == base_errs == [], "empty block == absent == unchanged validation"

    #    (b) a well-formed cut-list rides a NON-footage (modular) plan: validates + round-trips.
    cut = {"type": "cut-list", "ref": "cas://tool/cut-list/sha256-aa",
           "data": {"segments": [{"t0": 0.0, "t1": 2.0, "keep": True}, {"t0": 2.0, "t1": 3.0, "keep": False}]}}
    withcut = m.to_dict(); withcut["artifacts"] = [cut]
    assert validate_plan(withcut) == [], f"cut-list on a non-footage plan must validate: {validate_plan(withcut)}"
    rt = json.loads(json.dumps(withcut))
    assert validate_plan(rt) == [] and rt["artifacts"][0]["data"]["segments"][1]["keep"] is False, "round-trip lossless"
    assert artifacts_by_type(rt)["cut-list"]["segments"], "by-type read returns the cut-list data"

    #    (c) a malformed cut-list returns a SPECIFIC error (validated, not passed through).
    bad = m.to_dict(); bad["artifacts"] = [{"type": "cut-list", "ref": "cas://x", "data": {"segments": [{"t0": 0}]}}]
    assert any("segments" in e for e in validate_plan(bad)), "malformed cut-list must be caught"
    unk = m.to_dict(); unk["artifacts"] = [{"type": "mystery", "ref": "cas://x", "data": {}}]
    assert any("type" in e for e in validate_plan(unk)), "unknown artifact type must be caught"

    #    (d) scenes + word-timings shapes validate.
    ok2 = m.to_dict(); ok2["artifacts"] = [
        {"type": "scenes", "ref": "cas://s", "data": {"scenes": [{"t0": 0.0, "t1": 5.0}]}},
        {"type": "word-timings", "ref": "cas://w", "data": {"words": [{"t0": 0.0, "t1": 0.5, "text": "hi"}]}}]
    assert validate_plan(ok2) == [], f"scenes+words must validate: {validate_plan(ok2)}"

    #    (e) Phase 3 normalized-audio: a well-formed artifact (blob + audio hash) validates; a missing
    #        audio hash is a specific error. The audio bytes themselves live in the tool store.
    na = m.to_dict(); na["artifacts"] = [{"type": "normalized-audio", "ref": "cas://tool/normalized-audio/sha256-aa",
        "data": {"blob": "audio.wav", "audio_sha256": "a" * 64, "codec": "aac", "duration": 3.0}}]
    assert validate_plan(na) == [], f"normalized-audio must validate: {validate_plan(na)}"
    bad_na = m.to_dict(); bad_na["artifacts"] = [{"type": "normalized-audio", "ref": "cas://x", "data": {"blob": "a.wav"}}]
    assert any("audio_sha256" in e for e in validate_plan(bad_na)), "normalized-audio w/o audio hash must fail"

    # 9. Phase-2 captions.mode=from_timing: accepted by the gate (was authored_in-only before); its
    #    burn params are validated; an absent word-timings artifact is NOT a plan error (render-time degrade).
    ft = m.to_dict()
    ft["captions"]["mode"] = "from_timing"
    assert validate_plan(ft) == [], f"from_timing mode must validate: {validate_plan(ft)}"
    ft["captions"]["position"] = "sideways"
    assert any("position" in e for e in validate_plan(ft)), "bad burn position must be caught"
    ft["captions"]["position"] = "center"; ft["captions"]["font_scale"] = 0
    assert any("font_scale" in e for e in validate_plan(ft)), "non-positive font_scale must be caught"
    bogus = m.to_dict(); bogus["captions"]["mode"] = "sideways"
    assert any("mode" in e for e in validate_plan(bogus)), "an unknown caption mode is still rejected"

    print("edit_studio.engine.edit_plan self-check: OK")


if __name__ == "__main__":
    _self_check()
