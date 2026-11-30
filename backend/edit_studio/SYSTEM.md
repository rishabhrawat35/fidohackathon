# Edit Studio — the system (single source of truth)

Everything the Edit Studio system knows: the end-state vision, the architecture (how today's local
pieces become one cloud service), the contracts, the resources, the measured economics, the
operational learnings, and the roadmap. **Start here.** Every other doc is linked from §8.

Edit Studio is an **agent-driven editing layer**: a user brings raw resources (script, video, link,
screenshots) and a prompt; the composer agent reads one or more **style capabilities** (a grammar +
a reference implementation), authors fresh deterministic render code for that piece, renders it
headless → ffmpeg, verifies, and hosts the output privately per account. Product decisions and the
full feature set live in [`PRODUCT_BRIEF.md`](PRODUCT_BRIEF.md).

## 1. End state — one cloud system, functions people call

Someday this runs entirely in the cloud and every account calls the same functions over the same
shared catalog. The product's moving parts map to a small set of service functions:

| Function | Who | Cost | What it does |
|---|---|---|---|
| `onboard_style(repo, slug)` | system/admin | one-time | vendor a trusted library style into the catalog (see `_onboarding/`) |
| `list_styles(content_type)` | any account | cheap | query the registry; drives the content-type-first gallery |
| `plan_edit(resource, styles[], prompt, target)` | any account | cheap-ish | composer agent normalizes the resource and **authors an Edit Plan** |
| `render(plan)` | any account | **the Build** | run the authored plan headless → ffmpeg → verify → host |
| `feedback(output, rating, note)` | any account | cheap | 👍/👎/report; routes failures to Error Log; feeds the recommender |

Shared and public: functions, features, **styles** (incl. hybrid/influencer). Private per account:
resources, plans, jobs, outputs — enforced by `config.use_account()`.

**The catalog is the portable backbone.** `styles/` is a self-contained tree (styles + `_shared`
fonts + `_onboarding` tooling) with no outside state — so the same tree that lives in this repo today
becomes the read-only artifact mounted into cloud render workers tomorrow. Nothing built now is
thrown away; it is lifted.

## 2. Architecture (local today → cloud later)

```
  resource ─┐
  prompt ───┼─▶ normalize ─▶ composer agent ─▶ EDIT PLAN ─▶ renderer ─▶ verify ─▶ host (Drive/CDN)
  style(s) ─┘   (transcript, (reads grammar +   (authored    (headless   (gates)   (private/account)
                 scrape, OCR)  ref code, seeds)  program +    Chrome +
                                                 assets+seed)  ffmpeg)
```

- **Catalog** (`styles/`) — the vendored style capabilities. Today: committed here. Cloud: the same
  tree mounted read-only into workers; `harness.py index` is the registry source.
- **Onboarding harness** (`styles/_onboarding/`) — turns a trusted library style into a catalog
  folder. Today: `setup.sh` + `vendor.py` on a laptop. Cloud: `onboard_style()` on a build worker.
- **Composer agent** — reads a style's `STYLE.md` + `render/` + the resource + prompt; authors a
  deterministic render program (frame-by-frame on `t`, seeded). The authored program + resolved
  assets + seed = the **Edit Plan**, a re-runnable artifact (contract in `PRODUCT_BRIEF.md` §Design).
- **Renderer** — executes the plan on headless Chrome + ffmpeg. Deterministic by construction → a
  plan re-renders bit-stable. WebGL styles need a GPU worker (Metal locally; `LEMO_ANGLE=swiftshader`
  CPU fallback in a virtualised/CI/cloud GPU). Picture-only and audio tiers.
- **Verify gates** — style-conformance, caption readability, duration, brand-safe, hybrid-coherence.
- **Registry / cache** — styles(+versions), edit_jobs, edit_assets, edit_feedback; cache keyed on
  `hash(resource + style@version + prompt + target)` (data model in `PRODUCT_BRIEF.md` §Design).

### Cloud render substrate (the one thing that is new infra)
A render worker = a container with: headless Chrome + ffmpeg + the catalog tree + `_shared/fonts`
mounted + the upstream `core/render` toolkit. GPU workers for WebGL styles, CPU workers (swiftshader)
for the long tail. Determinism means render is a **pure function of the plan** → horizontally
scalable, cacheable, retry-safe. This is the only genuinely new build; everything above it already
exists as the catalog + harness.

