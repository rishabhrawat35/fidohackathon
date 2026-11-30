# `resource/` — W8: resource normalization + the footage frame store

The pre-composer stage (STYLE_ENGINE_CONTRACT.md §3). Turns any raw input into the normalized form
`engine/composer.py` reads (`ComposerInput.normalized_resource`), and produces the canonical,
deterministic footage frame store that inline-footage styles render against.

## 1. `normalize(resource)` — one entrypoint, dispatched on `kind`

```python
from edit_studio.resource.normalize import normalize
normalize({"kind": "video",       "path": "/clip.mp4"})          # → transcript + timecodes
normalize({"kind": "link",        "url": "https://…"})           # → scraped article text
normalize({"kind": "screenshots", "paths": ["a.png","b.png"]})   # → OCR per image
normalize({"kind": "script",      "text": "…"})                  # → parsed beats
normalize({"kind": "footage", "clips":[{"clip":"a","src":"…","license":"CC0"}], "out_dir": D})
```

| kind | reuses | output |
|---|---|---|
| `video` | `competitor_research.ai.transcribe` (local whisper.cpp) | `{text, segments:[{t0,t1,text}], srt_path, lang}` |
| `link` | trend_radar fetch convention (urllib + UA) + stdlib `HTMLParser` | `{url, title, text}` |
| `screenshots` | `tesseract` if installed (else `runtime_blocked` seam) | `{pages:[{path,text}]}` |
| `script` | stdlib | `{beats:[{i,text}]}` |
| `footage` | `framestore.build_frame_store` | the `Footage` dict (frame store + manifest + provenance) |

The heavy stages are injectable seams (`transcribe=`, `scrape=`, `ocr=`, `build_store=`) so the
self-check runs offline with fixtures. A tool that is merely not installed degrades to a
`runtime_blocked` **status** (never an exception), matching the transcribe/acquire pipelines it
reuses. A real **failure** (unknown kind, decode/fetch error) routes to the Error Log via
`common.obs` and raises `NormalizationError` — the caller (`build.py`) settles the job `failed`.

## 2. `framestore.build_frame_store(clips, out_dir)` — the canonical frame store

Any container/codec/resolution/fps → numbered 1920×1080 JPEGs `assets/<clip>/NNN.jpg` via ONE
**FIXED ffmpeg chain** (`framestore.PREP_CHAIN`):

```
hqdn3d deblock → scale=1920:1080:lanczos (1.5×) → unsharp → eq/colorbalance grade
```

plus a frames manifest `{clip:{frame_count, fps_src, src_w, src_h}}` and a `SOURCES.jsonl`
provenance ledger. **The chain + `fps_src` are part of determinism:** same raw bytes + same chain +
same `fps_src` ⇒ byte-identical frames, so `frame_store_ref` (a sha256 of the JPEG bytes) is stable
across re-runs. The chain is also load-bearing for overlay registration (tracking keyframes are in
source pixels) — do not tune it per clip; a change is a frame-store version bump.

**Licence policy (internal-use, decided 2026-11):** every source is recorded in `SOURCES.jsonl`; an
unclear licence is **WARN-logged and recorded, not refused** (`_REFUSE_UNCLEAR=False`). Flip that
flag to restore the contract's hard gate. The frame store returns:

```python
{"frame_store_ref", "frames_manifest", "prep_chain", "fps_src", "sources", "assets_dir"}
```

which maps straight onto `engine/edit_plan.Footage` (the composer adds `segments`/`tracking`).

## 3. End-to-end proof + why no vendored footage style is `verified` yet

`render_proof.py` builds a store from a sample clip, drops it next to the `_probe/` footage page
(the smallest page honoring the inline-footage contract — async `render(t)`, `new Image()+decode()`,
LRU, cut/freeze/slow-mo), and renders it through the **real** `engine/renderer` + `render_live`
twice, asserting the decoded-frame hash is identical:

```
EDIT_STUDIO_FOOTAGE_RENDER=1 EDIT_STUDIO_NODE_MODULES=<…/node_modules> \
  python -m edit_studio.resource.render_proof
# → 1920×1080 h264, window.DUR, decoded-frame sha256 IDENTICAL on re-render ✓
```

The five vendored inline-footage styles (`telestrator`, `visual-investigation`, `newsreel`,
`game-show`, `countdown`) stay **`vendored`, not `verified`**: they are picture-only vendors whose
`timeline.json`, stills, fonts and frame store are stripped at vendor time and NOT committed, so none
can render end to end until the composer (W4) re-authors its data against this frame store. The
store→renderer seam is proven via the probe (identical page contract). To verify one for real:
reconstruct its sources (its `SOURCES.jsonl` / `PROVENANCE.md`), run `build_frame_store` into its
`render/`, author its `timeline.json`, render, then flip the manifest.

## Self-checks (offline, registered for the gate)

```
python -m edit_studio.resource.normalize    # 5 kinds dispatch (fixtures) + failure captured
python -m edit_studio.resource.framestore    # fixed-chain determinism + licence-record (uses ffmpeg if present)
```
