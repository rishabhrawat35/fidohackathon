# Edit Studio — product brief

The canonical product brief (decisions, chosen libraries, design dimensions) lives at the repo
root as **[`edit-studio-review.md`](../../../edit-studio-review.md)** — it is the single source of
truth and the input the osprd planner reads. This pointer keeps the two from drifting.

The checked PRD generated from it is at
[`asks-output/osprd-prd-2026-11-10-edit-studio.md`](../../../asks-output/osprd-prd-2026-11-10-edit-studio.md)
(8 developer asks + 6 product decisions).

Policy decisions taken 2026-11-10 (applied in `styles/STYLE_CAPABILITY.md` and `harness.py`):
- **License:** internal-use project, not for sale — no license is required; a source repo's license
  is recorded and honoured when it states one.
- **Visibility:** every editing style is **public by default**; a derived (influencer/agent/hybrid)
  style records its **recipe** in `manifest.lineage` (creator, constituent styles, prompt).
- **Thumbnails:** one image/screenshot per style; prefer one the source repo already ships.
- **Content types:** carousel + still-image families (from Carousel/Story Studios) are in v1.
- **Brand-safety rule + duration limits:** deferred (not needed now).
