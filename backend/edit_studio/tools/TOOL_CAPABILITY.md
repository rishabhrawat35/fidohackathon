# Tool capability contract (Developer ask 10)

A **processing tool** turns raw footage/audio into a **typed, reusable artifact** that many features
read *by type*, not by the tool that produced it. This is the second capability kind in Edit Studio,
beside styles. Where a style is "how a piece looks", a tool is "a fact extracted from the footage".

The unit of onboarding is **one tool = one folder** under `tools/`, with this fixed on-disk shape
(the harness, `tools/harness.py`, is the gate — mirror of `styles/harness.py`, NOT the style
validator, whose reel semantics a command-line tool can't satisfy).

## Folder shape

```
tools/<slug>/
  manifest.json      # the capability contract (below) — REQUIRED
  PROVENANCE.md      # where the upstream tool/algorithm came from + license — REQUIRED
  runner.py          # def run(input_path, params, *, ffmpeg_bin=None) -> dict  (the typed payload)
```

Models / binaries are **fetched and pinned, NEVER committed** (same rule as `styles/_shared/fonts`
and `.gitignore **/ai/models/`, `*.bin`). A tool whose binary/model is not installed on the box
degrades to `runtime_blocked` at run time — it never crashes a build.

## `manifest.json` — the capability contract

| field | meaning |
|-------|---------|
| `id` | stable id, e.g. `edit.silence_cut` |
| `version` | **immutable commit-hash pin** of the upstream source (a tag may ride alongside) |
| `source` | `{repo, commit, license, path}` — the upstream tool/algorithm |
| `provenance` | ref to `PROVENANCE.md` |
| `artifact_type` | ONE shared typed kind: `cut-list` \| `scenes` \| `word-timings` (artifacts.ARTIFACT_TYPES). NOT a consumer-private format. |
| `input_kinds` | `[footage]` / `[audio]` / `[video]` — matched against the resource kind by orchestration |
| `params_schema` | `{param: {type, default}}` — defaults, not hardcoded constants |
| `determinism` | `{seeded: bool, note}` |
| `runtime` | tokens the runner may use, richest-first, e.g. `["auto-editor", "ffmpeg"]` |
| `entrypoint` | `"<slug>:run"` — the vendored `runner.py:run` orchestration calls |
| `io` | `{input: <kind>, output: <artifact_type>}` — the typed input→output declaration |

### Rejections (harness.validate_tool)

- a missing required field → rejected, the field named as the reason;
- `artifact_type` not a shared typed kind, or `io.output` naming a specific downstream consumer →
  rejected ("shaped for a private consumer"). One live consumer today is fine.

### Runtime degrade (the live-on-this-box rule)

Each `runner.py` probes its `runtime` richest-first and uses the best available. For the Phase-1 tidy
tools the upstream (`auto-editor`, `PySceneDetect`) is an ffmpeg wrapper, so the runner uses the
pinned tool when installed and **falls back to ffmpeg** (always present — the frame store already
requires it) rather than going `runtime_blocked`. The word-timing tool (whisperX/stable-ts) has no
pure-ffmpeg equivalent, so it uses the existing whisper.cpp seam when present, else `runtime_blocked`.
