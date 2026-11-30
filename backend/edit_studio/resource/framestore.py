# node: edit_studio.resource
"""Footage frame store (W8, STYLE_ENGINE_CONTRACT.md §3) — the canonical, deterministic frame store.

A footage style NEVER sees a live `<video>` or a raw file. It reads numbered 1920x1080 JPEGs at
`assets/<clip>/NNN.jpg` (loaded via `new Image()` + `decode()`, LRU-cached). This module produces
that store from any source container/codec/resolution/fps via ONE FIXED ffmpeg chain, and records:

  - a frames manifest   `{clip: {frame_count, fps_src, src_w, src_h}}`
  - a provenance ledger  SOURCES.jsonl (one record per source; licence recorded)

**The chain + fps_src are PART OF DETERMINISM:** same raw bytes + same chain + same fps_src ⇒
byte-identical `assets/<clip>/NNN.jpg`, so `frame_store_ref` (a content hash of the JPEG bytes) is
stable across re-runs. The chain is also load-bearing for overlay registration (tracking keyframes
are in source pixels, so changing the scale drifts the homography) — it MUST NOT be tuned per clip.

**Licence policy (internal-use, decided 2026-11):** record provenance for every source and WARN on
an unclear licence — do NOT hard-refuse. (Contract §3.1 writes "refuse"; the internal-use decision
overrides it: the gate records, the human adjudicates the gray cases. Flip `_REFUSE_UNCLEAR` to
restore the hard gate.)

    python -m edit_studio.resource.framestore     # assert-based self-check (uses ffmpeg if present)
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import urllib.request
from urllib.parse import urlparse

# --------------------------------------------------------------------------- the FIXED chain
# hqdn3d deblock → scale lanczos 1.5x (720p→1080p) → unsharp → eq/colorbalance grade (contract §3).
# These parameters ARE the determinism anchor — do not tune per clip. Pin them; a change here is a
# frame-store version bump (every tracking keyframe is measured against this exact scale).
PREP_CHAIN = (
    "hqdn3d=4:3:6:4,"
    "scale=1920:1080:flags=lanczos,"
    "unsharp=5:5:0.8:3:3:0.4,"
    "eq=contrast=1.06:saturation=1.05:gamma=0.98,"
    "colorbalance=rm=0.02:bm=-0.02"
)

# Record-only by default (internal-use). Set True to restore the contract's hard refuse.
_REFUSE_UNCLEAR = False
_CLEAR_LICENCES = {  # licences we treat as unambiguously shippable without human review
    "cc0", "cc-by", "cc by", "cc-by-3.0", "cc-by-4.0", "cc by 3.0", "cc by 4.0",
    "cc-by-sa", "public domain", "pd", "mit", "nasa", "owned", "licensed",
}


class UnclearLicenceError(Exception):
    """Raised only when _REFUSE_UNCLEAR is on and a source's licence is unclear."""


def _ffmpeg() -> str:
    return os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg") or "ffmpeg"


def _ffprobe() -> str:
    return os.environ.get("FFPROBE_BIN") or shutil.which("ffprobe") or "ffprobe"


def have_ffmpeg() -> bool:
    return bool(shutil.which(_ffmpeg()) or os.path.exists(_ffmpeg())) and \
           bool(shutil.which(_ffprobe()) or os.path.exists(_ffprobe()))


