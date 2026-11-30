# node: instagram.research.ai
"""acquire_media — the DOWNLOAD stage (plan §13 component 1).

Produces a local media file from one piece of content, trying sources in the
tiered, safest-first order of plan §11:

  1. Official `media_url` (own posts always; competitor reels when present)
     -> plain HTTP GET from Meta's CDN. Zero scraping, zero risk.
  2. yt-dlp on the permalink (competitor reels WITHOUT media_url) — the only
     ToS-gray path, so it runs ONLY for viral-eligible content, logged-out,
     throttled, serial, under a daily cap, and one-time (cached).
  3. Manual upload — a file the user supplied (source="upload").

Returns {"file", "status": "available|not_found", "via"} so the UI can show the
Upload button when status == "not_found" (plan §13 default: assume not found).

TOOL-INSTALL GATED: yt-dlp is NOT installed in this build (plan §9.2 — the user
runs the installer). When yt-dlp is missing, tier 3 returns status "not_found"
with a runtime-blocked reason, which is exactly what surfaces the Upload button.

    from competitor_research.ai.acquire import acquire_media
    acquire_media({"post_id": "123", "media_url": "https://.../v.mp4"})   # tier 1
    acquire_media({"post_id": "123", "permalink": ".../reel/abc/", "viral": True})  # tier 3
    acquire_media({"post_id": "123", "upload_path": "/tmp/v.mp4"}, source="upload")

CLI (self-check): python -m competitor_research.ai.acquire
"""
import argparse
import datetime as _dt
import glob
import os
import shutil
import subprocess
import urllib.request

from . import _common

_FETCH_SH = os.path.join(_common.TOOLS, "ytdlp_fetch.sh")


def _pid(post):
    return str(post.get("post_id") or post.get("id") or "unknown")


def _cached(post_id):
    """A previously acquired file for this post, if any (one-time policy, §11)."""
    hits = sorted(glob.glob(os.path.join(_common.media_dir(), post_id + ".*")))
    hits = [h for h in hits if not h.endswith((".txt", ".srt", ".json"))]
    return hits[0] if hits else None


def _ext_from(url, default=".mp4"):
    tail = url.split("?", 1)[0].rsplit(".", 1)
    return "." + tail[1] if len(tail) == 2 and len(tail[1]) <= 4 else default


# Default-deny file:// so a tampered/stored media_url can't become a local-file read
# (LFI/SSRF); IG media_urls are always https. The offline self-check flips this on for its
# own temp file. Only ever set True in a trusted/test context.
_ALLOW_FILE_URL = False


def _http_get(url, post_id):
    """Tier 1/2: fetch an official media_url to the cache. http(s) only (plus file:// when
    _ALLOW_FILE_URL is explicitly enabled, for offline tests) — all other schemes refused."""
    from urllib.parse import urlparse
    scheme = (urlparse(url).scheme or "").lower()
    allowed = ("http", "https", "file") if _ALLOW_FILE_URL else ("http", "https")
    if scheme not in allowed:
        raise ValueError(f"refusing media_url scheme {scheme!r} (file:// is off by default)")
    dest = os.path.join(_common.media_dir(), post_id + _ext_from(url))
    # RCA deferred: stream to a temp file then atomically rename. Writing straight to `dest` left a
    # TRUNCATED file at the real cache name if the download was interrupted mid-stream — _cached()
    # then served the partial file as a complete hit (cache poisoning). os.replace is atomic; a
    # failed download removes the temp and never publishes a partial cache entry.
    tmp = dest + ".part"
    try:
        with urllib.request.urlopen(url, timeout=30) as r, open(tmp, "wb") as f:  # noqa: S310 (own pipeline, scheme-checked)
            shutil.copyfileobj(r, f)
        os.replace(tmp, dest)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return dest


