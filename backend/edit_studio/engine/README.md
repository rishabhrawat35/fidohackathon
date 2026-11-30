# Edit Studio — engine

The editing engine: it turns a brief + a style capability into a renderable **Edit Plan** and
replays that plan to a video. Built against the locked
[`../styles/_onboarding/STYLE_ENGINE_CONTRACT.md`](../styles/_onboarding/STYLE_ENGINE_CONTRACT.md)
(THE spec). The one load-bearing fact: the page/runtime contract is **byte-identical across all four
style shapes**, so the renderer is written once; only the composer and a footage pre-stage branch on
shape.

```
resource ─┐
prompt ───┼─▶ (W8 normalize) ─▶ composer (W4) ─▶ EDIT PLAN (W3) ─▶ renderer (W5) ─▶ ffmpeg → host
style(s) ─┘    footage only       authors code      the snapshot      drives the page contract
```

## Files

| file | what | status |
|---|---|---|
| [`edit_plan.py`](edit_plan.py) | **W3** — the EDL: dataclasses + `validate_plan` + a worked modular example + a stub footage plan | done, self-checked |
| [`COMPOSER_CONTRACT.md`](COMPOSER_CONTRACT.md) | **W4** — the composer agent contract (reads / authors / emits / arbitrates / snapshots) | done |
| [`composer.py`](composer.py) | **W4** — `ComposerInput`, `compose()` (seed → `author` seam → arbitrate → assemble → gate), `arbitrate()` + `snapshot_seed()`, and the default `_reference_author` baseline; model-backed author spec in [`AUTHORING_PROMPT.md`](AUTHORING_PROMPT.md) | seam wired end-to-end; build() runs; live model author drops into `author=` |
| [`renderer.py`](renderer.py) + [`render_live.py`](render_live.py) + [`_bridge.mjs`](_bridge.mjs) | **W5** — the headless driver: polls `READY`, picks `DUR ?? duration`, steps `render(t)`, branches GPU, honours captions. Unit-tested against the contract with a FakePage; live seams WIRED (headless Chrome via playwright-core + libx264) | driver + live render done (blueprint/swiss proven bit-stable); footage styles need W8 |

Run the self-checks (no chromium / GPU / ffmpeg needed — they prove the logic against the contract):

```
python -m edit_studio.engine.edit_plan
python -m edit_studio.engine.renderer
python -m edit_studio.engine.composer
```

## Resolved decisions applied

Captions = user-optional checkbox (default ON), authored-IN, no external SUBS burn in v1 · audio =
silent MP4 carrying timing only · GPU = swiftshader fallback OK for batch, Metal preferred · segment
= canonical `{t,clip,f0,f1,mode}` superset wrapper · frame-store = content-addressed, pinned by ref ·
font-preload enforced at author time · footage licence = record + honour, no hard-refuse on internal
use. (Full rationale in the contract §5 + COMPOSER_CONTRACT.md.)

## Decisions

**Hybrid arbitration ranking** (`composer.arbitrate`) — **DECIDED 2026-11-10**: `user pin >
recommender > base`. The three sources are three kinds of signal (default canvas / opted-in
refinement / hard lock), not competing intents; rationale in COMPOSER_CONTRACT.md §Hybrid. Content-
type affinity / confidence weighting, if ever wanted, live in how the recommender ranks its own
candidates (`priority`), not in this cross-source order.

## Registry-schema touchpoint (W6 / D1) — DECIDED 2026-11-10

**Locked: only the 4 engine-critical fields** — `styles.shape`, `styles.engine_stack` (the renderer's
branch inputs) and `edit_jobs.{plan_ref, seed}` (the EDL ref + cache key). **Everything else below is
W6's to design freely** — the full shape is a recommendation, not a constraint. Proposal (reference):

   - `styles(id, version, family, owner, visibility, content_types[], shape, engine_stack[],
     thumbnail, source_ref, provenance, spec_ref, code_ref, created_at)` — `shape` and `engine_stack`
     come straight from the manifest and are what the renderer branches on; `harness.py index` is the
     feed.
   - `edit_jobs(id, account, style_ids[], prompt, content_type, target_aspect, plan_ref, seed,
     status, created_at)` — one row per Build; `plan_ref` points at the stored EDL, `seed` is
     `snapshot_seed()`.
   - `edit_assets(id, job_id, account, kind, drive_ref, duration, aspect, created_at)` — the hosted
     outputs, private per account via `config.use_account`.
   - `edit_feedback(id, asset_id, account, rating, note, created_at)` — 👍/👎/report.
   - **Cache key** = `hash(resource + style@version + prompt + target)` → the `edit_jobs.seed`
     already computes this (it also folds `captions_enabled`), so a cache hit = an existing job with
     the same seed; Re-render replays its `plan_ref`.

   The touchpoint the engine actually needs locked: `styles.shape` + `styles.engine_stack` (renderer
   branch inputs) and `edit_jobs.{plan_ref, seed}` (the EDL + cache key). The rest is W6's to design.

## What's deferred (and why it's safe)

- A **live end-to-end render** is WIRED for modular + inline styles: `render_live.ChromiumPage`
  (headless Chrome via `_bridge.mjs` + playwright-core, system Chrome) + `render_live.ffmpeg_encode`
  (libx264). Proven bit-stable on a decoded-frame hash for blueprint (webgl2/Metal) and swiss-motion
  (canvas2d/CPU-raster) — run `EDIT_STUDIO_REAL_RENDER=1 python -m edit_studio.engine.renderer`. The
  FakePage path stays the default offline self-check. Footage styles are still deferred (need W8).
- **W8** (footage resource-normalization: licence gate + frame store + audio extract) is a separate
  workstream; the engine consumes its output (`ComposerInput.normalized_resource` + the plan's
  `footage` block) and the stub footage plan shows the exact shape it must produce.