def probe(src: str) -> dict:
    """Source metadata for the manifest + provenance: {w, h, fps_src, dur, audio}. fps_src is the
    source's native frame rate (r_frame_rate) — part of determinism, so it is recorded, not chosen."""
    cmd = [_ffprobe(), "-v", "error", "-show_entries",
           "stream=codec_type,width,height,r_frame_rate,duration", "-of", "json", src]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {src}: {r.stderr.strip()[:300]}")
    streams = json.loads(r.stdout).get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v:
        raise RuntimeError(f"no video stream in {src}")
    num, _, den = (v.get("r_frame_rate") or "0/1").partition("/")
    fps = round(float(num) / float(den), 3) if float(den or 0) else 0.0
    return {
        "w": int(v.get("width") or 0),
        "h": int(v.get("height") or 0),
        "fps_src": fps,
        "dur": float(v.get("duration") or 0) or None,
        "audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def _resolve(src: str, work: pathlib.Path) -> str:
    """A source may be a local path or an http(s) URL. Return a local path. (yt-dlp tier is reused
    from competitor_research.ai.acquire by the caller when a permalink needs it — the frame store
    takes a resolved file.) file:// is accepted only for local tests via an explicit path."""
    scheme = (urlparse(src).scheme or "").lower()
    if scheme in ("", "file"):
        p = urlparse(src).path if scheme == "file" else src
        if not os.path.exists(p):
            raise FileNotFoundError(f"footage source not found: {p}")
        return p
    if scheme in ("http", "https"):
        dest = work / ("dl_" + hashlib.sha256(src.encode()).hexdigest()[:12])
        with urllib.request.urlopen(src, timeout=120) as resp, open(dest, "wb") as f:  # noqa: S310 (own pipeline, scheme-checked)
            shutil.copyfileobj(resp, f)
        return str(dest)
    raise ValueError(f"refusing footage source scheme {scheme!r}")


def _licence_clear(licence: str | None) -> bool:
    return bool(licence) and licence.strip().lower() in _CLEAR_LICENCES


def _decode_clip(src_path: str, out_dir: pathlib.Path, fps_src: float) -> int:
    """Run the FIXED chain → numbered 1-indexed JPEGs. Returns the frame count.
    `-fflags +bitexact` + fixed `-q:v` keep mjpeg output byte-stable run-to-run."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.jpg"):
        old.unlink()
    cmd = [
        _ffmpeg(), "-y", "-loglevel", "error", "-i", src_path,
        "-vf", PREP_CHAIN,
        "-fps_mode", "passthrough",          # keep source frames 1:1 (no fps resample → fps_src preserved)
        "-q:v", "2", "-pix_fmt", "yuvj420p",
        "-fflags", "+bitexact", "-flags:v", "+bitexact",
        str(out_dir / "%03d.jpg"),           # 1-indexed by ffmpeg default
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg prep chain failed: {r.stderr.strip()[:500]}")
    return len(list(out_dir.glob("*.jpg")))


def _store_hash(assets_dir: pathlib.Path) -> str:
    """Content hash over every JPEG byte, in sorted path order — the determinism fingerprint that
    `frame_store_ref` pins. Same raw bytes + same chain + same fps_src ⇒ same hash."""
    h = hashlib.sha256()
    for p in sorted(assets_dir.rglob("*.jpg")):
        h.update(str(p.relative_to(assets_dir)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def build_frame_store(clips: list[dict], out_dir: str, *, account: str | None = None) -> dict:
    """Normalize a set of footage sources into the canonical frame store under `out_dir`.

    `clips`: [{clip, src, license?, url?, page?, license_url?, attribution_required?, credit?}].
      `clip` is the key the composer/segments use; `src` is a local path or http(s) URL.
    Writes `<out_dir>/assets/<clip>/NNN.jpg`, `<out_dir>/frames_manifest.json`, `<out_dir>/SOURCES.jsonl`.
    Returns the Footage-shaped dict the composer/plan consume (no segments — the composer authors
    those). Raises only on a real decode/fetch failure (caller settles the job failed + obs-captures);
    an unclear licence is RECORDED, not refused (internal-use policy)."""
    out = pathlib.Path(out_dir)
    assets = out / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix="framestore_dl_"))

    frames_manifest: dict = {}
    fps_src_map: dict = {}
    sources_records: list[dict] = []
    try:
        for c in clips:
            clip = c["clip"]
            licence = c.get("license")
            if not _licence_clear(licence):
                msg = f"unclear licence for clip {clip!r} (src={c.get('src')!r}, license={licence!r})"
                if _REFUSE_UNCLEAR:
                    raise UnclearLicenceError(msg)
                _warn(f"framestore: {msg} — RECORDED for review (internal-use policy)", account)

            src_path = _resolve(c["src"], work)
            meta = probe(src_path)
            n = _decode_clip(src_path, assets / clip, meta["fps_src"])
            frames_manifest[clip] = {
                "frame_count": n, "fps_src": meta["fps_src"],
                "src_w": meta["w"], "src_h": meta["h"],
            }
            fps_src_map[clip] = meta["fps_src"]
            sources_records.append({
                "clip": clip, "url": c.get("url") or c.get("src"), "page": c.get("page"),
                "license": licence or "unknown", "license_url": c.get("license_url"),
                "attribution_required": c.get("attribution_required"),
                "credit": c.get("credit"), "w": meta["w"], "h": meta["h"],
                "fps": meta["fps_src"], "dur": meta["dur"], "audio": meta["audio"],
                "used": [],
            })
    finally:
        shutil.rmtree(work, ignore_errors=True)

    (out / "frames_manifest.json").write_text(json.dumps(frames_manifest, indent=2, sort_keys=True))
    with open(out / "SOURCES.jsonl", "w") as f:
        for rec in sources_records:
            f.write(json.dumps(rec, sort_keys=True) + "\n")

    return {
        "frame_store_ref": "cas://frames/sha256-" + _store_hash(assets),
        "frames_manifest": frames_manifest,
        "prep_chain": PREP_CHAIN,
        "fps_src": fps_src_map,
        "sources": str(out / "SOURCES.jsonl"),
        "assets_dir": str(assets),        # where the renderer serves assets/<clip>/NNN.jpg from
    }


def _warn(message: str, account: str | None) -> None:
    """Record a soft failure/warning via the one obs bridge (never raises)."""
    try:
        from common import obs
        obs.capture("edit_studio", message, severity="warning",
                    location="edit_studio.resource.framestore", account=account)
    except Exception:
        pass


# --------------------------------------------------------------------------- self-check
def _make_sample_clip(path: pathlib.Path, *, seconds: int = 1, fps: int = 10) -> None:
    """A deterministic synthetic source clip (ffmpeg testsrc2) so the determinism check needs no
    committed footage. testsrc2 is a pure function of frame index → re-encoding is byte-stable."""
    cmd = [_ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi",
           "-i", f"testsrc2=size=1280x720:rate={fps}:duration={seconds}",
           "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-fflags", "+bitexact", "-flags:v", "+bitexact", "-g", str(fps), str(path)]
    subprocess.run(cmd, check=True, capture_output=True)


def _self_check() -> None:
    assert "lanczos" in PREP_CHAIN and PREP_CHAIN.startswith("hqdn3d"), "fixed chain shape changed"

    if not have_ffmpeg():
        print("framestore self-check: SKIP determinism (ffmpeg/ffprobe not on PATH); chain constant OK")
        return

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="framestore_sc_"))
    src = tmp / "sample.mp4"
    _make_sample_clip(src, seconds=1, fps=10)

    # (a) determinism: same input + same chain ⇒ identical frame_store_ref.
    s1 = build_frame_store([{"clip": "a", "src": str(src), "license": "CC0"}], str(tmp / "store1"))
    s2 = build_frame_store([{"clip": "a", "src": str(src), "license": "CC0"}], str(tmp / "store2"))
    assert s1["frame_store_ref"] == s2["frame_store_ref"], (
        "frame store must be byte-identical on re-run", s1["frame_store_ref"], s2["frame_store_ref"])
    assert s1["prep_chain"] == PREP_CHAIN

    # frames exist, 1-indexed, manifest correct, size is 1920x1080.
    jpgs = sorted((tmp / "store1" / "assets" / "a").glob("*.jpg"))
    assert jpgs and jpgs[0].name == "001.jpg", [p.name for p in jpgs[:3]]
    man = s1["frames_manifest"]["a"]
    assert man["frame_count"] == len(jpgs) == 10, man
    assert man["fps_src"] == 10.0, man
    dim = probe(str(jpgs[0]))
    assert (dim["w"], dim["h"]) == (1920, 1080), ("chain must emit 1920x1080", dim)

    # (b) a missing/unclear licence is RECORDED, not refused (internal-use policy).
    s3 = build_frame_store([{"clip": "b", "src": str(src)}], str(tmp / "store3"))  # no license key
    recs = [json.loads(l) for l in open(s3["sources"]) if l.strip()]
    assert recs and recs[0]["license"] == "unknown", recs
    assert os.path.isdir(s3["assets_dir"]) and s3["frames_manifest"]["b"]["frame_count"] == 10

    # a *different* source changes the fingerprint (the hash actually depends on bytes).
    src2 = tmp / "sample2.mp4"
    _make_sample_clip(src2, seconds=1, fps=10)
    # testsrc2 is identical for identical params, so perturb: 2s source ⇒ 20 frames ⇒ different hash.
    _make_sample_clip(src2, seconds=2, fps=10)
    s4 = build_frame_store([{"clip": "a", "src": str(src2), "license": "CC0"}], str(tmp / "store4"))
    assert s4["frame_store_ref"] != s1["frame_store_ref"], "different footage must hash differently"

    shutil.rmtree(tmp, ignore_errors=True)
    print("edit_studio.resource.framestore self-check: OK (determinism + licence-record proven)")


if __name__ == "__main__":
    _self_check()