## 3. Contracts (the keystones — define once, reuse everywhere)

1. **Style Capability format** — the on-disk contract for one style. Defined + enforced today:
   [`styles/STYLE_CAPABILITY.md`](styles/STYLE_CAPABILITY.md) + `styles/harness.py`.
2. **Style → Engine contract** — how a style exposes itself to the renderer (`window.render(t)`/
   `READY`/`DUR`), grounded in all 4 catalog shapes incl. footage:
   [`styles/_onboarding/STYLE_ENGINE_CONTRACT.md`](styles/_onboarding/STYLE_ENGINE_CONTRACT.md).
3. **Edit Plan (EDL)** — the authored artifact the agent emits and the renderer consumes. **Built:**
   [`engine/edit_plan.py`](engine/edit_plan.py) (schema + validator + self-check).
4. **Composer agent contract** — reads/segments/assigns/snapshots; hybrid arbitration
   `user_pin > recommender > base`. **Built:** [`engine/composer.py`](engine/composer.py) +
   [`engine/COMPOSER_CONTRACT.md`](engine/COMPOSER_CONTRACT.md).
5. **Registry data model** — styles/jobs/assets/feedback. Proposed in [`engine/README.md`](engine/README.md);
   the 4 **engine-critical fields are LOCKED** (`styles.shape`, `styles.engine_stack`,
   `edit_jobs.plan_ref`, `edit_jobs.seed`), the rest left open for the DB build (W6).
6. **Resource registry** — every external source that feeds the system:
   [`styles/sources.json`](styles/sources.json).

## 4. Resources that are part of the system

Machine-readable: [`styles/sources.json`](styles/sources.json). Summary:
- **Backbone:** Lemo-Opuscar (66 styles, MIT, SHA-pinned) · MG-Styles-15 (14, MIT).
- **Specialty:** Papermotion (1 premium aesthetic, MIT, Agent-Skill docs).
- **Phase 2:** pdoom-video (18, Three.js/GLSL, MIT, music-coupled).
- **Inspiration corpora** (not styles): awesome-opus5-5-videos, awesome-claude-5-5-videos → feed the
  custom-style builder + recommender.
- **Internal style families:** Carousel Studio (4:5) + Story Studio (image) folded in as style-families
  so Edit Studio is not video-only.
- **Shared assets:** `styles/_shared/fonts/` (OFL pool, deduped) · the upstream `core/render` toolkit.
- **Skipped (un-pushable):** ClaudeAnimationBase, PDoomVideo, opus-video-prompts.

## 5. Measured economics (this machine: node 26, ffmpeg 9, Metal)

