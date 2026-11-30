"""render_live — the real seams behind renderer.py (ChromiumPage + ffmpeg + host).

renderer.py owns the shape-agnostic driver and the pure per-plan decisions; this module is the live
substrate those seams plug into, kept separate so `python -m edit_studio.engine.renderer` stays a
pure-offline self-check (FakePage) with no chromium/ffmpeg import cost.

  ChromiumPage    — Page protocol over a persistent `node _bridge.mjs` subprocess (headless Chrome).
  ffmpeg_encode   — numbered PNG frames → H.264 MP4 (silent, deterministic, metadata zeroed).
  decoded_hash    — sha256 of the DECODED frames of an MP4 (the determinism check, not raw bytes).
  host_mp4        — upload the MP4 to the account's Drive path (reuses story_studio.drive_host).

The only runtime deps are node + `playwright-core` (located at import-of-page time) + system Chrome +
ffmpeg. Scratch (frames, the node clone) lives under a temp dir and is never committed.
"""
from __future__ import annotations

import datetime as _dt
import glob
import hashlib
import json
import select
import os
import pathlib
import shutil
import subprocess
import tempfile
from urllib.parse import urlparse, unquote

_HERE = pathlib.Path(__file__).resolve().parent
_BRIDGE = _HERE / "_bridge.mjs"
# RCA deferred: a wall-clock ceiling on any single bridge RPC. `load` waits for window.READY (the
# bridge caps that at 180s), so this must exceed it; a render/capture that exceeds it is hung. Env-
# overridable for slow hosts. Without this a hung bridge wedged the render worker forever.
_RPC_TIMEOUT_S = float(os.environ.get("EDIT_STUDIO_RPC_TIMEOUT", "210"))
_SYS_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


# --------------------------------------------------------------------------- toolchain resolution
def _node_modules_with_playwright() -> str:
    """Directory to put on NODE_PATH so `import 'playwright-core'` resolves in the bridge. Env wins;
    otherwise probe the LEMO clone and the known scratch clones (setup.sh's `npm install`)."""
    env = os.environ.get("EDIT_STUDIO_NODE_MODULES")
    if env and pathlib.Path(env, "playwright-core").is_dir():
        return env
    cands = []
    if os.environ.get("LEMO_SRC"):
        cands.append(pathlib.Path(os.environ["LEMO_SRC"], "node_modules"))
    tmp = os.environ.get("TMPDIR", "/tmp")
    cands.append(pathlib.Path(tmp, "lemo-opuscar", "node_modules"))
    # bounded (fixed-depth, non-recursive) globs over the scratch clones setup.sh / sessions create
    for pat in ("/private/tmp/claude-*/*/*/scratchpad/lemo-opuscar/node_modules",
                "/tmp/lemo-opuscar/node_modules", str(pathlib.Path.home() / "*/lemo-opuscar/node_modules")):
        cands += [pathlib.Path(p) for p in glob.glob(pat)]
    for c in cands:
        if (c / "playwright-core").is_dir():
            return str(c)
    raise RuntimeError(
        "playwright-core not found. Set EDIT_STUDIO_NODE_MODULES (or LEMO_SRC) to a node_modules that "
        "has playwright-core — run styles/_onboarding/setup.sh once (npm install --ignore-scripts).")


def _chrome() -> str:
    # Env wins; then the macOS default; then find a system Chrome/Chromium on PATH (Linux/CI),
    # so a host without PLAYWRIGHT_CHROME set still resolves a browser instead of "".
    env = os.environ.get("PLAYWRIGHT_CHROME")
    if env:
        return env
    if os.path.exists(_SYS_CHROME):
        return _SYS_CHROME
    import shutil
    for _name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(_name)
        if found:
            return found
    return ""


