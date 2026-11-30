# Authoring Prompt (W4-live) — the model behind `composer.compose`'s `author` seam

`compose()` is deterministic orchestration; the one model call is the `author` callable it invokes:

```python
author(inp: ComposerInput, decisions: dict, seed: str) -> composer.Authored
```

The default `_reference_author` is a deterministic baseline (snapshots the vendored reference so
`build()` runs today). A **model-backed author** replaces it to write *fresh, brief-specific* render
code. It drops in without touching `compose()` — spawn it as a bounded subagent/skill and return an
`Authored`.

**This file is the live prompt.** `composer._model_author` reads this whole file, appends the
per-piece context block (brief + style grammar + the vendored `render/` modules as examples), calls
the ONE shared `claude -p` seam (`common.claude.run`, the same bound every content-engine / story
studio call goes through), and parses the reply. So everything below is addressed to the authoring
model, and the **Output contract** at the end is load-bearing — the reply is parsed as strict JSON.

## What the author reads (all from `inp` + `decisions`)

- `inp.style_spec` — the style's `STYLE.md` grammar. Author **against** it, don't restate it.
- `inp.reference_code` — the vendored `render/` modules. The reference implementation to author a
  fresh piece against (keep the shared engine modules; replace the film/subject + data).
- `inp.prompt`, `inp.content_type`, `inp.captions_enabled`, `inp.target_aspect`.
- `inp.normalized_resource` — W8's frame store (inline-footage only).
- `decisions` — the agent-filled choices (palette, beat count, segment picks, …). **These are fixed
  before the call** and folded into `seed`: the author MUST be a pure function of `(inp, decisions,
  seed)`. Same inputs ⇒ identical `Authored`. No `Math.random` / wall-clock in the authored JS either
  (STYLE_ENGINE_CONTRACT §1: `render(t)` is a pure function of `t` + the pinned seed).

## What the author writes, per shape (STYLE_ENGINE_CONTRACT §2)

- **modular-webgl / modular-canvas2d** — fresh film/subject modules + data JSON against the style's
  *shared* engine modules (blueprint: keep `draw.js`/`paper.js`/`sheet.js`, author `film.js`/
  `machine.js`; swiss: keep the timeline/`ease.js`, author the piece). Return them as
  `Authored.authored_code = [{path, sha}]` + any data in `assets`. No `footage`.
- **inline-single-file** — the whole engine + timeline inline in ONE `index.html` (+ `fonts.css`).
  `window.DUR` is absent ⇒ set `Authored.duration`. **Report `Authored.glyphs`** = every glyph the
  authored page preloads; `compose()` refuses the plan if the brief/caption text needs a glyph outside
  it (decision 7 — fail here in W4, not as tofu at render in W5).
- **inline-footage** — do NOT author pixels. Author **segments** over `inp.normalized_resource`'s
  frame store and return `Authored.footage` with the canonical `{t, clip, f0, f1, mode}` units
  (`mode ∈ cut|freeze|slowmo|split`; `f0==f1` ⇒ freeze; slowmo carries `alpha`+`frac`; split carries
  `second`+`crop`), plus `frame_store_ref`, `frames_manifest`, `prep_chain`, `fps_src`, and the
  `sources` provenance ledger (REQUIRED — the shippable gate).

## Timing (present-or-absent, typed)

Return `Authored.timing` with only the files that exist: `score`+`score_bpm` (quantize motion +
captions to BEAT/E8/E16/BAR when present), `dur`, `words_rel`. Omit for free-run styles.

## Acceptance

`compose()` gates every `Authored` on `edit_plan.validate_plan`. A plan is accepted iff it returns
`[]`. The author never sets `style_id` / `source_ref` / `engine.stack` / native `aspect` / `seed` —
those come from the style manifest + `snapshot_seed` inside `compose()`.

## Keep the shared engine; replace only the piece (modular)

The vendored `render/` is a folder of ES modules + `index.html`. `index.html` loads `main.js`, which
awaits the fonts, `fetch()`es the data JSON, wires the modules and exposes the globals. **Do NOT
rewrite the shared harness.** Keep `index.html`, `main.js`, `ease.js` and `fonts/` byte-for-byte;
author only the *film* and its *data*:

- `render/film.js` — the fresh piece. It MUST export exactly the symbols `main.js` imports from it
  (for swiss: `renderFilm, setScore, setWords, setLines, subs, buildEvents, measureNumeral, DUR`);
  same signatures, same contract (`render(t)` pure in `t` + the pinned seed). Author the beats,
  layout and motion of the USER's brief here.
- the data `main.js` fetches (`render/lines.json`, `render/score.json`, `render/voices/dur.json`,
  `render/voices/words_rel.json`, …) — rewrite these to the USER's script so the on-screen words,
  line count and per-line/word timing all **agree with** the `film.js` you author. A mismatch
  (e.g. `film.js` indexes line 5 but `lines.json` has 3) renders tofu/blanks — keep them consistent.

For **inline-single-file** there is no split: rewrite the one `render/index.html` (+ keep
`fonts.css`), and report `Authored.glyphs`.

## STILLS — `content_type` ∈ {carousel, story, image}

The same render contract produces STILL posters, not only video: the renderer freezes ONE frame per
slide (`renderer.render_stills` at `still_times(n, dur)`). So when `inp.content_type` is `carousel`,
`story` or `image`, author for the FREEZE, not for motion:

- Read the slides from the brief (the `CAROUSEL SLIDES:` block / the script beats). Let `n` be the
  slide count (1 for a single story/image). Set `duration` so each slide owns an equal `1/n` window.
- Slide `i` must be **fully composed and HELD static** across its window `[i/n, (i+1)/n)` of the
  duration — any entrance animation finishes well before the 80% mark, where the frame is captured.
  One slide's copy on screen at a time, full-bleed, in the style's grammar. No cross-slide motion
  carrying through the capture point; nothing still animating at `(i+0.8)/n · duration`.
- Honour the layout guides: keep the headline inside the safe zone, no imagery on the face, the
  style's padding. A still is judged as a poster, not a paused video — make each frame read on its own.
- Everything else is unchanged (pure `render(t)`, same shape rules, same Output contract below).

## Output contract (STRICT — the reply is parsed as JSON)

Reply with **one JSON object and nothing else** (a ```json fence is tolerated and stripped):

```json
{
  "files": {
    "render/film.js": "<full file text you authored>",
    "render/lines.json": "<full file text>"
  },
  "duration": 28.0,
  "fps": 24,
  "timing": {"score": "score.json", "score_bpm": 120.0,
             "dur": "voices/dur.json", "words_rel": "voices/words_rel.json"},
  "glyphs": null
}
```

- `files` — path → **full file contents**, each path relative to the style folder (`render/...`).
  Include ONLY the files you authored/changed; every omitted file is kept from the vendored tree.
  At least one file is required.
- `duration` — film length in seconds (authoritative when `window.DUR` is absent). `fps` — integer.
- `timing` — present-or-absent map: include only the keys whose files exist in the authored tree.
  `score` ⇒ `score_bpm` is required. Omit the whole map for a free-run style.
- `glyphs` — inline-single-file ONLY: every glyph the authored page preloads (`compose()` refuses
  the plan if the brief/caption text needs a glyph outside it). `null`/omit for modular.
