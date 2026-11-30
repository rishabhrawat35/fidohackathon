# node: edit_studio.tools.scene_detect
"""Shot / scene boundary runner → a `scenes` typed artifact.

Finds shot cuts with ffmpeg's scene score (`select='gt(scene,T)'` + `metadata=print`), the same
per-frame content change PySceneDetect's ContentDetector measures. ffmpeg is always present, so this
runs on any box; the `scenedetect` binary is preferred when installed. Emits scene spans [{t0,t1}].
Deterministic on input bytes + threshold.

run(input_path, params) -> {"status": "ok", "payload": {"scenes": [{t0,t1}], ...}} | runtime_blocked
"""
from __future__ import annotations

import re
import shutil
import subprocess

from edit_studio.resource import framestore

_PTS = re.compile(r"pts_time:([-\d.]+)")


def run(input_path: str, params: dict | None = None, *, ffmpeg_bin: str | None = None) -> dict:
    params = params or {}
    threshold = float(params.get("threshold", 0.4))

    ffmpeg = ffmpeg_bin or framestore._ffmpeg()
    if not (shutil.which(ffmpeg) or framestore.have_ffmpeg()):
        return {"status": "runtime_blocked", "reason": "ffmpeg not installed (scene detection needs it)"}

    try:
        dur = framestore.probe(input_path).get("dur") or 0.0
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"scene_detect: cannot probe {input_path}: {e}") from e

    cmd = [ffmpeg, "-hide_banner", "-nostats", "-i", input_path,
           "-vf", f"select='gt(scene,{threshold})',metadata=print", "-an", "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"scene_detect: ffmpeg scene filter failed: {r.stderr.strip()[:300]}")

    cuts = sorted({round(float(m.group(1)), 3) for m in _PTS.finditer(r.stderr)})
    scenes = _spans(cuts, dur)
    return {"status": "ok", "payload": {
        "scenes": scenes, "cut_count": len(cuts), "source_dur": round(dur, 3),
        "runtime": "ffmpeg-scene", "params": {"threshold": threshold},
    }}


def _spans(cuts: list[float], dur: float) -> list[dict]:
    """Scene boundaries → [{t0, t1}] spans covering [0, dur]. A cut at time c starts a new scene."""
    if dur <= 0:
        return []
    bounds = [0.0] + [c for c in cuts if 0.0 < c < dur] + [dur]
    return [{"t0": round(bounds[i], 3), "t1": round(bounds[i + 1], 3)}
            for i in range(len(bounds) - 1) if bounds[i + 1] > bounds[i]]
