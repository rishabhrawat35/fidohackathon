"""Composer — W4. The agent contract + the deterministic parts of authoring an Edit Plan.

The composer is an AGENT: given a style capability + the normalized resource + a prompt it AUTHORS
fresh deterministic render code (contract §1 "authored code", decision — Regenerate = re-author).
That authoring is a model call and lives behind `compose()` as a seam; the full prose contract is in
COMPOSER_CONTRACT.md.

Two parts are NOT agent judgement — they are deterministic logic the composer runs, so they live
here as real, tested code:
  - arbitrate()      — the hybrid segmentation precedence rule: many candidate segments (user pins +
                       recommender + a base style) → one disjoint, gap-free timeline. (FLAGGED for a
                       human: the precedence ORDER below is a proposed default — see COMPOSER_CONTRACT.md.)
  - snapshot_seed()  — fold every agent-filled decision into one stable seed string, so the same
                       (resource + style + prompt + target + decisions) re-authors identically.

    python -m edit_studio.engine.composer      # assert-based self-check
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import tempfile
from dataclasses import dataclass, field

from edit_studio.engine.edit_plan import (
    Captions, EditPlan, Engine, Footage, Segment, Timing, validate_plan,
)

# Global + per-tenant editing principles (common/), surfaced into the author prompt so EVERY compose()
# authors against them. Optional + guarded: a missing loader degrades to the prompt as it was.
try:
    import sys as _sys
    _common_dir = str(pathlib.Path(__file__).resolve().parents[2] / "common")  # product/src/common
    if _common_dir not in _sys.path:
        _sys.path.insert(0, _common_dir)
    from principles import load_principles as _load_principles
except Exception:  # pragma: no cover - offline/standalone
    _load_principles = None

# What the composer reads for one piece (contract §3 input matrix). `normalized_resource` is W8's
# output for footage styles (frame store + provenance + timing); None/text-only for modular+inline.
@dataclass
class ComposerInput:
    style_spec: str                    # the style's STYLE.md grammar (how this style says things)
    reference_code: list[dict]         # the vendored render/ files to author AGAINST (not copy)
    prompt: str                        # the user brief
    motion_grammar: str = ""           # styles/_shared/MOTION.md — the universal motion method + QA
                                       # loop, authored against on EVERY piece (loaded if left blank)
    content_type: str = "reel"         # reel | story | carousel | image
    captions_enabled: bool = True      # the user-optional checkbox (default ON, decision 1)
    target_aspect: str | None = None   # 9:16 / 4:5 → a re-author (not a resize, contract §4)
    normalized_resource: dict | None = None   # W8 output (footage frame store + timing); None if text-only
    account: str | None = None
    # The chosen style's identity, needed to assemble the plan skeleton (style_id / engine.stack /
    # source_ref / native aspect / caption safe-zones). This is the style's manifest.json — plain
    # facts about the style, NOT agent judgement. `shape` is the catalog bucket (catalog_analysis.json);
    # inferred from the manifest + resource when omitted, but inline-single-file must be passed (only
    # the manifest+folder-shape distinguishes it, and 3 of 66 styles are inline-single).
    manifest: dict | None = None
    shape: str | None = None


class ComposeError(ValueError):
    """compose() refused to author a valid plan (bad brief / missing style identity / failed the
    author-time checks). The composer is the FIRST place a bad brief is caught (contract §Acceptance)."""


# What the authoring agent hands back (the creative content of one piece). compose() folds this into
# the plan skeleton it builds from the style identity. The author is the model seam; this is its
# typed return so the deterministic assembly + gate around it is real, tested code.
@dataclass
class Authored:
    authored_code: list[dict]          # the fresh film/subject modules or inline index.html {path, sha}
    duration: float                    # film length (authoritative when window.DUR is absent)
    fps: int = 24
    assets: list[dict] = field(default_factory=list)
    timing: dict = field(default_factory=dict)   # {score, score_bpm, dur, words_rel} present-or-absent
    footage: dict | None = None        # Footage-shaped dict (inline-footage only)
    glyphs: str | None = None          # inline-single: every glyph the authored fonts preload (decision 7)


# A candidate span the composer may place on the timeline before arbitration.
@dataclass
class CandidateSegment:
    t0: float
    t1: float
    style_id: str
    source: str = "base"               # "user_pin" | "recommender" | "base"
    priority: int = 0                  # tie-breaker within a source (higher wins)
    note: str = ""


# DECIDED precedence (2026-11-10, COMPOSER_CONTRACT.md §Hybrid). Lower rank = wins. These are three
# KINDS of signal, not competing intents: base = the default canvas (the floor, gap-fills), a
# recommender pick = opted-in refinement that must be able to override the default or it is useless,
# a user_pin = a hard lock that an agent guess must never override. Hence pin > recommender > base.
_SOURCE_RANK = {"user_pin": 0, "recommender": 1, "base": 2}


def arbitrate(candidates: list[CandidateSegment], dur: float) -> list[CandidateSegment]:
    """Resolve overlapping candidate spans into ONE disjoint, gap-free cover of [0, dur].

    Precedence when spans overlap (DECIDED, COMPOSER_CONTRACT.md §Hybrid):
      1. source rank: a user pin beats the recommender beats the base style;
      2. within a source: higher `priority`, then earlier `t0`, then declaration order (stable).
    The winner owns each instant; lower-precedence spans are trimmed/split around it. Any instant
    no candidate covers is filled by the base style if one exists, else left as a gap the caller must
    resolve (arbitrate does not invent a style). Determinism: a pure function of the inputs."""
    if dur <= 0:
        return []
    ordered = sorted(
        enumerate(candidates),
        key=lambda ic: (_SOURCE_RANK.get(ic[1].source, 99), -ic[1].priority, ic[1].t0, ic[0]),
    )
    # Walk highest-precedence first; paint each onto the free part of the timeline.
    painted: list[CandidateSegment] = []            # kept spans, disjoint
    def _free(a: float, b: float) -> list[tuple[float, float]]:
        """Sub-intervals of [a,b] not already painted."""
        gaps = [(max(a, 0.0), min(b, dur))]
        for p in painted:
            ng = []
            for g0, g1 in gaps:
                if p.t1 <= g0 or p.t0 >= g1:
                    ng.append((g0, g1)); continue
                if g0 < p.t0:
                    ng.append((g0, p.t0))
                if p.t1 < g1:
                    ng.append((p.t1, g1))
            gaps = ng
        return [(a, b) for a, b in gaps if b - a > 1e-9]

    for _, c in ordered:
        for g0, g1 in _free(c.t0, c.t1):
            painted.append(CandidateSegment(g0, g1, c.style_id, c.source, c.priority, c.note))

    # Fill gaps with the base style (lowest-rank source labelled "base"), if any.
    base = next((c.style_id for c in candidates if c.source == "base"), None)
    if base is not None:
        for g0, g1 in _free(0.0, dur):
            painted.append(CandidateSegment(g0, g1, base, "base", -1, "gap-fill"))

    painted.sort(key=lambda c: c.t0)
    return painted


def snapshot_seed(inp: ComposerInput, decisions: dict) -> str:
    """Fold the agent's filled decisions + the inputs into one stable seed. Same inputs + same
    decisions ⇒ same seed ⇒ the plan re-authors + re-renders identically (contract §1 determinism).
    Content-addressed: a sha over the canonical JSON of everything that shaped the plan."""
    payload = {
        "style": [r.get("path") + ":" + r.get("sha", "") for r in inp.reference_code],
        "prompt": inp.prompt,
        "content_type": inp.content_type,
        "captions_enabled": inp.captions_enabled,
        "target_aspect": inp.target_aspect,
        "resource": (inp.normalized_resource or {}).get("frame_store_ref"),
        # Fold the typed tool artifacts' content refs into the seed (Phase 2): a build that burns
        # captions from a word-timings artifact must key differently from one without it (or with a
        # different timing), so caption-on-from-timing never cache-hits authored-in on the same input.
        # `decisions["captions"]` carries the caption MODE + burn params (routes.py), also folded here.
        "artifacts": sorted(a.get("ref", "") for a in ((inp.normalized_resource or {}).get("artifacts") or [])),
        "decisions": decisions,
        # RCA PRD1: a brief bundle has frame_store_ref=None + artifacts=[], so WITHOUT these the actual
        # brief text and the account never entered the seed — two different briefs (or two accounts) with
        # the same style/prompt/decisions collided on one seed and replayed each other's authored film.
        # Fold the whole normalized brief content + the account so the authored cache can never cross them.
        "brief": hashlib.sha256(
            json.dumps(inp.normalized_resource or {}, sort_keys=True, default=str).encode()).hexdigest()[:16],
        "account": inp.account,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "edit:" + hashlib.sha256(blob.encode()).hexdigest()[:16]


def compose(inp: ComposerInput, decisions: dict | None = None, *, author=None) -> EditPlan:
    """Author an Edit Plan from the input + the agent's filled decisions.

    compose() is deterministic ORCHESTRATION around a model seam, not the model itself:
      1. seed = snapshot_seed(inp, decisions) — pins every decision into one content hash.
      2. author(inp, decisions, seed) → `Authored` — THE model call: reads the style grammar +
         reference modules + resource + prompt and writes FRESH render code per the style's shape
         (modular → film/subject modules + JSON; inline-single → one index.html; inline-footage →
         segments over W8's frame store). `author` is injectable; the default (`_default_author`)
         calls the MODEL-backed `_model_author` when a `claude` seam is configured (authoring fresh
         brief-specific code, materialized into a renderable catalog), and falls back to the
         deterministic `_reference_author` offline/on error — so build() runs end-to-end either way.
      3. HYBRID (decisions["hybrid"] present): place candidate segments → arbitrate() → one disjoint,
         gap-free timeline, carried in the plan (assets["hybrid/timeline.json"]).
      4. Assemble the plan skeleton from the style identity (manifest), enforce the author-time checks
         (font-preload for inline-single, decision 7), and gate on validate_plan().

    Determinism (contract §1): same inputs + same decisions ⇒ same seed ⇒ identical re-author.
    Regenerate = call compose() with new decisions; Re-render = replay the pinned plan."""
    decisions = decisions or {}
    if inp.manifest is None:
        raise ComposeError("compose: inp.manifest is required (the style's identity: id/engine/source/aspect)")
    seed = snapshot_seed(inp, decisions)
    author = author or _default_author

    if decisions.get("hybrid"):
        return _compose_hybrid(inp, decisions, seed, author)

    a = author(inp, decisions, seed)
    plan = _assemble(inp, decisions, seed, a)
    errs = validate_plan(plan.to_dict())
    if errs:
        raise ComposeError(f"authored plan failed the gate: {errs}")
    return plan


# What the composer reads straight off the style manifest — plain facts, not agent judgement.
def _shape(inp: ComposerInput) -> str:
    if inp.shape:
        return inp.shape
    stack = (inp.manifest.get("engine") or {}).get("stack") or []
    # A footage frame store routes to inline-footage; a BRIEF BUNDLE (kind=="brief", text/script
    # input for a modular/inline style — see web/_normalize_brief) is NOT footage even though it is a
    # non-None normalized_resource, so discriminate on kind, not mere presence.
    if _is_footage_resource(inp.normalized_resource):
        return "inline-footage"
    return "modular-webgl" if "webgl2" in stack else "modular-canvas2d"


def _is_footage_resource(res: dict | None) -> bool:
    """True only for an actual footage frame store — not a `kind=="brief"` text bundle."""
    return bool(res) and res.get("kind") != "brief" and bool(
        res.get("kind") == "footage" or res.get("frame_store_ref") or res.get("frames_manifest"))


def _source_ref(manifest: dict) -> str:
    src = manifest.get("source") or {}
    return f"{src.get('commit', '')}:{src.get('path', '')}"


def _engine(manifest: dict) -> Engine:
    eng = manifest.get("engine") or {}
    # audio token must be in STACK vocab or dropped; manifest free-texts it ("none (picture-only…)").
    return Engine(stack=list(eng.get("stack") or []),
                  audio="none" if "none" in str(eng.get("audio", "none")) else eng.get("audio"),
                  runtime=list(eng.get("runtime") or []))


def _assemble(inp: ComposerInput, decisions: dict, seed: str, a: Authored) -> EditPlan:
    """Build the plan skeleton from the style identity + fold in the authored content. Pure/deterministic."""
    m = inp.manifest
    shape = _shape(inp)
    caps = m.get("captions") or {}
    captions = Captions(enabled=inp.captions_enabled,
                        safe_zones_9x16=caps.get("safe_zones_9x16", ""))
    # Phase 2: the caption-burn selection (mode + burn params) rides `decisions["captions"]` (set by
    # the UI/route when speech-synced captions are on). It also enters the seed, so a from_timing build
    # keys distinctly from authored_in on the same input. Burn params default when unspecified.
    cd = decisions.get("captions") or {}
    if cd.get("mode") == "from_timing":
        captions.mode = "from_timing"
        captions.enabled = True
        captions.position = cd.get("position", captions.position)
        captions.font_scale = float(cd.get("font_scale", captions.font_scale))
    # Author-time check: inline-single preloads every font against the built text (decision 7) — a bad
    # brief fails HERE in W4, not at render in W5.
    if shape == "inline-single-file" and a.glyphs is not None:
        _check_font_preload(inp, decisions, a.glyphs)

    footage = None
    if shape in ("inline-footage",):
        footage = _to_footage(a.footage)

    # Phase 3 (Developer ask 15): the audio-mux control rides `decisions["audio"]` (set by the UI/route
    # when "include audio" is on). It flips engine.audio to "mux" so the renderer muxes the normalized-
    # audio artifact (carried BY TYPE in `artifacts`, like the cut-list/word-timings) into the output.
    # It's also folded into the seed (snapshot_seed folds `decisions`), so an audio-on build never
    # cache-hits an audio-off build on the same footage. A no-op for non-footage pieces (no source audio).
    eng = _engine(m)
    if (decisions.get("audio") or {}).get("enabled"):
        eng.audio = "mux"
        if "audio" not in eng.stack:
            eng.stack = [*eng.stack, "audio"]

    return EditPlan(
        style_id=m["id"],
        source_ref=_source_ref(m),
        shape=shape,
        engine=eng,
        duration=a.duration,
        fps=a.fps,
        aspect=(m.get("aspect") or {}).get("native", "16:9"),
        seed=seed,
        captions=captions,
        authored_code=a.authored_code,
        assets=a.assets,
        timing=Timing(**{k: a.timing.get(k) for k in ("score", "score_bpm", "dur", "words_rel")}),
        footage=footage,
        # D12: carry the tool artifacts attached by orchestration BY TYPE onto the plan, so the
        # renderer/consumers read them from the snapshot. Rides any shape (relaxed coupling).
        artifacts=list((inp.normalized_resource or {}).get("artifacts") or []),
        target_aspect=inp.target_aspect,
        content_type=inp.content_type,
        prompt=inp.prompt,
        account=inp.account,
    )


def _to_footage(f: dict | None) -> Footage:
    if not f:
        raise ComposeError("inline-footage: author returned no footage block (needs W8's frame store)")
    segs = [s if isinstance(s, Segment) else Segment(**s) for s in f.get("segments", [])]
    return Footage(
        frame_store_ref=f.get("frame_store_ref", ""),
        frames_manifest=f.get("frames_manifest", {}),
        prep_chain=f.get("prep_chain", ""),
        fps_src=f.get("fps_src", {}),
        sources=f.get("sources", ""),
        segments=segs,
        tracking=f.get("tracking", []),
        homography=f.get("homography"),
    )


def _check_font_preload(inp: ComposerInput, decisions: dict, glyphs: str) -> None:
    """Decision 7: every runtime string must stay within the glyphs the authored index.html preloads.
    The 'built text' is the brief + any caption/overlay text the decisions carry. A char outside the
    preloaded set would render as tofu at W5 with READY already true — so refuse it at author time."""
    built = inp.prompt + "".join(str(v) for v in (decisions.get("text") or []))
    missing = sorted({c for c in built if not c.isspace()} - set(glyphs))
    if missing:
        raise ComposeError(
            f"inline-single font-preload (decision 7): {missing[:12]} not in the authored glyph set — "
            "the brief needs glyphs the page does not preload; re-author the font subset or edit the brief.")


def _compose_hybrid(inp: ComposerInput, decisions: dict, seed: str, author) -> EditPlan:
    """Multiple styles over one piece (contract §Hybrid). Place the candidate segments the recommender
    + user pins produced, arbitrate() them into ONE disjoint, gap-free timeline, author the base
    content, and CARRY the per-segment style assignment in the plan (assets['hybrid/timeline.json']).

    ponytail: v1 authors ONE baseline (the ComposerInput's style) and records the assignment; truly
    authoring each segment's own style independently is the full version — add when a hybrid needs
    genuinely different render code per span, not just a recorded assignment."""
    cands = [c if isinstance(c, CandidateSegment) else CandidateSegment(**c) for c in decisions["hybrid"]]
    dur = decisions.get("duration") or max((c.t1 for c in cands), default=0.0)
    timeline = arbitrate(cands, dur)
    if not timeline:
        raise ComposeError("hybrid: arbitrate produced an empty timeline (duration <= 0?)")

    a = author(inp, decisions, seed)
    a.duration = dur
    plan = _assemble(inp, decisions, seed, a)
    # The hybrid identity + the arbitrated assignment, carried in the plan (assets is untyped list[dict]).
    ids = sorted({c.style_id for c in timeline})
    plan.style_id = "hybrid:" + "+".join(ids)
    plan.assets = list(plan.assets) + [{
        "path": "hybrid/timeline.json",
        "sha": hashlib.sha256((seed + "|hybrid").encode()).hexdigest()[:16],
        "segments": [{"t0": c.t0, "t1": c.t1, "style_id": c.style_id, "source": c.source, "note": c.note}
                     for c in timeline],
    }]
    errs = validate_plan(plan.to_dict())
    if errs:
        raise ComposeError(f"hybrid plan failed the gate: {errs}")
    return plan


def _reference_author(inp: ComposerInput, decisions: dict, seed: str) -> Authored:
    """Default authoring seam — DETERMINISTIC baseline so build() runs end-to-end today.

    It does NOT invent pixels: it snapshots the vendored reference modules as the authored code (sha
    folds the seed so Regenerate yields a distinct snapshot), derives present-or-absent timing from the
    reference files, and for footage maps W8's normalized_resource into the canonical Footage block. A
    model-backed author (AUTHORING_PROMPT.md) replaces this to write fresh per-brief film code; compose()
    does not change — it just calls `author`.

    ponytail: reference-passthrough, not fresh model authoring — the renderer replays the vendored
    render/ tree, so output is on-style but not brief-specific. Swap in the model author for bespoke code."""
    shape = _shape(inp)
    tag = seed.split(":")[-1]
    authored_code = [{"path": r["path"], "sha": hashlib.sha256((tag + r.get("sha", "")).encode()).hexdigest()[:8]}
                     for r in inp.reference_code] or [{"path": "render/index.html", "sha": tag[:8]}]

    # Present-or-absent timing, typed (contract §2): emit a timing file only when the reference carries
    # it AND we have the datum the gate needs (a score needs its bpm, else free-run).
    timing: dict = {}
    paths = [r.get("path", "") for r in inp.reference_code]
    bpm = decisions.get("score_bpm") or next((r.get("bpm") for r in inp.reference_code if r.get("bpm")), None)
    if any(p.endswith("score.json") for p in paths) and bpm:
        timing["score"] = next(p for p in paths if p.endswith("score.json"))
        timing["score_bpm"] = float(bpm)
    if any("dur" in p for p in paths):
        timing["dur"] = next(p for p in paths if "dur" in p)
    if any("words_rel" in p for p in paths):
        timing["words_rel"] = next(p for p in paths if "words_rel" in p)

    footage = None
    if shape == "inline-footage":
        footage = _footage_from_resource(inp.normalized_resource, decisions)

    return Authored(
        authored_code=authored_code,
        duration=float(decisions.get("duration", 20.0)),
        fps=int(decisions.get("fps", 24)),
        assets=[],
        timing=timing,
        footage=footage,
        # inline-single: in the passthrough the whole vendored font subset is present, so declare the
        # built text's own glyphs as covered (the real author reports the authored subset).
        glyphs=(inp.prompt + "".join(str(v) for v in (decisions.get("text") or [])))
                if shape == "inline-single-file" else None,
    )


def _footage_from_resource(res: dict | None, decisions: dict) -> dict:
    """Map W8's normalized_resource into a Footage-shaped dict.

    Segment source precedence (D12, read BY TYPE):
      1. authored footage segments on the resource (`res["segments"]`) — the explicit footage home;
      2. the attached `cut-list` tool artifact's KEPT spans (the footage-tidy rail) — this is the live
         consumer that makes a tidy-on build observably shorter than tidy-off;
      3. else ONE cut covering the first clip (a valid, if trivial, EDL).
    A `word-timings` artifact, when present, snaps the kept-span boundaries to the nearest word edge
    (word-boundary trims), so a cut never lands mid-word."""
    res = res or {}
    fm = res.get("frames_manifest") or {}
    by_type = _artifacts_by_type(res)
    segs = res.get("segments")
    if not segs and by_type.get("cut-list") and fm:
        segs = _segments_from_cutlist(by_type["cut-list"], fm, by_type.get("word-timings"))
    if not segs and fm:
        clip, meta = next(iter(fm.items()))
        segs = [{"t": 0.0, "clip": clip, "f0": 0, "f1": max(0, int(meta.get("frame_count", 1)) - 1), "mode": "cut"}]
    return {
        "frame_store_ref": res.get("frame_store_ref", ""),
        "frames_manifest": fm,
        "prep_chain": res.get("prep_chain", ""),
        "fps_src": res.get("fps_src", {}),
        "sources": res.get("sources", ""),
        "segments": segs or [],
        "tracking": res.get("tracking", []),
        "homography": res.get("homography"),
    }


def _artifacts_by_type(res: dict) -> dict:
    """{type: data} for the tool artifacts orchestration attached to the normalized resource."""
    return {a["type"]: a.get("data") or {} for a in (res.get("artifacts") or [])
            if isinstance(a, dict) and a.get("type")}


def _segments_from_cutlist(cut_data: dict, frames_manifest: dict, word_data: dict | None) -> list[dict]:
    """Turn a cut-list's KEPT spans into footage Segments over the first clip. Each kept [t0,t1] second
    range maps to a source frame range via the clip's fps_src; dropped (silent) spans are omitted, so
    the rendered timeline is shorter by exactly the removed span — the observable 'tidier' output.
    Boundaries snap to word edges when a word-timings artifact is present (word-boundary trims)."""
    clip, meta = next(iter(frames_manifest.items()))
    fps = float(meta.get("fps_src") or 25) or 25.0
    count = int(meta.get("frame_count") or 0)
    words = (word_data or {}).get("words") or []
    out: list[dict] = []
    t = 0.0                                              # output timeline cursor
    for span in cut_data.get("segments") or []:
        if not span.get("keep"):
            continue
        t0 = _snap(float(span["t0"]), words)
        t1 = _snap(float(span["t1"]), words)
        f0 = max(0, int(round(t0 * fps)))
        f1 = min(count - 1 if count else int(round(t1 * fps)), int(round(t1 * fps)))
        if f1 <= f0:
            continue
        out.append({"t": round(t, 3), "clip": clip, "f0": f0, "f1": f1, "mode": "cut"})
        t += (f1 - f0) / fps
    return out


def _snap(t: float, words: list[dict], tol: float = 0.25) -> float:
    """Snap a cut time to the nearest word boundary within `tol` seconds (word-boundary trims)."""
    if not words:
        return t
    bounds = [w["t0"] for w in words] + [w["t1"] for w in words]
    nearest = min(bounds, key=lambda b: abs(b - t))
    return round(nearest, 3) if abs(nearest - t) <= tol else t


# --------------------------------------------------------------------------- model-backed author
# Where materialized authored render trees live, keyed by seed. The vendored `render/` tree is COPIED
# here and the authored film/data files overwritten, so the renderer (which loads render/index.html off
# a catalog dir) plays the USER's fresh code. Env-overridable; a tmp subdir otherwise.
_AUTHORED_ROOT = os.environ.get("EDIT_STUDIO_AUTHORED_ROOT") or os.path.join(
    tempfile.gettempdir(), "edit_studio_authored")

# Which files are NEVER sent to the model as examples / never overwritten blindly: binary + license.
_REF_TEXT_EXT = {".js", ".html", ".json", ".css"}


def _catalog_root() -> pathlib.Path:
    """The vendored style catalog (same resolution the renderer uses). Read-only here."""
    env = os.environ.get("EDIT_STUDIO_CATALOG")
    return pathlib.Path(env) if env else pathlib.Path(__file__).resolve().parent.parent / "styles"


def _style_folder(style_id: str, catalog: pathlib.Path) -> pathlib.Path | None:
    """The vendored folder for a style id. Guess id.replace('.','__'), else scan manifests by id
    (an id can drop a hyphen the folder keeps, e.g. lemo.swissmotion ↔ lemo__swiss-motion)."""
    guess = catalog / style_id.replace(".", "__")
    if (guess / "manifest.json").is_file():
        return guess
    for mf in catalog.glob("*/manifest.json"):
        try:
            if json.loads(mf.read_text()).get("id") == style_id:
                return mf.parent
        except Exception:
            continue
    return None


def authored_catalog_dir(plan) -> str | None:
    """The materialized catalog root a model-authored plan renders from — pass it as
    `build_from_plan(..., catalog_dir=authored_catalog_dir(plan))`. None for a reference/offline plan
    (which replays the vendored catalog). The integration seam: build()/the web worker reads this to
    point the renderer at the authored tree instead of the vendored demo."""
    for a in (getattr(plan, "assets", None) or []):
        if a.get("path") == "authored/catalog_root" and a.get("dir"):
            return a["dir"]
    return None


# Authoring a full film (fresh film.js + its data) is a big generation — well past the shared seam's
# 120s plain-text default. Give the author call a generous ceiling (env-overridable).
_AUTHOR_TIMEOUT = int(os.environ.get("EDIT_STUDIO_AUTHOR_TIMEOUT", "900"))


def _model_caller():
    """Return a prompt->text callable for model authoring, or None to use the deterministic baseline.

    Prefers the Anthropic API when ANTHROPIC_API_KEY is set, so the app is fully self-contained with a
    key (the author prompt is one self-contained string -> one Messages API call). Falls back to a local
    `claude` CLI seam if one happens to be on PATH, else None. None is fine: the engine renders the
    reference baseline, so a Build always produces a video with or without a key."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        try:
            import anthropic
            client = anthropic.Anthropic(api_key=key)
            model = os.environ.get("EDIT_STUDIO_AUTHOR_MODEL", "claude-sonnet-4-5")

            def _call(prompt):
                msg = client.messages.create(
                    model=model, max_tokens=16000,
                    messages=[{"role": "user", "content": prompt}],
                )
                return "".join(b.text for b in msg.content if getattr(b, "type", None) == "text")

            return _call
        except Exception:
            pass  # any import/client problem -> try the CLI seam, else baseline
    try:
        src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # product/src
        import sys
        if os.path.join(src, "common") not in sys.path:
            sys.path.insert(0, os.path.join(src, "common"))
        import claude  # common/claude.py
        if not claude.available():
            return None
        return lambda prompt: claude.run(prompt, timeout=_AUTHOR_TIMEOUT)
    except Exception:
        return None


def _default_author(inp: ComposerInput, decisions: dict, seed: str) -> Authored:
    """Pick the author: MODEL (fresh brief-specific code) when a `claude` seam is configured, else the
    deterministic reference baseline. A model hiccup falls back to reference (routed to the Error Log,
    never silent) so a Build always renders something. inline-footage stays on the reference frame-store
    mapping (its 'fresh authoring' is an EDL over W8's store, already deterministic — model EDL is v2)."""
    if _shape(inp) == "inline-footage":
        return _reference_author(inp, decisions, seed)
    caller = _model_caller()
    if caller is None:
        return _reference_author(inp, decisions, seed)
    try:
        return _model_author(inp, decisions, seed, caller=caller)
    except Exception as e:  # noqa: BLE001 — degrade to reference, but record WHY
        try:
            import obs  # product/src/common/obs.py (avoid the `common` namespace shadow)
            obs.capture("edit_studio", f"_model_author fell back to reference: {type(e).__name__}: {e}",
                        location="edit_studio.engine.composer._default_author", account=inp.account)
        except Exception:
            pass
        return _reference_author(inp, decisions, seed)


def _model_author(inp: ComposerInput, decisions: dict, seed: str, *, caller=None,
                  prompt_builder=None) -> Authored:
    """THE model call: author FRESH render code for the USER's brief in the chosen style's shape.

    Reads the style grammar (STYLE.md) + the vendored render modules (as the examples to author
    against) + the normalized brief, prompts the shared `claude -p` seam, and parses a strict-JSON
    reply of {files, duration, fps, timing, glyphs}. The authored files overwrite a COPY of the
    vendored render tree under a seed-keyed dir, so the renderer plays the user's code, not the demo.

    Determinism: the authored tree is PINNED by seed. A second call with the same seed replays the
    cached author (no model call) — same brief+style+decisions ⇒ same seed ⇒ identical bytes.
    Regenerate = new decisions ⇒ new seed ⇒ re-author."""
    caller = caller or _model_caller()
    if caller is None:
        raise ComposeError("_model_author: no `claude` seam configured")
    catalog = _catalog_root()
    folder = _style_folder(inp.manifest["id"], catalog)
    if folder is None or not (folder / "render").is_dir():
        raise ComposeError(f"_model_author: vendored render tree not found for {inp.manifest['id']}")

    tag = seed.split(":")[-1]
    dest = pathlib.Path(_AUTHORED_ROOT) / tag
    cache = dest / "_authored.json"
    if cache.is_file():                       # determinism: replay the pinned author
        return _authored_from_cache(cache)

    ref_files = _read_reference(folder / "render")
    prompt = (prompt_builder or _build_author_prompt)(inp, decisions, ref_files)
    raw = (caller(prompt) or "").strip()
    data = _parse_author_json(raw)

    # Materialize: copy the vendored style folder, overwrite the authored files.
    style_dest = dest / folder.name
    if style_dest.exists():
        shutil.rmtree(style_dest)
    (dest).mkdir(parents=True, exist_ok=True)
    shutil.copytree(folder, style_dest)
    # The style's render/ references shared siblings by relative path — fonts live once in
    # `styles/_shared/fonts/` (fonts.css → `../../../_shared/fonts/*.ttf`). Mirror `_shared` into the
    # authored catalog (symlink; copy if the FS refuses) so those paths resolve at render time.
    shared = catalog / "_shared"
    if shared.is_dir() and not (dest / "_shared").exists():
        try:
            (dest / "_shared").symlink_to(shared, target_is_directory=True)
        except OSError:
            shutil.copytree(shared, dest / "_shared")
    authored_code: list[dict] = []
    for relpath, content in (data.get("files") or {}).items():
        rp = str(relpath).lstrip("/")
        if not rp.startswith("render/") or ".." in rp.split("/"):
            raise ComposeError(f"_model_author: refused authored path outside render/: {relpath!r}")
        fp = style_dest / rp
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(str(content), encoding="utf-8")
        authored_code.append({"path": rp, "sha": hashlib.sha256(str(content).encode()).hexdigest()[:12]})
    if not authored_code:
        raise ComposeError("_model_author: model returned no files to author")

    a = Authored(
        authored_code=authored_code,
        duration=float(data.get("duration") or decisions.get("duration", 20.0)),
        fps=int(data.get("fps") or decisions.get("fps", 24)),
        assets=[{"path": "authored/catalog_root", "sha": tag, "dir": str(dest)}],
        timing={k: data["timing"][k] for k in ("score", "score_bpm", "dur", "words_rel")
                if isinstance(data.get("timing"), dict) and data["timing"].get(k) is not None},
        footage=None,
        glyphs=data.get("glyphs"),
    )
    _cache_authored(cache, a)
    return a


def _read_reference(render_dir: pathlib.Path) -> list[tuple[str, str]]:
    """The vendored render/ text modules (js/html/json/css), as (render/<rel>, contents) — the
    examples the model authors against. Skips binaries (fonts, images) and oversized data."""
    out = []
    for fp in sorted(render_dir.rglob("*")):
        if not fp.is_file() or fp.suffix.lower() not in _REF_TEXT_EXT:
            continue
        if fp.stat().st_size > 80_000:        # skip a giant data blob — the grammar + a sample suffice
            continue
        out.append(("render/" + fp.relative_to(render_dir).as_posix(),
                    fp.read_text(encoding="utf-8", errors="replace")))
    return out


def _brief_text(inp: ComposerInput) -> str:
    """The USER's material the film must be about, as readable text for the model: a brief BUNDLE
    (kind=="brief") flattened (script beats + uploaded transcripts/OCR/links + carousel + notes), a
    legacy single normalized resource by its text key, else the raw prompt."""
    r = inp.normalized_resource or {}
    if r.get("kind") == "brief":
        return _flatten_brief(r) or inp.prompt
    for k in ("beats", "script_beats", "transcript", "summary", "text", "scraped_text"):
        v = r.get(k)
        if v:
            return v if isinstance(v, str) else json.dumps(v, indent=1)
    return inp.prompt


def _flatten_brief(b: dict) -> str:
    """Flatten a brief bundle (web/_normalize_brief) into the brief text the author reads: the
    script beats, each uploaded part (link/video transcript/screenshot OCR), carousel slides, and the
    director's notes — verbatim, lightly capped so one oversized part can't swamp the prompt."""
    out: list[str] = []
    script = b.get("script") or {}
    if script.get("beats"):
        out.append("SCRIPT BEATS:\n" + "\n".join(
            f"{i + 1}. {bt.get('text', '')}" for i, bt in enumerate(script["beats"])))
    for p in (b.get("parts") or []):
        k = p.get("kind")
        if k == "link" and (p.get("text") or p.get("title")):
            out.append(f"LINK {p.get('url', '')} — {p.get('title', '')}:\n{(p.get('text') or '')[:2000]}")
        elif k == "video" and p.get("text"):
            out.append("VIDEO TRANSCRIPT:\n" + p["text"][:3000])
        elif k == "screenshots":
            txt = "\n".join(pg.get("text", "") for pg in (p.get("pages") or []) if pg.get("text"))
            if txt:
                out.append("SCREENSHOT TEXT (OCR):\n" + txt[:2000])
    car = b.get("carousel") or {}
    if car.get("slides"):
        lines = []
        for i, s in enumerate(car["slides"]):
            lines.append(f"Slide {i + 1}: {s.get('text', '')}")
            part = s.get("part") or {}
            if part.get("text"):
                lines.append(f"  (image text: {part['text'][:300]})")
        out.append("CAROUSEL SLIDES:\n" + "\n".join(lines))
    if b.get("comments"):
        out.append("DIRECTOR NOTES:\n" + str(b["comments"]))
    return "\n\n".join(out)


def _read_prompt_md() -> str:
    p = pathlib.Path(__file__).resolve().parent / "AUTHORING_PROMPT.md"
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def _read_motion_grammar() -> str:
    """The shared motion method + QA loop (styles/_shared/MOTION.md). Loaded ONCE and injected into
    every author prompt, so EVERY compose() authors motion against it — not per-style, not optional.
    Guarded: a missing file degrades to no motion block (author proceeds on the style grammar alone)."""
    try:
        p = _catalog_root() / "_shared" / "MOTION.md"
        return p.read_text(encoding="utf-8") if p.is_file() else ""
    except Exception:  # pragma: no cover - never let a read error fail authoring
        return ""


def _build_author_prompt(inp: ComposerInput, decisions: dict, ref_files: list[tuple[str, str]]) -> str:
    """AUTHORING_PROMPT.md (the live prompt) + the per-piece context block the model authors from."""
    native = (inp.manifest.get("aspect") or {}).get("native", "16:9") if inp.manifest else "16:9"
    refs = "\n\n".join(f"### FILE: {p}\n```\n{c}\n```" for p, c in ref_files)
    ctx = f"""## THIS PIECE — author fresh render code for THIS brief

- shape: {_shape(inp)}
- content_type: {inp.content_type}
- target_aspect: {inp.target_aspect or native}
- captions_enabled: {inp.captions_enabled}
- decisions (FIXED — folded into the seed; honour them, do not re-roll): {json.dumps(decisions, sort_keys=True)}

### THE BRIEF — the user's material. The film MUST be about THIS, not the reference demo:
{_brief_text(inp)}

### STYLE GRAMMAR (STYLE.md — author AGAINST it, do not restate it):
{inp.style_spec}

### MOTION & CONTINUITY (the shared method — author ALL motion against it; §5 of the grammar above
### is only this style's material delta). Classify each mover into an archetype, drive its controls
### from the primitive basis with parameters set by physical scale, layer secondary motion, then
### run the QA loop (watch the clip, walk the failure catalogue, fix, re-render) before you finish:
{inp.motion_grammar or _read_motion_grammar()}

### REFERENCE render/ MODULES (the demo film). Keep the shared engine/harness; replace the
### film/subject + data so the output is about the brief above, not this demo:
{refs}

Now reply with the strict JSON object from the Output contract — one object, nothing else."""
    head = ""
    if _load_principles is not None:
        try:
            head = _load_principles(inp.account)
        except Exception:
            head = ""
    pre = f"{head}\n\n---\n\n" if head else ""
    return pre + _read_prompt_md() + "\n\n---\n\n" + ctx


def _parse_author_json(raw: str) -> dict:
    """Parse the model's strict-JSON reply. Tolerates a ```json fence and surrounding prose."""
    s = raw.strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.lower().startswith("json"):
            s = s[4:]
    i, j = s.find("{"), s.rfind("}")
    if i != -1 and j > i:
        s = s[i:j + 1]
    data = json.loads(s)
    if not isinstance(data, dict) or not data.get("files"):
        raise ValueError("author reply missing a non-empty 'files' object")
    return data


def _cache_authored(cache: pathlib.Path, a: Authored) -> None:
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({
        "authored_code": a.authored_code, "duration": a.duration, "fps": a.fps,
        "assets": a.assets, "timing": a.timing, "glyphs": a.glyphs,
    }, indent=1))


def _authored_from_cache(cache: pathlib.Path) -> Authored:
    d = json.loads(cache.read_text())
    return Authored(authored_code=d["authored_code"], duration=d["duration"], fps=d["fps"],
                    assets=d.get("assets", []), timing=d.get("timing", {}), footage=None,
                    glyphs=d.get("glyphs"))


def _self_check() -> None:
    # The offline gate is HERMETIC: force no model caller for its duration so the default author
    # (and build()→compose) use the deterministic reference baseline whether or not a `claude` binary
    # is installed here. _check_model_author drives _model_author with an explicit fake caller, so the
    # model-author plumbing is still proven. The env-gated real proof restores the real caller after.
    #
    # NB `python -m edit_studio.engine.composer` runs this file as `__main__`, but build.py imports a
    # SEPARATE `edit_studio.engine.composer` instance — patch BOTH module dicts or build()→compose would
    # reach the real `claude` seam through the unpatched copy.
    import importlib
    targets = [globals()]
    canon = importlib.import_module("edit_studio.engine.composer")
    if canon.__dict__ is not globals():
        targets.append(canon.__dict__)
    saved = [(d, d.get("_model_caller")) for d in targets]
    for d in targets:
        d["_model_caller"] = (lambda: None)
    try:
        _self_check_body()
    finally:
        for d, fn in saved:
            d["_model_caller"] = fn


def _self_check_body() -> None:
    # arbitrate: a user pin overrides the base in its span; base fills the rest; result is a
    # disjoint, gap-free cover of [0, dur].
    cands = [
        CandidateSegment(0.0, 10.0, "lemo.swissmotion", "base"),
        CandidateSegment(3.0, 6.0, "lemo.blueprint", "user_pin"),
    ]
    out = arbitrate(cands, 10.0)
    # cover is total and disjoint
    assert out[0].t0 == 0.0 and out[-1].t1 == 10.0
    for a, b in zip(out, out[1:]):
        assert abs(a.t1 - b.t0) < 1e-9, ("gap/overlap", a, b)
    # the pin owns 3..6, base owns the ends
    pin = [c for c in out if c.style_id == "lemo.blueprint"]
    assert len(pin) == 1 and pin[0].t0 == 3.0 and pin[0].t1 == 6.0, out
    assert all(c.style_id == "lemo.swissmotion" for c in out if c.style_id != "lemo.blueprint")

    # recommender beats base but loses to a user pin on the overlap.
    cands2 = [
        CandidateSegment(0.0, 10.0, "A", "base"),
        CandidateSegment(0.0, 8.0, "B", "recommender"),
        CandidateSegment(2.0, 4.0, "C", "user_pin"),
    ]
    o2 = arbitrate(cands2, 10.0)
    def owner(t):  # style covering instant t
        return next(c.style_id for c in o2 if c.t0 <= t < c.t1)
    assert owner(1.0) == "B" and owner(3.0) == "C" and owner(5.0) == "B" and owner(9.0) == "A", o2

    # no base ⇒ gaps are left (arbitrate never invents a style).
    o3 = arbitrate([CandidateSegment(2.0, 4.0, "X", "user_pin")], 10.0)
    covered = sum(c.t1 - c.t0 for c in o3)
    assert abs(covered - 2.0) < 1e-9, ("no base ⇒ only the pin's 2s is covered", o3)

    # snapshot_seed is stable + sensitive: same inputs ⇒ same seed; a changed decision ⇒ different.
    inp = ComposerInput(style_spec="…", reference_code=[{"path": "film.js", "sha": "aa"}],
                        prompt="explain compound interest", captions_enabled=True)
    s1 = snapshot_seed(inp, {"palette": "signal-red", "beats": 8})
    s2 = snapshot_seed(inp, {"palette": "signal-red", "beats": 8})
    s3 = snapshot_seed(inp, {"palette": "signal-red", "beats": 9})
    assert s1 == s2 and s1 != s3 and s1.startswith("edit:"), (s1, s2, s3)
    # captions toggle is part of the seed (a captions-off piece is a different authored plan).
    inp_off = ComposerInput(style_spec="…", reference_code=inp.reference_code,
                            prompt=inp.prompt, captions_enabled=False)
    assert snapshot_seed(inp_off, {"palette": "signal-red", "beats": 8}) != s1

    _check_compose()
    print("edit_studio.engine.composer self-check: OK")


# --------------------------------------------------------------------------- compose() self-check
def _swiss_manifest() -> dict:
    return {
        "id": "lemo.swissmotion",
        "source": {"commit": "9eb7739", "path": "styles/swiss-motion/demo"},
        "engine": {"stack": ["canvas2d", "ffmpeg"], "audio": "none (picture-only vendor)",
                   "runtime": ["node>=20", "ffmpeg>=7", "chromium-headless-shell"]},
        "aspect": {"native": "16:9", "target": ["9:16", "4:5"]},
        "captions": {"safe_zones_9x16": "central 84% height; caption band y~1500..1720"},
    }


def _swiss_input() -> ComposerInput:
    ref = [{"path": "render/film.js", "sha": "f1"},
           {"path": "render/score.json", "sha": "s1", "bpm": 120},
           {"path": "render/voices/dur.json", "sha": "d1"},
           {"path": "render/voices/words_rel.json", "sha": "w1"}]
    return ComposerInput(style_spec="swiss grammar…", reference_code=ref,
                         prompt="Explain why compound interest beats saving.",
                         manifest=_swiss_manifest(), target_aspect="9:16", account="shetalkswork")


def _check_compose() -> None:
    from edit_studio.engine.edit_plan import validate_plan as _vp

    # 1. a modular brief → a VALID plan: identity from the manifest, timing present (score+bpm),
    #    seed == snapshot_seed, and a second compose with the same decisions is byte-identical.
    inp = _swiss_input()
    dec = {"duration": 28.0}
    plan = compose(inp, dec)
    assert _vp(plan.to_dict()) == [], _vp(plan.to_dict())
    assert plan.style_id == "lemo.swissmotion" and plan.shape == "modular-canvas2d"
    assert plan.source_ref == "9eb7739:styles/swiss-motion/demo"
    assert plan.timing.score and plan.timing.score_bpm == 120.0, "present-or-absent timing must quantize"
    assert plan.target_aspect == "9:16" and plan.seed == snapshot_seed(inp, dec)
    assert compose(inp, dec).to_dict() == plan.to_dict(), "same inputs ⇒ byte-identical re-author"

    # no manifest ⇒ refused (can't assemble a plan without the style identity).
    try:
        compose(ComposerInput(style_spec="…", reference_code=[{"path": "x", "sha": "y"}], prompt="p"), {})
        assert False, "compose without a manifest must refuse"
    except ComposeError:
        pass

    # 2. HYBRID: candidate segments → arbitrate() → ONE disjoint timeline carried in the plan; the
    #    user pin owns its span over the base; the plan still validates.
    hdec = {"duration": 10.0, "hybrid": [
        {"t0": 0.0, "t1": 10.0, "style_id": "lemo.swissmotion", "source": "base"},
        {"t0": 3.0, "t1": 6.0, "style_id": "lemo.blueprint", "source": "user_pin"},
    ]}
    hp = compose(inp, hdec)
    assert _vp(hp.to_dict()) == [], _vp(hp.to_dict())
    assert hp.style_id == "hybrid:lemo.blueprint+lemo.swissmotion", hp.style_id
    tl = next(a for a in hp.assets if a["path"] == "hybrid/timeline.json")["segments"]
    assert sum(s["t1"] - s["t0"] for s in tl) == 10.0, ("gap-free cover", tl)
    assert any(s["style_id"] == "lemo.blueprint" and s["t0"] == 3.0 and s["t1"] == 6.0 for s in tl), tl
    assert all(s["style_id"] == "lemo.swissmotion" for s in tl if s["style_id"] != "lemo.blueprint")

    # 3. inline-footage: author maps W8's normalized_resource → the canonical Footage block incl. the
    #    provenance ledger (the shippable gate, contract §3).
    fman = {"id": "lemo.telestrator", "source": {"commit": "9eb7739", "path": "styles/telestrator/demo"},
            "engine": {"stack": ["canvas2d", "ffmpeg", "yt-dlp"], "audio": "none", "runtime": ["node>=20"]},
            "aspect": {"native": "16:9"}, "captions": {"safe_zones_9x16": "HUD central 84%"}}
    res = {"frame_store_ref": "cas://frames/sha256-0ac1", "prep_chain": "hqdn3d,scale=1920:1080:flags=lanczos",
           "frames_manifest": {"play1": {"frame_count": 540, "fps_src": 25, "src_w": 1280, "src_h": 720}},
           "fps_src": {"play1": 25}, "sources": "render/SOURCES.jsonl"}
    finp = ComposerInput(style_spec="telestrator grammar…", reference_code=[{"path": "render/index.html", "sha": "h1"}],
                         prompt="Break down the winning goal.", manifest=fman, normalized_resource=res)
    fp = compose(finp, {"duration": 22.0})
    assert _vp(fp.to_dict()) == [], _vp(fp.to_dict())
    assert fp.shape == "inline-footage" and fp.footage is not None
    assert fp.footage.sources == "render/SOURCES.jsonl", "provenance ledger is the shippable gate"
    assert fp.footage.segments and fp.footage.segments[0].mode == "cut"
    # baseline (no tidy): ONE cut covers the whole 540-frame clip.
    assert len(fp.footage.segments) == 1 and fp.footage.segments[0].f1 == 539, fp.footage.segments

    # 3b. D12 — a cut-list tool artifact (the tidy rail) rides the resource read BY TYPE: the kept
    #     spans drop a silent middle, so the rendered timeline is OBSERVABLY shorter than the baseline.
    #     clip is 540f @ 25fps = 21.6s; tidy keeps [0,5] and [10,21.6], dropping the 5s of silence.
    tidy_res = dict(res, artifacts=[{"type": "cut-list", "ref": "cas://tool/cut-list/sha256-aa",
        "data": {"segments": [{"t0": 0.0, "t1": 5.0, "keep": True},
                              {"t0": 5.0, "t1": 10.0, "keep": False},
                              {"t0": 10.0, "t1": 21.6, "keep": True}]}}])
    tinp = ComposerInput(style_spec="…", reference_code=[{"path": "render/index.html", "sha": "h1"}],
                         prompt="tidy me", manifest=fman, normalized_resource=tidy_res)
    tp = compose(tinp, {"duration": 22.0})
    assert _vp(tp.to_dict()) == [], _vp(tp.to_dict())
    kept_frames = sum(s.f1 - s.f0 for s in tp.footage.segments)
    base_frames = fp.footage.segments[0].f1 - fp.footage.segments[0].f0
    assert kept_frames < base_frames, ("tidy must drop frames vs the full-length baseline", kept_frames, base_frames)
    assert len(tp.footage.segments) == 2, ("two kept spans → two cut segments", tp.footage.segments)
    # the cut-list rides the plan's typed artifacts block too (read by type by downstream consumers).
    assert any(a["type"] == "cut-list" for a in tp.to_dict()["artifacts"]), "plan carries the artifact by type"

    # 3c. Phase 2 — caption-from-timing: a word-timings artifact on the resource rides the plan BY
    #     TYPE, decisions['captions'] flips the caption mode to from_timing, and the from_timing build
    #     keys a DIFFERENT seed than authored_in on the same input (so it never cache-hits it).
    wt_res = {"frame_store_ref": "cas://frames/sha256-spk", "prep_chain": "scale=1080:1920",
              "frames_manifest": {"clip": {"frame_count": 48, "fps_src": 24, "src_w": 1080, "src_h": 1920}},
              "fps_src": {"clip": 24}, "sources": "render/SOURCES.jsonl",
              "artifacts": [{"type": "word-timings", "ref": "cas://tool/word-timings/sha256-zz",
                             "data": {"words": [{"t0": 0.0, "t1": 0.4, "text": "hello"},
                                                {"t0": 0.4, "t1": 0.9, "text": "there"}]}}]}
    cinp = ComposerInput(style_spec="…", reference_code=[{"path": "render/index.html", "sha": "h1"}],
                         prompt="captions please", manifest=fman, normalized_resource=wt_res,
                         captions_enabled=True)
    authored = compose(cinp, {"duration": 2.0})                       # default = authored_in
    burned = compose(cinp, {"duration": 2.0, "captions": {"mode": "from_timing", "position": "center"}})
    assert authored.captions.mode == "authored_in" and burned.captions.mode == "from_timing", (
        authored.captions.mode, burned.captions.mode)
    assert burned.captions.position == "center", burned.captions.position
    assert any(a["type"] == "word-timings" for a in burned.to_dict()["artifacts"]), "plan carries word-timings by type"
    assert authored.seed != burned.seed, "from_timing must key a different seed than authored_in"
    # the word-timings artifact ref is folded into the seed: a different timing artifact → different seed.
    wt_res2 = dict(wt_res, artifacts=[dict(wt_res["artifacts"][0], ref="cas://tool/word-timings/sha256-OTHER")])
    cinp2 = ComposerInput(style_spec="…", reference_code=cinp.reference_code, prompt=cinp.prompt,
                          manifest=fman, normalized_resource=wt_res2, captions_enabled=True)
    assert compose(cinp2, {"duration": 2.0, "captions": {"mode": "from_timing"}}).seed != burned.seed, \
        "a different word-timings artifact must key a different seed"

    # 4. font-preload (decision 7): a thin author preloading only 'abc ' refuses a brief with other
    #    glyphs AT AUTHOR TIME — the composer is the first place a bad brief is caught.
    sman = {"id": "lemo.halftone", "source": {"commit": "x", "path": "styles/halftone/demo"},
            "engine": {"stack": ["canvas2d", "ffmpeg"]}, "aspect": {"native": "16:9"}, "captions": {}}
    sinp = ComposerInput(style_spec="…", reference_code=[{"path": "render/index.html", "sha": "h"}],
                         prompt="hello", manifest=sman, shape="inline-single-file")
    assert _vp(compose(sinp, {}).to_dict()) == [], "default passthrough declares the brief's glyphs covered"

    def _thin_author(i, d, s):
        return Authored(authored_code=[{"path": "render/index.html", "sha": "x"}], duration=5.0, glyphs="abc ")
    try:
        compose(sinp, {}, author=_thin_author)       # 'hello' ⊄ 'abc '
        assert False, "a brief outside the preloaded glyphs must be refused at author time"
    except ComposeError:
        pass

    # 5. the MODEL author path, STUBBED (deterministic — no real model, no chromium): a fake caller
    #    returns strict JSON, _model_author materializes a renderable tree embedding the USER's brief,
    #    the plan validates, and the seed caches the author (a repeat replays, no second model call).
    _check_model_author()

    # 6. build() wiring: full brief→plan→render runs against the REAL seam (compose no longer raises).
    #    Fakes stand in for chromium + Drive; the orchestration + a settled job are what's proven.
    _check_build_wiring(inp)


def _check_model_author() -> None:
    from edit_studio.engine.edit_plan import validate_plan as _vp

    inp = _swiss_input()                     # real swiss manifest id → resolves the vendored tree
    dec = {"duration": 18.0}
    seed = snapshot_seed(inp, dec)
    marker = "COMPOUND-INTEREST-BEATS-SAVING"     # a fingerprint of the user's brief in the authored code

    # A deterministic fake model: authors a fresh film.js (exporting exactly what main.js imports) +
    # a fresh lines.json, both carrying the brief marker. Proves the plumbing, not model quality.
    def _canned() -> str:
        film = ("// AUTHORED for the brief: " + inp.prompt + "\n"
                "// " + marker + "\n"
                "export const DUR = 18;\n"
                "export function setScore(){} export function setWords(){}\n"
                "export function setLines(){} export function measureNumeral(){}\n"
                "export function subs(){ return []; }\n"
                "export function buildEvents(){ return []; }\n"
                "export function renderFilm(g,t){ g.fillStyle='#111'; g.fillText('" + marker + "',80,120); }\n")
        return "```json\n" + json.dumps({
            "files": {"render/film.js": film,
                      "render/lines.json": json.dumps([{"lead": "RULE 1", "big": marker}])},
            "duration": 18.0, "fps": 24,
            "timing": {"score": "score.json", "score_bpm": 120.0,
                       "dur": "voices/dur.json", "words_rel": "voices/words_rel.json"},
            "glyphs": None,
        }) + "\n```"

    calls = {"n": 0}
    def fake_caller(prompt: str) -> str:
        calls["n"] += 1
        # the prompt must actually carry the brief + grammar + the reference modules to author against
        assert inp.prompt in prompt, "prompt must carry the brief"
        assert "STYLE GRAMMAR" in prompt and "REFERENCE render/ MODULES" in prompt, "prompt must carry grammar + refs"
        assert "renderFilm" in prompt, "prompt must include the reference film/main modules as examples"
        return _canned()

    # fresh dir for a hermetic run
    dest = pathlib.Path(_AUTHORED_ROOT) / seed.split(":")[-1]
    if dest.exists():
        shutil.rmtree(dest)

    a = _model_author(inp, dec, seed, caller=fake_caller)
    assert calls["n"] == 1, "one model call on a cold seed"
    assert any(f["path"] == "render/film.js" for f in a.authored_code), a.authored_code
    root = authored_catalog_dir(_assemble(inp, dec, seed, a))
    assert root and pathlib.Path(root).is_dir(), "a renderable catalog root must be materialized"
    # the shared siblings a style's render/ references by `../` (fonts live in styles/_shared) are
    # mirrored into the authored catalog, else the render 404s on them.
    assert (pathlib.Path(root) / "_shared").exists(), "styles/_shared must be mirrored into the authored catalog"
    # the materialized film embeds the USER's brief — NOT the vendored demo text.
    film = (pathlib.Path(root) / "lemo__swiss-motion" / "render" / "film.js").read_text()
    assert marker in film and "AUTHORED for the brief" in film, "authored film must embed the brief"
    assert "Five Rules for a Poster" not in film, "authored film must NOT be the reference demo"
    # the shared harness is kept byte-for-byte (only film.js + lines.json were authored).
    vend = _catalog_root() / "lemo__swiss-motion" / "render" / "main.js"
    assert (pathlib.Path(root) / "lemo__swiss-motion" / "render" / "main.js").read_text() == vend.read_text(), \
        "the shared engine (main.js) must be kept, not rewritten"

    # determinism: the SAME seed replays the cached author — no second model call, identical files.
    a2 = _model_author(inp, dec, seed, caller=fake_caller)
    assert calls["n"] == 1, "same seed must replay the cache, not re-call the model"
    assert [f["path"] for f in a2.authored_code] == [f["path"] for f in a.authored_code]
    assert [f["sha"] for f in a2.authored_code] == [f["sha"] for f in a.authored_code], "replay is byte-identical"

    # Regenerate = different decisions ⇒ different seed ⇒ a fresh author (a second model call).
    seed2 = snapshot_seed(inp, {"duration": 22.0})
    d2 = pathlib.Path(_AUTHORED_ROOT) / seed2.split(":")[-1]
    if d2.exists():
        shutil.rmtree(d2)
    assert seed2 != seed
    _model_author(inp, {"duration": 22.0}, seed2, caller=fake_caller)
    assert calls["n"] == 2, "a new seed must re-author"

    # compose() through the model author → a VALID plan carrying the authored catalog root + timing.
    plan = compose(inp, dec, author=lambda i, d, s: _model_author(i, d, s, caller=fake_caller))
    assert _vp(plan.to_dict()) == [], _vp(plan.to_dict())
    assert authored_catalog_dir(plan) == str(dest), "the plan carries the authored catalog root"
    assert plan.timing.score_bpm == 120.0 and plan.shape == "modular-canvas2d"
    assert plan.seed == seed and any(f["path"] == "render/film.js" for f in plan.authored_code)

    # brief-bundle routing: a kind=="brief" normalized_resource is TEXT input for a modular/inline
    # style, NOT footage — it must not mis-route to inline-footage, and its script/uploads flatten
    # into the brief the author reads (sibling contract: web/_normalize_brief).
    brief = {"kind": "brief",
             "script": {"kind": "script", "beats": [{"i": 0, "text": "Hook: two savers"},
                                                     {"i": 1, "text": "The curve bends"}]},
             "parts": [{"kind": "link", "url": "https://x", "title": "T", "text": "scraped body"},
                       {"kind": "video", "text": "a spoken transcript"}],
             "carousel": None, "comments": "keep it punchy"}
    binp = ComposerInput(style_spec="…", reference_code=[{"path": "r", "sha": "s"}], prompt="topic",
                         manifest=_swiss_manifest(), normalized_resource=brief)
    assert _shape(binp) == "modular-canvas2d", f"a brief must route modular, not footage: {_shape(binp)}"
    assert not _is_footage_resource(brief), "a brief bundle is not a footage resource"
    assert _is_footage_resource({"frame_store_ref": "cas://x"}), "a real frame store IS footage"
    bt = _brief_text(binp)
    assert "Hook: two savers" in bt and "scraped body" in bt and "a spoken transcript" in bt \
        and "keep it punchy" in bt, "brief text must flatten script beats + uploads + notes"

    # offline fallback: force NO model caller ⇒ _default_author uses the reference baseline (still
    # renders, and its plan carries no authored catalog root — it replays the vendored catalog). Patch
    # the module-global so this is deterministic whether or not a `claude` binary is installed here.
    g = globals()
    saved, g["_model_caller"] = g["_model_caller"], (lambda: None)
    try:
        off_dec = {"duration": 30.0}
        off = _default_author(inp, off_dec, snapshot_seed(inp, off_dec))
        off_plan = _assemble(inp, off_dec, snapshot_seed(inp, off_dec), off)
        assert off.authored_code and authored_catalog_dir(off_plan) is None, "reference plan replays the vendored catalog"
    finally:
        g["_model_caller"] = saved


def _check_build_wiring(inp: ComposerInput) -> None:
    import os
    import pathlib
    import tempfile

    from edit_studio import build as build_mod
    from edit_studio.engine import renderer as rmod
    from edit_studio.registry import store as store_mod, sync

    tmp = tempfile.mkdtemp()
    st = store_mod.open_store(account="acct_compose", db_path=os.path.join(tmp, "a", "edit_studio.db"))
    sync.sync_styles(st)

    def _fake_render(p, catalog, out):
        pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(out).write_bytes(b"MP4")
        return {"frames": 10, "dur": p.duration, "gpu": "none", "out": str(out)}

    orig_render, orig_host = rmod.render_plan, build_mod._host_mp4
    rmod.render_plan = _fake_render
    build_mod._host_mp4 = lambda path, *, account, slug: f"drive://{account}/{slug}.mp4"
    try:
        r = build_mod.build(st, inp, {"duration": 28.0})      # brief → compose → render → host
        assert r["cached"] is False and r["job"]["status"] == "done", r
        assert r["asset"]["drive_ref"].startswith("drive://") and r["job"]["plan_ref"].startswith("plan://"), r
    finally:
        rmod.render_plan, build_mod._host_mp4 = orig_render, orig_host
        st.close()


def _real_author_render_check() -> None:
    """Env-gated LIVE proof (EDIT_STUDIO_REAL_AUTHOR=1): a real script → the MODEL author writes fresh
    swiss film code → compose() → build_from_plan renders a real MP4 off the AUTHORED catalog. Asserts
    the authored film.js differs from the vendored reference and the output is a valid h264 MP4. Needs
    a `claude` binary + chromium + ffmpeg; kept out of the default self-check."""
    import os as _os
    import tempfile as _tf
    from edit_studio import build as build_mod
    from edit_studio.registry import store as store_mod, sync

    caller = _model_caller()
    assert caller is not None, "EDIT_STUDIO_REAL_AUTHOR needs a `claude` seam (common.claude.available())"
    catalog = _catalog_root()
    folder = _style_folder("lemo.swissmotion", catalog)
    manifest = json.loads((folder / "manifest.json").read_text())
    style_spec = (folder / "STYLE.md").read_text()
    script = _os.environ.get("EDIT_STUDIO_SCRIPT") or (
        "Compound interest beats saving. HOOK: a saver and an investor both put in 200 a month. "
        "BEAT 1: the saver's pile grows in a straight line. BEAT 2: the investor's curve bends upward "
        "as returns earn returns. BEAT 3: after 30 years the gap is enormous. PAYOFF: time, not amount, "
        "is the lever — start now.")
    inp = ComposerInput(style_spec=style_spec,
                        reference_code=[{"path": "render", "sha": (manifest.get("source") or {}).get("commit", "0")[:12]}],
                        prompt=script, content_type="reel", captions_enabled=True,
                        manifest=manifest, account="shetalkswork")
    dec = {"duration": float(_os.environ.get("EDIT_STUDIO_DUR", "18"))}

    print("REAL author: calling the model to author fresh swiss film code for the script…")
    plan = compose(inp, dec)                       # default author = _default_author → _model_author
    root = authored_catalog_dir(plan)
    assert root, "a model-authored plan must carry an authored catalog root"
    film_path = pathlib.Path(root) / folder.name / "render" / "film.js"
    authored = film_path.read_text()
    reference = (folder / "render" / "film.js").read_text()
    assert authored != reference, "the authored film must differ from the vendored reference"
    print(f"  authored {len(plan.authored_code)} file(s) → {root}")
    print(f"  film.js: {len(authored)} chars, differs from reference ({len(reference)} chars) ✓")

    tmp = _tf.mkdtemp()
    st = store_mod.open_store(account="acct_real_author", db_path=_os.path.join(tmp, "a", "edit_studio.db"))
    sync.sync_styles(st)
    fps = int(_os.environ.get("EDIT_STUDIO_FPS", "8"))
    plan.fps = fps
    try:
        r = build_mod.build_from_plan(st, plan, catalog_dir=root, host=False)
        out = r["asset"]["drive_ref"]
        print(f"  build_from_plan: cached={r['cached']} job={r['job']['status']} frames={r['report']['frames']} → {out}")
        from edit_studio.engine.render_live import ffprobe
        probe = ffprobe(out)
        print(f"  ffprobe: codec={probe['codec_name']} {probe['width']}x{probe['height']} dur={probe.get('duration')}s")
        assert probe["codec_name"] == "h264" and r["report"]["frames"] > 0
    finally:
        st.close()
    print("edit_studio.engine.composer REAL-author render check: OK")


if __name__ == "__main__":
    import os as _os
    _self_check()
    if _os.environ.get("EDIT_STUDIO_REAL_AUTHOR") == "1":
        _real_author_render_check()
