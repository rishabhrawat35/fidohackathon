# Composer Agent Contract (W4)

The composer is the agent that turns a brief into a renderable **Edit Plan** (W3). It **authors
fresh deterministic render code** against a style's grammar + reference implementation — it does not
copy the reference and does not call a generic `render(script, seed)`. Its output is an
`edit_plan.EditPlan` that passes `edit_plan.validate_plan`; the renderer (W5) replays it.

Interface: [`composer.py`](composer.py) — `ComposerInput` (what it reads), `compose()` (the agent
seam), `arbitrate()` + `snapshot_seed()` (the deterministic parts, implemented + tested).

## What it reads (`ComposerInput`)

| field | source | present for |
|---|---|---|
| `style_spec` | the style's `STYLE.md` grammar | every shape |
| `motion_grammar` | `styles/_shared/MOTION.md` — the universal motion method + QA loop | every shape |
| `reference_code` | the vendored `render/` files (author *against*, not copy) | every shape |
| `prompt` | the user brief | every shape |
| `content_type` | reel / story / carousel / image | every shape |
| `captions_enabled` | the user-optional checkbox (default ON) | every shape |
| `target_aspect` | 9:16 / 4:5 → a **re-author**, not a resize | when retargeting |
| `normalized_resource` | **W8** output: frame store + provenance + timing | inline-footage only |

Modular + inline-single take **text_brief only** (contract §3 input matrix); they never see W8.
inline-footage additionally takes W8's normalized frame store, provenance ledger, and audio-timing.

## Motion & continuity — every shape, before sign-off

The composer authors motion against `styles/_shared/MOTION.md` (the `motion_grammar` input), not from
scratch: classify each mover into an archetype, drive its controls from the primitive basis with
parameters set by physical scale, layer secondary motion, and apply the style's §5 material delta.
The look comes from the style's engine; the **performance is the composer's job**, and the default
failure is linear/floaty motion. So the author pass is not done until the **QA loop** has run: render
a clip (or a frame-strip at `manifest.motion.step_fps`), **watch the motion**, walk the MOTION.md
failure catalogue, fix the worst, re-render — at least once — and record the pass in
`manifest.qa.motion_review`. Rich phenomena (crowds, wind, explosions, gaits, sci-fi/alien motion)
are derived from the basis or pulled on demand from `_shared/motion/recipes/`; the grammar is never
enumerated per subject.

## How it authors, per shape

The page/runtime contract it must expose is identical across shapes (`window.render(t)` / `READY` /
`DUR?` / `SUBS?`, 1920×1080, seeded; STYLE_ENGINE_CONTRACT.md §1). Only the authored material differs:

- **modular-webgl / modular-canvas2d** — author fresh film/subject modules + JSON data against the
  style's *shared* engine modules (e.g. blueprint: keep `draw.js`/`paper.js`/`sheet.js`, author
  `film.js`/`machine.js`; swiss: keep the timeline/`ease.js`, author the piece). Emit `authored_code`
  as the module files + data JSON. No `footage` block.
- **inline-single-file** — author the entire engine + timeline inline in ONE `index.html` (+ the
  style's `fonts.css`). `window.DUR` is absent → the plan's `duration` is authoritative. **Font
  preload is enforced at AUTHOR time** (decision 7): the composer validates that every family is
  preloaded against the built text and that runtime strings stay within the glyphs present — a bad
  brief fails here in W4, not at render in W5.
- **inline-footage** — do **not** author pixels; author **segments** over W8's frame store. Each
  segment is the canonical `{t, clip, f0, f1, mode}` (see below). Register the vector overlay via
  source-pixel tracking keyframes + the homography matrices. Captions come from the footage `.srt`.

## Emitting the canonical EDL

The plan carries **one canonical segment shape** even though authored files differ in name
(`film.json` vs `timeline.json`). **Resolved (decision 1):** the canonical `{t, clip, f0, f1, mode}`
EDL is a **superset wrapper** — the composer **translates** whatever file the style authored into it;
modular/inline styles carry `authored_code` and **no** segments (`footage` is `None`). `mode` ∈
`{cut, freeze, slowmo, split}`: `f0==f1` ⇒ freeze; `slowmo` carries fractional index + cross-blend
`alpha`; `split` carries the second range + the 960×1080 crop window.

Timing (`score` / `dur` / `words_rel`) is **present-or-absent, typed**: the plan declares which files
exist; the composer quantizes motion + captions to the grid when a `score` is present (BPM ⇒
BEAT/E8/E16/BAR), free-runs when absent. `score_bpm` is pulled up into the plan so W5 need not open
the file.

**Captions** are authored INTO the render and carried as `captions.enabled` (the user checkbox). v1
has **no external SUBS burn** (decision 2) — `window.SUBS` is still emitted (`subs_exported`) but W5
never composites it. When `captions_enabled` is False the composer records the style's query
`toggle` (default `?nosub`) and authors the captions-off path.

**Retarget 9:16 / 4:5 is a re-author** (contract §4): 1920×1080 is baked into module coords/masks
and footage crop windows. The composer re-authors honouring `manifest.captions.safe_zones_9x16`; W5
never runtime-resizes.

## Hybrid segmentation + the arbitration rule — DECIDED (2026-11-10)

For a hybrid edit (multiple styles over one piece), the composer places **candidate segments**
(`CandidateSegment`: `t0, t1, style_id, source, priority`) and `arbitrate()` resolves overlaps into
one **disjoint, gap-free** timeline. Precedence:

1. **source rank** — a **user pin** beats the **recommender** beats the **base** style;
2. within a source — higher `priority`, then earlier `t0`, then declaration order (stable).

The winner owns each instant; lower-precedence spans are trimmed/split around it. Gaps are filled by
the base style if one exists; with no base, `arbitrate()` leaves the gap (it never invents a style).

**Why this order (the three sources are three KINDS of signal, not competing intents):**
- **base** = the default canvas — "use this wherever nothing more specific applies." It is the floor
  (it also gap-fills), not a claim that competes on merit.
- **recommender** = refinement the user **opted into** ("let the agent improve it"). Its whole job in
  a hybrid is "this segment plays better in style X", so it MUST be able to override the default —
  otherwise a full-span base style makes it dead weight.
- **user pin** = a hard lock: an explicit style at an explicit span. Overriding an explicit user
  choice with an agent guess is the one clearly-wrong outcome, so a pin sits on top.

The tempting alternative — "an explicit user choice (base) beats agent inference (recommender)" —
fails because the base is not a *local* choice: it is the user picking a default for the whole piece.
A user who does not want the agent touching anything simply does not invoke the recommender (no
recommender candidates → base covers everything), so no opt-out mechanism is needed. Content-type
affinity and confidence weighting, if ever wanted, belong inside how the **recommender ranks its own
candidates** (the `priority` field), not in this cross-source order.

## Snapshotting decisions into plan + seed

Every agent-filled decision (palette, beat count, segment choices, …) folds into `snapshot_seed()`
→ a content hash over `(reference_code + prompt + content_type + captions_enabled + target_aspect +
resource + decisions)`. Same inputs + same decisions ⇒ same seed ⇒ identical re-author and
bit-stable re-render. The seed goes into the plan; **Regenerate** re-runs `compose()` (new
decisions, new seed); **Re-render** replays the pinned plan.

## Acceptance

`compose()` output is accepted iff `edit_plan.validate_plan(plan.to_dict()) == []`. For
inline-footage that includes the provenance ledger (`footage.sources`) — the shippable gate
(contract §3). The composer is the first place a bad brief is caught (font-preload for inline-single;
unclear-licence footage is refused upstream in W8).
