# _hs_engine — shared huashu canvas renderer (vendored once)

The MIT canvas-animation engine from **`alchaincyf/huashu-art-motion`** (commit
`a97c45018d46e950d56d61981138e08f4e092909`), vendored **once** and shared by every `hs__<slug>/`
style. Underscore-prefixed, so the style harness and `sync_styles` skip it — it is engine code, not a
catalog style, and nothing else in the catalog references it (only the `hs__` styles do, via
`<base href="../../_hs_engine/">` in their `render/index.html`).

## Why shared, not per-style
huashu is one engine driving ~50 looks (each look is a `scenes/NN_*.js` scene or an `examples/*.json`
explainer spec over the same `lib/`). Copying ~500KB of identical engine + 15MB of fonts into every
style folder would be 50× duplication. The shared dir is the dedup; a style folder still carries its
own `manifest.json` / `STYLE.md` / `PROVENANCE.md` / `ports/` / `thumbnail.jpg` / thin `render/`.

## Contents
- `lib/` — the engine: `util` (seeded `U.rng`/`U.hash`), `paint`/`brush`/`render`/`post` (impasto/
  broken-colour brushwork), `rig`/`rig_huashu`/`toon` (characters), `motion`/`camera`/`diagram`/`typo`/
  `chart`/`ui`/`collage`/`media`/`kit`/`medium`/`palettes`/`finish` (explainer grammar), and `fonts/`
  (SIL OFL 1.1 web fonts, with `OFL.txt` + `LICENSES.md`).
- `scenes/` — the art-style scenes (`NN_slug.js`, each registering `SCENES['NN_slug'] = {draw,init?}`),
  plus `index.js` (the scene loader).
- `engine.js` — the art-history film driver: reads `window.ERAS`, exposes `window.renderFrame(t)` /
  `window.prepare(t)` / `window.__ready` / `window.__total` / `window.__canvas`.
- `transitions.js` — the between-era transitions (used by multi-era films; single-scene hosts don't).
- `clip.js` — the explainer-grammar runtime: one `window.CLIP_SPEC` JSON → a timed clip, same
  `renderFrame`/`prepare`/`__ready`/`__total` contract (used by `hs__` explainer styles like
  3b1b / kurzgesagt / kinetic-type).
- `UPSTREAM_LICENSE` — huashu's MIT license.

## Determinism
Every frame is a pure function of `t`: seeded mulberry32 (`U.rng`) + `U.hash`, no `Math.random`,
`Date.now` or `performance.now` in the render path. `three.min.js` (WebGL, non-deterministic) was
**not** vendored — the ported looks are all pure canvas2d.

## Excluded (per the vendoring contract)
- All audio: upstream `scripts/koubo.py`, `scripts/audio/`, TTS/music/foley — picture-only always.
- Upstream demo artwork / showcase GIFs / reference films.
- `three.min.js` and the WebGL-only looks (raytrace, pixar).

## Not for edit
Shared across all `hs__` PRs. A later single-owner pass may subset the fonts and dedup against other
streams' `_shared/`; until then this is the hs-only vendor.
