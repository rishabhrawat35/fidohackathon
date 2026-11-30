# node: edit_studio.tools.word_timing
"""Word-level speech timing runner → a `word-timings` typed artifact.

whisperX/stable-ts is the intended word-aligner, but it defaults to CUDA and is heavy (R-9), so on a
CPU/Apple-Silicon box it is often absent. Order of preference:
  1. `whisperx` CLI if installed (CPU-pinned) → true word-level timings;
  2. the existing whisper.cpp seam (competitor_research.ai.transcribe → SRT) → segment-level timings
     split into word slices (coarser, but a real timing artifact);
  3. neither installed → runtime_blocked (the toggle surfaces it as unavailable — never a crash).

Speaker labels (diarization) are out of scope for Phase 1 (PM ask 8): no speaker field is produced.

run(input_path, params, *, transcribe=None) -> {"status": "ok"|"runtime_blocked", ...}
"""
from __future__ import annotations

import os
import shutil

from edit_studio.resource import normalize as normalize_mod


def run(input_path: str, params: dict | None = None, *, ffmpeg_bin=None, transcribe=None) -> dict:
    params = params or {}
    # 1. whisperx CLI (CPU-pinned). We don't shell a heavy model in the self-check; probe + defer.
    if shutil.which("whisperx"):
        # ponytail: the whisperx CLI invocation is wired but unused on this box (no binary). A box
        # that has it should parse its --output_format json word segments here.
        return {"status": "runtime_blocked", "reason": "whisperx present but word-align wiring is Phase-1 deferred",
                "runtime": "whisperx"}

    # 2. the whisper.cpp seam — reuse normalize's default transcribe (segment SRT), degrade on miss.
    transcribe = transcribe or normalize_mod._default_transcribe
    try:
        tr = transcribe(input_path)
    except Exception as e:  # noqa: BLE001 — a missing whisper.cpp binary is a degrade, not a failure
        return {"status": "runtime_blocked", "reason": f"no word-timing runtime: {type(e).__name__}: {e}"}

    srt = tr.get("srt_path")
    segs = normalize_mod.parse_srt(srt) if srt and os.path.exists(srt) else []
    if not segs:
        return {"status": "runtime_blocked", "reason": "no transcript timing available (whisper.cpp absent)"}

    words = _words_from_segments(segs)
    return {"status": "ok", "payload": {
        "words": words, "lang": tr.get("lang"), "source": "whisper.cpp-segments",
        "note": "segment-level timing split into words (whisperX would give true word onsets)",
    }}


def _words_from_segments(segs: list[dict]) -> list[dict]:
    """Split each {t0,t1,text} segment evenly across its words → coarse per-word onsets."""
    out: list[dict] = []
    for s in segs:
        toks = (s.get("text") or "").split()
        if not toks:
            continue
        t0, t1 = float(s["t0"]), float(s["t1"])
        step = (t1 - t0) / len(toks)
        for i, w in enumerate(toks):
            out.append({"t0": round(t0 + i * step, 3), "t1": round(t0 + (i + 1) * step, 3), "text": w})
    return out
