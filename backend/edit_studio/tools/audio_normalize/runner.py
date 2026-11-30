# node: edit_studio.tools.audio_normalize
"""Audio loudness-normalize runner → a `normalized-audio` typed artifact.

Extracts the source clip's audio to a deterministic `pcm_s16le` WAV. With `normalize` on (default) it
runs ffmpeg's EBU R128 `loudnorm` single-pass (the same filter ffmpeg-normalize drives); with it off
the audio is transcoded raw (no loudnorm) — still the clip's own audio, which the render-side mux then
cuts to the kept footage segments. ffmpeg is always present (the frame store requires it), so this runs
on any box; the `ffmpeg-normalize` binary is preferred only if installed. It degrades to
`runtime_blocked` when ffmpeg is absent OR the source carries no audio stream (nothing to mux).

run(input_path, params) -> {"status": "ok", "payload": {...}, "blob_path": <wav>} | {"status": "runtime_blocked", ...}
The payload records the audio's own content hash (`audio_sha256`) so the artifact's cas ref is a pure
function of the audio bytes + params. Deterministic: loudnorm single-pass + `+bitexact` → stable WAV.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile

from edit_studio.resource import framestore


def run(input_path: str, params: dict | None = None, *, ffmpeg_bin: str | None = None) -> dict:
    params = params or {}
    normalize = bool(params.get("normalize", True))
    target_i = float(params.get("target_i", -16))
    target_tp = float(params.get("target_tp", -1.5))
    target_lra = float(params.get("target_lra", 11))
    sample_rate = int(params.get("sample_rate", 48000))
    channels = int(params.get("channels", 2))

    ffmpeg = ffmpeg_bin or framestore._ffmpeg()
    if not (shutil.which(ffmpeg) or framestore.have_ffmpeg()):
        return {"status": "runtime_blocked", "reason": "ffmpeg not installed (loudness normalize needs it)"}

    try:
        meta = framestore.probe(input_path)
    except Exception as e:  # noqa: BLE001 — an unreadable input is a real failure, surfaced to the caller
        raise RuntimeError(f"audio_normalize: cannot probe {input_path}: {e}") from e
    if not meta.get("audio"):
        # No source audio → nothing to normalize/mux. A per-tool degrade (the mux falls back to silent).
        return {"status": "runtime_blocked", "reason": "source clip has no audio stream"}

    out_dir = tempfile.mkdtemp(prefix="edit_studio_audio_")
    out_wav = os.path.join(out_dir, "audio.wav")
    af = f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}" if normalize else None
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", input_path, "-vn"]
    if af:
        cmd += ["-af", af]
    cmd += ["-ar", str(sample_rate), "-ac", str(channels), "-c:a", "pcm_s16le",
            "-fflags", "+bitexact", "-flags:a", "+bitexact", out_wav]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not (os.path.isfile(out_wav) and os.path.getsize(out_wav) > 0):
        raise RuntimeError(f"audio_normalize: ffmpeg {'loudnorm' if normalize else 'extract'} failed: "
                           f"{r.stderr.strip()[:300]}")

    audio_sha = _sha256(out_wav)
    try:
        dur = framestore.probe(out_wav).get("dur")
    except Exception:  # noqa: BLE001 — duration is advisory metadata, not load-bearing
        dur = meta.get("dur")
    payload = {
        "blob": "audio.wav",
        "audio_sha256": audio_sha,
        "codec": "pcm_s16le",
        "sample_rate": sample_rate,
        "channels": channels,
        "duration": round(dur, 3) if isinstance(dur, (int, float)) else None,
        "normalized": normalize,
        "loudnorm": {"I": target_i, "TP": target_tp, "LRA": target_lra} if normalize else None,
        "runtime": "ffmpeg-loudnorm" if normalize else "ffmpeg-extract",
        "params": {"normalize": normalize, "target_i": target_i, "target_tp": target_tp,
                   "target_lra": target_lra, "sample_rate": sample_rate, "channels": channels},
    }
    return {"status": "ok", "payload": payload, "blob_path": out_wav}


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
