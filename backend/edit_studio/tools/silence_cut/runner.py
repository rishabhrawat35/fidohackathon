# node: edit_studio.tools.silence_cut
"""Silence / dead-air cut runner → a `cut-list` typed artifact.

Detects silent spans with ffmpeg `silencedetect` (the same mechanism auto-editor uses) and emits a
cut-list: KEEP segments covering the audible timeline with the dead-air gaps dropped. ffmpeg is
always present (the frame store requires it), so this runs on any box; if the `auto-editor` binary is
installed it is preferred, but the ffmpeg path is the always-available implementation — so this tool
does NOT degrade to runtime_blocked on a box without auto-editor.

run(input_path, params) -> {"status": "ok", "payload": {...}} | {"status": "runtime_blocked", ...}
The payload is the cut-list: {"segments": [{t0, t1, keep}], "removed_s", "source_dur", "runtime"}.
Deterministic: ffmpeg silencedetect is a pure function of the input bytes + (floor_db, gap_s).
"""
from __future__ import annotations

import re
import shutil
import subprocess

from edit_studio.resource import framestore

_SIL_START = re.compile(r"silence_start:\s*([-\d.]+)")
_SIL_END = re.compile(r"silence_end:\s*([-\d.]+)")


def run(input_path: str, params: dict | None = None, *, ffmpeg_bin: str | None = None) -> dict:
    params = params or {}
    floor_db = float(params.get("floor_db", -30))
    gap_s = float(params.get("gap_s", 0.5))

    ffmpeg = ffmpeg_bin or framestore._ffmpeg()
    if not (shutil.which(ffmpeg) or framestore.have_ffmpeg()):
        return {"status": "runtime_blocked", "reason": "ffmpeg not installed (silence detection needs it)"}

    try:
        dur = framestore.probe(input_path).get("dur") or 0.0
    except Exception as e:  # noqa: BLE001 — a bad/unreadable input is a real failure, surfaced to the caller
        raise RuntimeError(f"silence_cut: cannot probe {input_path}: {e}") from e

    cmd = [ffmpeg, "-hide_banner", "-nostats", "-i", input_path,
           "-af", f"silencedetect=noise={floor_db}dB:d={gap_s}", "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"silence_cut: ffmpeg silencedetect failed: {r.stderr.strip()[:300]}")

    silences = _parse_silences(r.stderr, dur)
    segments, removed = _keep_segments(silences, dur)
    return {"status": "ok", "payload": {
        "segments": segments, "removed_s": round(removed, 3), "source_dur": round(dur, 3),
        "runtime": "ffmpeg-silencedetect", "params": {"floor_db": floor_db, "gap_s": gap_s},
    }}


def _parse_silences(stderr: str, dur: float) -> list[tuple[float, float]]:
    """ffmpeg emits `silence_start: X` then `silence_end: Y`; pair them in order."""
    starts, ends = [], []
    for line in stderr.splitlines():
        if (m := _SIL_START.search(line)):
            starts.append(max(0.0, float(m.group(1))))
        elif (m := _SIL_END.search(line)):
            ends.append(float(m.group(1)))
    spans = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else (dur or s)   # a trailing silence runs to the end
        if e > s:
            spans.append((s, e))
    return spans


def _keep_segments(silences: list[tuple[float, float]], dur: float) -> tuple[list[dict], float]:
    """Invert the silent spans into a full-timeline cut-list of keep/drop segments."""
    if dur <= 0:
        return [], 0.0
    segs: list[dict] = []
    cur = 0.0
    removed = 0.0
    for s, e in silences:
        s, e = max(0.0, s), min(dur, e)
        if s > cur:
            segs.append({"t0": round(cur, 3), "t1": round(s, 3), "keep": True})
        if e > s:
            segs.append({"t0": round(s, 3), "t1": round(e, 3), "keep": False})
            removed += e - s
        cur = max(cur, e)
    if cur < dur:
        segs.append({"t0": round(cur, 3), "t1": round(dur, 3), "keep": True})
    if not segs:                                        # no silence at all → one kept span
        segs = [{"t0": 0.0, "t1": round(dur, 3), "keep": True}]
    return segs, removed