# --------------------------------------------------------------------------- ChromiumPage (the seam)
class ChromiumPage:
    """A real headless-Chrome page implementing renderer.Page, driven frame-by-frame via the node
    bridge. One instance == one browser + one local static server + one scratch frames dir."""

    def __init__(self, frames_dir: str | None = None):
        self._owns_dir = frames_dir is None   # RCA PRD5: only delete a dir WE created, never the caller's
        self._dir = pathlib.Path(frames_dir or tempfile.mkdtemp(prefix="edit_studio_frames_"))
        self._dir.mkdir(parents=True, exist_ok=True)
        self._i = 0
        self._dur: float | None = None
        env = dict(os.environ)
        env["EDIT_STUDIO_NM"] = _node_modules_with_playwright()   # bridge imports playwright-core from here
        chrome = _chrome()
        if chrome:
            env["PLAYWRIGHT_CHROME"] = chrome
        self._p = subprocess.Popen(
            ["node", str(_BRIDGE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=None, text=True, bufsize=1, env=env)

    @property
    def frames_dir(self) -> pathlib.Path:
        return self._dir

    def _rpc(self, **cmd) -> dict:
        assert self._p.stdin and self._p.stdout
        self._p.stdin.write(json.dumps(cmd) + "\n")
        self._p.stdin.flush()
        # RCA deferred: bound the blocking read so a hung bridge (a render that never returns) can't
        # wedge the worker forever. select waits up to the ceiling; on timeout kill the subprocess so
        # close()'s frames-dir cleanup still runs and the job fails loudly instead of hanging.
        ready, _, _ = select.select([self._p.stdout], [], [], _RPC_TIMEOUT_S)
        if not ready:
            self._p.kill()
            raise RuntimeError(f"render bridge timed out after {_RPC_TIMEOUT_S:.0f}s "
                               f"during {cmd.get('op')}")
        line = self._p.stdout.readline()
        if not line:
            raise RuntimeError(f"render bridge died during {cmd.get('op')} (see stderr above)")
        res = json.loads(line)
        if not res.get("ok"):
            raise RuntimeError(f"render bridge {cmd.get('op')} failed: {res.get('error')}")
        return res

    # Page protocol -------------------------------------------------------------------------------
    def load(self, url: str, *, gpu: str, size: tuple[int, int] | None = None) -> None:
        # url is file://<catalog>/<style>/render/index.html[?toggle] (renderer._render_index_url +
        # load_url). The catalog layout is fixed, so root = 3 dirs up; rel = the last 3 segments.
        # size = (w, h) sets the capture viewport (= output px) for the plan's effective aspect;
        # None lets the bridge keep its 1920x1080 (16:9) default.
        parsed = urlparse(url)
        p = pathlib.Path(unquote(parsed.path))
        root = p.parents[2]
        rel = p.relative_to(root)
        q = ("?" + parsed.query) if parsed.query else ""
        w, h = size or (1920, 1080)
        self._dur = self._rpc(op="load", root=str(root), rel=str(rel), q=q, gpu=gpu, w=w, h=h).get("dur")

    def ready(self) -> bool:
        return True            # the bridge's load blocks until window.READY, so we are ready once loaded

    def dur(self) -> float | None:
        return self._dur       # window.DUR captured at load, or None when the style omits it

    def render(self, t: float) -> None:
        self._rpc(op="render", t=t)

    def capture(self):
        out = self._dir / f"{self._i:06d}.png"
        self._rpc(op="capture", path=str(out))
        self._i += 1
        return out

    def close(self) -> None:
        try:
            self._rpc(op="close")
        except Exception:
            pass
        try:
            self._p.wait(timeout=10)
        except Exception:
            self._p.kill()
        # RCA PRD5: the per-render PNG frames dir was never deleted → GBs leaked per render. Delete
        # it here (the encode step has already consumed the PNGs by the time close() runs), but ONLY
        # if we created it — a caller-supplied frames_dir is the caller's to manage.
        if self._owns_dir:
            shutil.rmtree(self._dir, ignore_errors=True)


# --------------------------------------------------------------------------- ffmpeg encode + verify
def ffmpeg_encode(frames, fps: int, out, aspect: str = "16:9") -> None:
    """Numbered PNG frames → silent H.264 MP4. Deterministic: libx264 is a pure function of its
    input + params, and `bitexact` + `-map_metadata -1` zero the non-deterministic mux metadata
    (creation_time / encoder tag) so a re-render differs in neither decoded pixels nor header bytes."""
    frames = [str(f) for f in frames]
    if not frames:
        raise ValueError("no frames to encode")
    frames_dir = pathlib.Path(frames[0]).parent
    pattern = str(frames_dir / "%06d.png")   # frames are 000000.png… in capture order
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-framerate", str(fps), "-start_number", "0", "-i", pattern,
        "-c:v", "libx264", "-preset", "medium", "-crf", "14", "-pix_fmt", "yuv420p",
        "-fflags", "+bitexact", "-flags:v", "+bitexact",   # fixed timestamps, no x264 SEI version string
        "-map_metadata", "-1",                             # drop creation_time / encoder tags
        "-movflags", "+faststart",
        str(out),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg encode failed: {r.stderr.strip()[:500]}")


def decoded_hash(mp4) -> str:
    """sha256 of the DECODED frames of an MP4 (contract: bit-stable on a re-render regardless of
    container metadata). Decodes to raw rgb24 and hashes the pixel stream."""
    cmd = ["ffmpeg", "-loglevel", "error", "-i", str(mp4), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    h = hashlib.sha256()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as p:
        assert p.stdout
        for chunk in iter(lambda: p.stdout.read(1 << 20), b""):
            h.update(chunk)
        if p.wait() != 0:
            raise RuntimeError("ffmpeg decode (for hash) failed")
    return h.hexdigest()


def ffprobe(mp4) -> dict:
    """{codec, width, height, nb_frames, duration, pix_fmt} for the proof report."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
           "-show_entries", "stream=codec_name,width,height,nb_read_frames,duration,pix_fmt,r_frame_rate",
           "-of", "json", str(mp4)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout)["streams"][0]


# --------------------------------------------------------------------------- host (Drive, per-account)
def host_mp4(mp4_path: str, *, account: str | None, slug: str, date: str | None = None) -> dict:
    """Upload the rendered MP4 to claude/<account>/edits/<date>/<slug>/ and return its public link.
    Reuses story_studio.drive_host's auth + folder machinery (public is inherited from the shared root
    folder — no per-file sharing). Returns {local_path, drive_id, public_url, date, folder_path}."""
    import sys
    sys.path.insert(0, str(_HERE.parent))        # product/src on path → import story_studio.*
    from story_studio.drive_host import find_or_create, root_folder_id, public_url, _service
    from googleapiclient.http import MediaFileUpload

    p = pathlib.Path(mp4_path)
    if not p.is_file():
        raise FileNotFoundError(p)
    date = date or _dt.date.today().isoformat()
    svc = _service()
    parent = root_folder_id()
    prefix = "claude"
    if account:
        parent = find_or_create(account, parent, svc)           # claude/<account>
        prefix = f"claude/{account}"
    edits = find_or_create("edits", parent, svc)                # .../edits
    ddir = find_or_create(date, edits, svc)                     # .../edits/<date>
    sdir = find_or_create((slug or "edit").strip() or "edit", ddir, svc)
    media = MediaFileUpload(str(p), mimetype="video/mp4", resumable=False)
    fid = svc.files().create(body={"name": p.name, "parents": [sdir]},
                             media_body=media, fields="id").execute()["id"]
    return {"local_path": str(p), "drive_id": fid, "public_url": public_url(fid),
            "date": date, "folder_path": f"{prefix}/edits/{date}/{slug}"}


def _page_factory() -> ChromiumPage:
    return ChromiumPage()


if __name__ == "__main__":   # tiny smoke: resolve the toolchain, don't launch anything heavy.
    print("node_modules:", _node_modules_with_playwright())
    print("chrome:", _chrome() or "(none — set PLAYWRIGHT_CHROME)")
    print("ffmpeg:", shutil.which("ffmpeg"), "ffprobe:", shutil.which("ffprobe"), "node:", shutil.which("node"))
