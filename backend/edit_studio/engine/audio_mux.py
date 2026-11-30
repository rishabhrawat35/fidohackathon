"""Audio mux (Phase 3, Developer ask 15) — the render consumer that gives the silent output a sound.

render_live.ffmpeg_encode writes a PICTURE-ONLY MP4 (map_metadata -1, no audio). This module adds the
audio tier: it takes the footage's own audio (a `normalized-audio` typed artifact — raw-transcoded or
loudnorm'd), CUTS/CONCATENATES it to the KEPT footage segments on the Edit Plan so the audio stays in
sync with the trimmed/captioned video, and muxes it into the output as a second stream.

Two parts, split like the rest of the engine (pure logic + a thin ffmpeg seam):
  - `plan_audio_spans(plan)`  — pure: the footage segments → output audio spans {src|silence, dur},
                               each output span exactly as long as the video segment it sits under, so
                               concatenation reproduces the trimmed timeline sample-accurately.
  - `build_filtergraph(...)`  — pure: those spans → one ffmpeg `filter_complex` producing [aout].
  - `mux(...)`                — the ffmpeg seam: video `-c:v copy` (bytes IDENTICAL — the video
                               determinism anchor is untouched) + the built audio as AAC.

Determinism / the silent path: the VIDEO stream is copied, never re-encoded, so adding audio changes
zero video bytes and the decoded-frame hash is unchanged. Audio-OFF renders never call this at all.

ponytail: only `cut` segments carry real audio; freeze/slowmo/split get segment-length SILENCE (native-
speed audio time-stretch is a later tier). The footage-tidy rail (silence_cut/scene_detect) emits `cut`
segments, so the live acceptance path is fully audible + synced.

    python -m edit_studio.engine.audio_mux        # assert-based self-check (real mux if ffmpeg present)
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile

# Pinned output audio encode (deterministic, documented — see module docstring). Overridable via the
# plan's audio params if a build ever needs a different target, but these are the defaults.
_AAC_BITRATE = "192k"


def _ffmpeg() -> str:
    import shutil
    return os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg") or "ffmpeg"


def _fps_for(clip: str, fps_src: dict, frames_manifest: dict) -> float:
    fps = (fps_src or {}).get(clip) or ((frames_manifest or {}).get(clip) or {}).get("fps_src")
    return float(fps) if fps else 0.0


def plan_audio_spans(plan) -> list[dict]:
    """The output audio timeline for a footage plan: one span per footage segment, each the exact
    length of the video segment above it. `cut` segments draw the source audio starting at f0/fps_src;
    every other mode (freeze/slowmo/split) is segment-length silence (the documented ceiling). A pure
    function of the plan — no ffmpeg, no files. Returns [] when there is no footage/segments."""
    foot = getattr(plan, "footage", None)
    if not foot or not getattr(foot, "segments", None):
        return []
    segs = sorted(foot.segments, key=lambda s: s.t)
    total = float(plan.duration)
    spans: list[dict] = []
    for i, s in enumerate(segs):
        end = segs[i + 1].t if i + 1 < len(segs) else total
        out_dur = round(float(end) - float(s.t), 6)
        if out_dur <= 0:
            continue
        fps = _fps_for(s.clip, foot.fps_src, foot.frames_manifest)
        if s.mode == "cut" and fps > 0:
            spans.append({"kind": "src", "start": round(s.f0 / fps, 6), "dur": out_dur, "clip": s.clip})
        else:
            spans.append({"kind": "silence", "dur": out_dur, "clip": s.clip})
    return spans


def build_filtergraph(spans: list[dict], *, sample_rate: int = 48000, channels: int = 2,
                      audio_input: str = "1:a") -> tuple[str, str]:
    """Pure: output audio spans → an ffmpeg `filter_complex` string + the final label ("[aout]").
    `src` spans atrim the audio input (`audio_input`, the SECOND -i in mux() → "1:a"); `silence` spans
    synthesise `anullsrc`. All spans are concatenated in order, then `apad`ded so `-shortest` can clamp
    to the exact video length (truncate long / pad short — the stated duration rule). Raises on empty
    spans (caller guards)."""
    if not spans:
        raise ValueError("no audio spans to mux")
    parts: list[str] = []
    labels: list[str] = []
    for i, sp in enumerate(spans):
        lbl = f"a{i}"
        if sp["kind"] == "src":
            parts.append(f"[{audio_input}]atrim=start={sp['start']:.6f}:duration={sp['dur']:.6f},"
                         f"asetpts=PTS-STARTPTS,aresample={sample_rate}[{lbl}]")
        else:
            parts.append(f"anullsrc=r={sample_rate}:cl={_layout(channels)},"
                         f"atrim=duration={sp['dur']:.6f},asetpts=PTS-STARTPTS[{lbl}]")
        labels.append(f"[{lbl}]")
    concat = "".join(labels) + f"concat=n={len(spans)}:v=0:a=1[cat];[cat]apad[aout]"
    return ";".join(parts) + ";" + concat, "[aout]"


def _layout(channels: int) -> str:
    return "mono" if channels == 1 else "stereo"


def has_audio_stream(path: str) -> bool:
    """True if `path` carries at least one audio stream (the acceptance probe: audible vs silent)."""
    import shutil
    ffprobe = os.environ.get("FFPROBE_BIN") or shutil.which("ffprobe") or "ffprobe"
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "a", "-show_entries",
                        "stream=codec_type", "-of", "json", path], capture_output=True, text=True)
    if r.returncode != 0:
        return False
    try:
        return bool(json.loads(r.stdout).get("streams"))
    except Exception:  # noqa: BLE001
        return False


def mux(video_path: str, audio_path: str, spans: list[dict], out_path: str, *,
        sample_rate: int = 48000, channels: int = 2, bitrate: str = _AAC_BITRATE) -> dict:
    """Mux `audio_path` (cut to `spans`) into `video_path` → `out_path`. Video is `-c:v copy` (bytes
    IDENTICAL); audio is AAC at a pinned bitrate, clamped to the video length (`-shortest`). Returns
    {out, audio_spans, video_copied: True}. Raises RuntimeError on an ffmpeg failure (the caller routes
    it to the Error Log and settles the job failed — the mux-step-fails contract)."""
    fc, _ = build_filtergraph(spans, sample_rate=sample_rate, channels=channels)
    cmd = [_ffmpeg(), "-y", "-loglevel", "error", "-i", video_path, "-i", audio_path,
           "-filter_complex", fc, "-map", "0:v:0", "-map", "[aout]",
           "-c:v", "copy", "-c:a", "aac", "-b:a", bitrate, "-ar", str(sample_rate), "-ac", str(channels),
           "-map_metadata", "-1", "-movflags", "+faststart", "-shortest", out_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not (os.path.isfile(out_path) and os.path.getsize(out_path) > 0):
        raise RuntimeError(f"audio mux failed: {r.stderr.strip()[:400]}")
    return {"out": out_path, "audio_spans": len(spans), "video_copied": True}


# --------------------------------------------------------------------------- self-check
def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _video_stream_sha(path: str) -> str:
    """sha256 of the raw copied VIDEO stream (demuxed, -c copy) — proves the video bytes are unchanged
    by the mux, independent of container metadata."""
    cmd = [_ffmpeg(), "-loglevel", "error", "-i", path, "-map", "0:v:0", "-c", "copy",
           "-f", "data", "-"]
    h = hashlib.sha256()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as p:
        assert p.stdout
        for chunk in iter(lambda: p.stdout.read(1 << 20), b""):
            h.update(chunk)
        p.wait()
    return h.hexdigest()


class _FakeSeg:
    def __init__(self, t, clip, f0, f1, mode="cut"):
        self.t, self.clip, self.f0, self.f1, self.mode = t, clip, f0, f1, mode


class _FakeFootage:
    def __init__(self, segments, fps_src, frames_manifest):
        self.segments, self.fps_src, self.frames_manifest = segments, fps_src, frames_manifest


class _FakePlan:
    def __init__(self, footage, duration):
        self.footage, self.duration = footage, duration


def _self_check() -> None:
    import shutil

    # 1. plan_audio_spans (pure): two kept CUT segments at 25fps → source spans starting at f0/fps,
    #    each as long as the video segment. A freeze segment becomes segment-length silence.
    foot = _FakeFootage(
        segments=[_FakeSeg(0.0, "c", 0, 50, "cut"),         # [0..2s] from source 0.0s
                  _FakeSeg(2.0, "c", 100, 150, "cut"),      # [2..5s] from source 4.0s
                  _FakeSeg(5.0, "c", 150, 150, "freeze")],  # [5..6s] freeze → silence
        fps_src={"c": 25}, frames_manifest={"c": {"fps_src": 25, "frame_count": 200}})
    plan = _FakePlan(foot, duration=6.0)
    spans = plan_audio_spans(plan)
    assert spans == [
        {"kind": "src", "start": 0.0, "dur": 2.0, "clip": "c"},
        {"kind": "src", "start": 4.0, "dur": 3.0, "clip": "c"},
        {"kind": "silence", "dur": 1.0, "clip": "c"},
    ], spans
    # total audio length == video length (sync invariant).
    assert abs(sum(s["dur"] for s in spans) - plan.duration) < 1e-6, spans
    # no footage ⇒ no spans (the no-op for modular/generated pieces).
    assert plan_audio_spans(_FakePlan(None, 10.0)) == []

    # 2. build_filtergraph (pure): a src + a silence span → one concat with [aout]; src atrims 0:a,
    #    silence synthesises anullsrc.
    fc, out = build_filtergraph(spans)
    assert out == "[aout]" and fc.count("concat=n=3") == 1, fc
    assert "atrim=start=4.000000:duration=3.000000" in fc and "anullsrc" in fc, fc
    try:
        build_filtergraph([]); assert False
    except ValueError:
        pass

    if not shutil.which(_ffmpeg()):
        print("edit_studio.engine.audio_mux self-check: OK (pure parts; ffmpeg absent → skipped real mux)")
        return

    # 3. REAL mux: a 2s silent test video + a 6s tone WAV → mux the two cut spans (audible) and the
    #    freeze (silence). Prove: output HAS an audio stream, input (silent) had NONE, and the copied
    #    VIDEO stream bytes are byte-identical (the mux never touches the video).
    tmp = tempfile.mkdtemp(prefix="audio_mux_sc_")
    vid = os.path.join(tmp, "silent.mp4")
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi",
                    "-i", "testsrc2=size=320x240:rate=25:duration=6", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-fflags", "+bitexact", "-flags:v", "+bitexact",
                    "-map_metadata", "-1", vid], check=True, capture_output=True)
    wav = os.path.join(tmp, "tone.wav")
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi",
                    "-i", "sine=frequency=440:duration=6:sample_rate=48000", "-ac", "2",
                    "-c:a", "pcm_s16le", "-fflags", "+bitexact", wav], check=True, capture_output=True)

    assert not has_audio_stream(vid), "the source render is silent (picture-only), as today"
    v_before = _video_stream_sha(vid)

    out_mp4 = os.path.join(tmp, "muxed.mp4")
    res = mux(vid, wav, spans, out_mp4)
    assert res["video_copied"] and os.path.getsize(out_mp4) > 0, res
    assert has_audio_stream(out_mp4), "muxed output MUST carry an audio stream (audible vs silent)"
    v_after = _video_stream_sha(out_mp4)
    assert v_before == v_after, ("adding audio must not change ANY video byte (-c:v copy)", v_before, v_after)

    # a decoded-audio sanity check: the muxed audio is non-trivial (not all-zero) over a cut span —
    # i.e. the tone actually made it in, in sync with the kept video.
    raw = subprocess.run([_ffmpeg(), "-loglevel", "error", "-i", out_mp4, "-ss", "0.5", "-t", "0.5",
                          "-map", "0:a", "-f", "s16le", "-ac", "1", "-"], capture_output=True)
    assert raw.returncode == 0 and any(b != 0 for b in raw.stdout[:4000]), "muxed audio must be audible (non-silent)"

    shutil.rmtree(tmp, ignore_errors=True)
    print("edit_studio.engine.audio_mux self-check: OK (spans + filtergraph + real mux: audible, video bytes unchanged)")


if __name__ == "__main__":
    _self_check()