def _viral_eligible(post):
    """Tier 3 gate. Trust a caller-supplied flag; else ask the ONE shared rule.

    Conservative on failure: no decision -> not eligible, because the viral
    threshold is also the download budget (plan §11 — loosening it scales risk).
    """
    if "viral" in post:
        return bool(post["viral"])
    try:
        from ..metrics import viral  # the single shared rule — never re-implemented
        return bool(viral({"post_id": _pid(post)}).get("viral"))
    except Exception:
        return False


def _within_daily_cap():
    # ponytail: counts today's cached files by mtime — good enough for a per-day
    # budget; swap for a jobs-table tally if multiple machines ever share a cache.
    cap = int(_common.cfg("competitor_research.download.max_per_day", 20))
    today = _dt.date.today()
    n = sum(
        1 for p in glob.glob(os.path.join(_common.media_dir(), "*"))
        if not p.endswith((".txt", ".srt", ".json"))
        and _dt.date.fromtimestamp(os.path.getmtime(p)) == today
    )
    return n < cap


def _ytdlp_available():
    ytdlp = _common.cfg("competitor_research.download.ytdlp_bin") or os.path.join(_common.TOOLS, "yt-dlp")
    return os.path.exists(ytdlp) or shutil.which("yt-dlp") is not None


def _ytdlp_fetch(permalink, post_id):
    """Tier 3: vendored, throttled, logged-out yt-dlp. Returns a path or None."""
    if not (_ytdlp_available() and os.path.exists(_FETCH_SH)):
        return None  # runtime-blocked: tools not installed (plan §9.2)
    out = os.path.join(_common.media_dir(), post_id + ".%(ext)s")
    env = dict(os.environ)
    env.setdefault("SLEEP_REQUESTS", str(_common.cfg("competitor_research.download.sleep_requests", 3)))
    cookies = _common.cfg("competitor_research.download.cookies_file")  # SECONDARY account only (§11)
    if cookies:
        env["COOKIES_FILE"] = _common._abs(cookies)
    try:
        subprocess.run(["bash", _FETCH_SH, permalink, out], env=env,
                       check=True, capture_output=True, timeout=600)
    except Exception:
        return None
    return _cached(post_id)


def _hydrate(post):
    """When only a post_id was supplied, fill permalink (and competitor) from the
    latest snapshot. media_url is intentionally NOT stored, so it stays absent and
    the cascade falls to tier 3 (yt-dlp on the permalink) — the correct path for
    competitor reels. Caller-supplied fields win over stored ones."""
    if post.get("permalink") or post.get("media_url") or post.get("upload_path"):
        return post
    pid = _pid(post)
    if pid in (None, "unknown"):
        return post
    try:
        with _common.open_store() as s:
            rows = s.query(
                "SELECT permalink, competitor FROM post_snapshots "
                "WHERE post_id = ? ORDER BY fetched_at DESC LIMIT 1", (pid,))
        if rows:
            return {**rows[0], **post}
    except Exception:
        pass
    return post


def acquire_media(post, source="auto"):
    """Acquire a local media file for `post`. See module docstring for the cascade."""
    post_id = _pid(post)

    if source == "upload":
        path = post.get("upload_path") or post.get("file")
        if path and os.path.exists(path):
            return {"file": path, "status": "available", "via": "upload"}
        return {"file": None, "status": "not_found", "via": "upload",
                "reason": "no uploaded file at upload_path"}

    post = _hydrate(post)
    cached = _cached(post_id)
    if cached:
        return {"file": cached, "status": "available", "via": "cache"}

    media_url = post.get("media_url")
    if media_url:
        try:
            return {"file": _http_get(media_url, post_id), "status": "available", "via": "media_url"}
        except Exception:
            pass  # media_url expires / drops — fall through to tier 3

    permalink = post.get("permalink")
    if permalink and _viral_eligible(post):
        if not _within_daily_cap():
            return {"file": None, "status": "not_found", "via": "yt_dlp",
                    "reason": "daily download cap reached (plan §11)"}
        got = _ytdlp_fetch(permalink, post_id)
        if got:
            return {"file": got, "status": "available", "via": "yt_dlp"}
        return {"file": None, "status": "not_found", "via": "yt_dlp",
                "reason": "yt-dlp unavailable or failed — install tools (plan §9.2) or upload the file"}

    return {"file": None, "status": "not_found", "via": "none",
            "reason": "no media_url; not viral-eligible or no permalink — upload the file"}