One-time per repo/machine: clone 7.5s + `npm install --ignore-scripts` 1.5s + system Chrome 0s ≈ **10s**.
Per style: fonts ~2s (0s cached) · thumbnail render ~8s cold / **~20–50 ms/frame warm** · full silent
film `DUR×fps` frames ≈ **30–50s single-worker** · scaffold+validate <1s · **agent judgment ~5–10 min**
(grammar + 9:16 port + captions — the real recurring cost, decided in the brief as the harness's job).

Batch (66 Lemo): bottleneck is agent judgment, not CPU. Parallelize per-folder (zero shared state).
Order from [`_onboarding/catalog_analysis.json`](styles/_onboarding/catalog_analysis.json):
**26 modular-canvas2d (do first, fastest) · 32 modular-webgl · 3 inline-single-file · 5 inline-footage**
(footage styles need a real-footage input path — a different resource type). ~5–10 min × 64 remaining,
parallelized ~8-wide ≈ **half a day wall-clock**.

## 6. Operational learnings (hard-won; keep here so the batch doesn't relearn them)

- **External-code classifier** blocks `npm install`, the Playwright browser install, and every
  `node core/render/*`. Mitigations baked in: `npm install --ignore-scripts`, system Chrome via
  `PLAYWRIGHT_CHROME`, curl fonts directly. For the batch: a Bash allow-rule or a classifier-free mode.
- **Picture-only** is all we vendor: `core/render/video.mjs` only; never the TTS/Whisper/music stack.
- **WebGL** needs Metal (fast) locally; virtualised/CI/cloud GPUs drop the context → blank frames
  unless `LEMO_ANGLE=swiftshader` (software, ~6× slower). Bucket canvas2d vs WebGL up front.
- **Fonts aren't in git** — fetched from pinned google/fonts; deduped once into `_shared/fonts/`.
- **Self-containment is catalog-level** — a style references `../../_shared/fonts/`; `/core/` deps are
  copied into `render/_core/`. The whole `styles/` tree is portable, which is what the cloud needs.
- **Thumbnails are JPG** (`.gitignore` blocks `*.mp4`/`*.mov`); self-rendered from the source demo.
- **Structure varies**: modular (entry + modules), inline-single-file (all code in `index.html`),
  footage-based. `vendor.py` handles the first two; footage needs the resource-input path.
- Memory rules that bind this system: [[all-logic-in-repo]], [[account-binding-use-account-not-bootstrap]],
  [[error-log-system]], [[content-pipeline-checklist-rule]].

## 7. Status & roadmap

**Done:**
- Style Capability standard + validator · onboarding tooling (`_onboarding/`) · shared font pool.
- **82-style catalog** — 72 `verified`, 10 `vendored-only` (the 5 inline-footage awaiting W8,
  Papermotion awaiting its 9:16 port, and specialty cases). `harness index` = 82, 0 warnings.
  lemo-opuscar 66 (58✓) · mg-styles-15 15 (14✓) · papermotion 1.
- **The style→engine contract** (`styles/_onboarding/STYLE_ENGINE_CONTRACT.md`), grounded in all shapes.
- **The engine** (`engine/`): Edit Plan schema (`edit_plan.py`), composer + contract (`composer.py`,
  `COMPOSER_CONTRACT.md`), renderer skeleton (`renderer.py`), hybrid rule locked — all self-checked.
- **Registry schema** proposed; the 4 engine-critical fields locked (§3.5).

**Deferred by design / next:**
1. **Live render seam** — `renderer.render_plan` raises `NotImplementedError` at the chromium/ffmpeg
   seam, gated on the external-code render permission. The driver + every per-plan decision are
   complete and unit-tested with a fake page. Turning it on = the render permission + wiring.
2. **Registry DB (W6)** — build the tables around the 4 locked fields; reuse `use_account` + the
   candidate-first cost model.
3. **Footage input (W8)** — the resource-normalization frame store for the inline-footage styles
   (currently vendored-only).
4. **Selection UX + cart (W9)** · recommender · feedback loop · custom/hybrid builder.
5. **Lift to cloud** — the catalog tree + harness become `onboard_style`/`list_styles`/`plan_edit`/
   `render` over mounted workers (§1–2).

## 8. Doc index (all system knowledge, one place)

| Doc | What |
|---|---|
| **SYSTEM.md** (this) | vision, architecture, economics, learnings, roadmap — the hub |
| [`PRODUCT_BRIEF.md`](PRODUCT_BRIEF.md) | product decisions, chosen libraries, design dimensions, open questions |
| [`README.md`](README.md) | module quickstart |
| [`styles/STYLE_CAPABILITY.md`](styles/STYLE_CAPABILITY.md) | the style on-disk contract + manifest schema |
| [`styles/harness.py`](styles/harness.py) | validator + registry builder (self-checked) |
| [`styles/_onboarding/STYLE_ENGINE_CONTRACT.md`](styles/_onboarding/STYLE_ENGINE_CONTRACT.md) | how styles expose themselves to the engine (all shapes) |
| [`engine/README.md`](engine/README.md) | the engine overview + the registry-schema decision |
| [`engine/edit_plan.py`](engine/edit_plan.py) | the Edit Plan (EDL) schema + validator (self-checked) |
| [`engine/composer.py`](engine/composer.py) · [`engine/COMPOSER_CONTRACT.md`](engine/COMPOSER_CONTRACT.md) | the composer: authors a plan per shape; hybrid rule |
| [`engine/renderer.py`](engine/renderer.py) | the renderer skeleton (drives the page contract; live seam deferred) |
| [`styles/_onboarding/VENDORING.md`](styles/_onboarding/VENDORING.md) | the vendoring protocol + costs + gotchas |
| [`styles/_onboarding/catalog_analysis.json`](styles/_onboarding/catalog_analysis.json) | the 66-style batch worklist (bucketed) |
| [`styles/sources.json`](styles/sources.json) | every external resource + license + status |
