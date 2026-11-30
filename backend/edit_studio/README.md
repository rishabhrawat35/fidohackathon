# Edit Studio

Agent-driven editing over a catalog of distinct, self-contained **style capabilities**. A style
is a grammar + a reference implementation; the composer agent reads the grammar and authors fresh,
deterministic render code per piece.

**→ [`SYSTEM.md`](SYSTEM.md) is the single source of truth** (vision, architecture, cloud roadmap,
economics, learnings, doc index). Product decisions: [`PRODUCT_BRIEF.md`](PRODUCT_BRIEF.md).

## Layout

```
edit_studio/
  SYSTEM.md               # the hub: architecture + cloud roadmap + learnings + resource registry
  PRODUCT_BRIEF.md        # product decisions, chosen libraries, design dimensions
  styles/
    STYLE_CAPABILITY.md   # the standard: folder format, manifest schema, cross-style learnings
    harness.py            # onboard-a-style: validate a capability + build the registry (self-checked)
    sources.json          # every external resource (source libraries, licenses, status)
    _onboarding/          # vendoring tooling: setup.sh, vendor.py, render.sh, VENDORING.md, worklist
    _shared/fonts/        # OFL font pool, deduped across the catalog
    _template/            # copy this to onboard a new style
    <family>__<style>/    # one self-contained, pushable style per folder
```

## Why this shape

Each style folder is **distinct** (own id + grammar), **self-contained** (spec, render reference,
license, ports, thumbnail — all inside), and **end-to-end**, so `styles/` commits and reuses
anywhere with no outside state. The harness blocks anything half-made or un-licensed from landing.

Three fixes are baked into the standard from assessing the source libraries: IG caption/hook is
first-class, a 9:16 vertical port is mandatory, and a real license is required to be pushable.

## Use

```
python -m edit_studio.styles.harness selfcheck          # contract + example sanity
python -m edit_studio.styles.harness validate styles/<dir>
python -m edit_studio.styles.harness index              # content-type registry for the selector UI
```

## Catalog (live)

The styles page (`/edit`) groups the catalog by **parent repo** — each a collapsible section with a
count and a real rendered thumbnail per card:

- **Lemo (66)** — WebGL + canvas2d motion (e.g. `lemo__blueprint`, `lemo__swiss-motion`)
- **Huashu (50)** — art-history looks + explainer grammars (3Blue1Brown, Kurzgesagt, Vox, kinetic-type, …)
- **mg-styles (15)**
- **Bang Motion (6)** — GSAP-driven motion (note: GSAP is GreenSock-proprietary, not MIT; disclosed
  per-style in `PROVENANCE.md` — review GSAP's terms before commercial use)
- **Anatomy (2)**

Every style is end-to-end with a self-rendered thumbnail; the harness blocks anything half-made or
un-licensed from landing. Carousel/image (still) styles live in a separate catalog — see
[`carousel_studio`](../carousel_studio/README.md).

## Motion & continuity — the shared standard

[`styles/_shared/MOTION.md`](styles/_shared/MOTION.md) is the **4th cross-style standard** (alongside
each style's own grammar): the universal motion law every authored film must meet. It is two layers in
one doc — **Part A** the concrete laws (§0–§7: determinism as a pure function of `t`, one continuous
world, camera-as-unifier, transitions, living type, background, light, heuristics) that every style
cites via its `STYLE.md §5`, and **Part B** the derivation method (archetypes, primitive basis,
failure catalogue, recorded QA loop). A style layers its look on top; it must never contradict these
laws. Read it before authoring any `renderAt(t)` / timeline code.

## Vendor a style

```
. styles/_onboarding/setup.sh                                    # one-time: clone + deps + Chrome
python3 styles/_onboarding/vendor.py vendor --src "$LEMO_SRC" --slug <slug> --render
```