def transcribe_batch(post):
    """One post -> acquire its media, then transcribe it. The jobs runner applies
    this per item (jobs.run), so a failed post never aborts the cascade. The
    viral-eligible gate AND the per-day download cap already live inside
    acquire_media, so this adds no new policy — it is the hook the scheduler wires
    after a refresh. No download happens in THIS build (yt-dlp/whisper are
    install-gated); it returns the acquire status so the batch stays honest.
    ponytail: thin acquire->transcribe hop; add retry/back-off only once real
    downloads run (plan §11)."""
    from .transcribe import transcribe
    got = acquire_media(post, source="auto")
    if got.get("status") != "available":
        return {"post_id": _pid(post), "status": got.get("status"),
                "reason": got.get("reason"), "via": got.get("via")}
    return transcribe(got["file"], post_id=_pid(post), source=got.get("via"))


def _self_check():
    """Read-only over the project: no network, no tool install, no video download.

    Redirects the media cache to a temp dir so it never touches the real cache.
    """
    import tempfile
    global _ALLOW_FILE_URL
    _orig_allow, _orig_media_dir = _ALLOW_FILE_URL, _common.media_dir
    _ALLOW_FILE_URL = True  # the offline check uses file:// to a temp file it owns
    tmp = tempfile.mkdtemp()
    _common.media_dir = lambda _d=tmp: _d  # isolate the cache for this run
    try:
        _self_check_body(tmp)
    finally:
        # Restore the default-deny flag + cache dir: if this check is ever called
        # in-process (not just the CLI), file:// LFI must not stay globally enabled.
        _ALLOW_FILE_URL = _orig_allow
        _common.media_dir = _orig_media_dir
    print("acquire self-check OK")


def _self_check_body(tmp):
    # upload: a real file is 'available'; a missing one is 'not_found'.
    up = os.path.join(tmp, "clip.mp4")
    open(up, "wb").write(b"\x00\x00")
    assert acquire_media({"post_id": "u1", "upload_path": up}, source="upload")["status"] == "available"
    assert acquire_media({"post_id": "u2"}, source="upload")["status"] == "not_found"

    # tier 1 via file:// exercises the real GET+save path offline.
    src = os.path.join(tmp, "src.mp4")
    open(src, "wb").write(b"\x00" * 16)
    r = acquire_media({"post_id": "t1_offline", "media_url": "file://" + src})
    assert r["status"] == "available" and r["via"] == "media_url", r
    assert os.path.exists(r["file"])

    # cache hit on the second call (one-time policy).
    assert acquire_media({"post_id": "t1_offline"})["via"] == "cache"

    # not viral-eligible + no media_url -> not_found (so UI shows Upload).
    r = acquire_media({"post_id": "nope", "permalink": ".../reel/x/", "viral": False})
    assert r["status"] == "not_found" and r["via"] == "none", r

    # viral-eligible but yt-dlp not installed -> not_found via yt_dlp (runtime-blocked).
    r = acquire_media({"post_id": "needs_dl", "permalink": ".../reel/y/", "viral": True})
    assert r["status"] == "not_found" and r["via"] == "yt_dlp", r

    # the tier-3 gate must reach the ONE shared viral rule, not a dead import.
    from ..metrics import viral as _shared_viral  # fails loudly if the path rots
    assert callable(_shared_viral)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="competitor_research.ai.acquire")
    ap.add_argument("--self-check", action="store_true", default=True)
    ap.parse_args()
    _self_check()
