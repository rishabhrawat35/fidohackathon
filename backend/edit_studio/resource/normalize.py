# node: edit_studio.resource
"""normalize(resource) — W8 dispatch. Turns a raw input into the form the composer reads.

ONE entrypoint, dispatched on `resource["kind"]`:

  video       → transcript + timecodes   (REUSES competitor_research.ai.transcribe — whisper.cpp)
  link        → scraped article text      (REUSES the trend_radar fetch pattern: urllib + UA)
  screenshots → OCR per image             (tesseract if on PATH, else runtime_blocked seam)
  script      → parsed beats              (stdlib — split on blank lines / numbered lines)
  footage     → the canonical frame store (framestore.build_frame_store — fixed ffmpeg chain)

The return value is a plain dict assigned to `ComposerInput.normalized_resource`. Heavy/external
stages (transcribe, scrape, ocr, build_store) are injectable seams so the self-check runs offline
with fixtures. A real FAILURE (unknown kind, decode/fetch error) routes to the Error Log via
common.obs and raises `NormalizationError` — the caller (build.py) settles the job `failed`, matching
the rest of the system. A tool that is merely not installed degrades to a `runtime_blocked` status in
the result (never an exception), exactly like the transcribe/acquire stages it reuses.

    python -m edit_studio.resource.normalize       # assert-based self-check (offline, fixtures)
"""
from __future__ import annotations

import html.parser
import os
import re
import shutil
import subprocess
import urllib.request

# Reuse the trend_radar fetch convention (a plain UA so feeds/pages don't 403 a bare urllib).
_UA = "Mozilla/5.0 (compatible; edit-studio-resource/1.0)"


class NormalizationError(Exception):
    """A real normalization failure (not a missing-tool degrade). Captured to the Error Log before
    it is raised; the caller marks the job failed."""


# --------------------------------------------------------------------------- default (real) seams
def _default_transcribe(path: str, *, account=None) -> dict:
    """video → transcript. Reuses competitor_research's local whisper.cpp pipeline verbatim."""
    from competitor_research.ai.transcribe import transcribe
    return transcribe(path)


def _default_scrape(url: str, *, account=None) -> dict:
    """link → readable text. Fetch (trend_radar UA convention) then strip tags with stdlib HTMLParser
    (no new dependency — ponytail: HTMLParser is enough for article text)."""
    scheme = (url.split(":", 1)[0] or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"refusing link scheme {scheme!r} (http/https only)")
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 (scheme-checked above)
        charset = resp.headers.get_content_charset() or "utf-8"
        raw = resp.read().decode(charset, "replace")
    title, text = _html_to_text(raw)
    return {"title": title, "text": text}


def _default_ocr(path: str, *, account=None) -> dict:
    """screenshots → text. Shell to `tesseract` if present; else a runtime_blocked degrade (like the
    transcribe/acquire tool-install gates). Keeps the seam real without pinning an OCR dependency."""
    tess = shutil.which("tesseract")
    if not tess:
        return {"text": "", "status": "runtime_blocked", "reason": "tesseract not installed"}
    r = subprocess.run([tess, path, "stdout"], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"tesseract failed on {path}: {r.stderr.strip()[:200]}")
    return {"text": r.stdout.strip(), "status": "ok"}


def _default_build_store(clips, out_dir, *, account=None) -> dict:
    from edit_studio.resource import framestore
    return framestore.build_frame_store(clips, out_dir, account=account)


# --------------------------------------------------------------------------- helpers
class _Stripper(html.parser.HTMLParser):
    _SKIP = {"script", "style", "head", "nav", "footer", "noscript", "svg"}

    def __init__(self):
        super().__init__()
        self._chunks: list[str] = []
        self._skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if not self._skip and data.strip():
            self._chunks.append(data.strip())

    def text(self) -> str:
        return re.sub(r"\s+\n", "\n", "\n".join(self._chunks)).strip()


def _html_to_text(raw: str) -> tuple[str, str]:
    p = _Stripper()
    p.feed(raw)
    return p.title.strip(), p.text()


_SRT_TS = re.compile(r"(\d\d):(\d\d):(\d\d)[,.](\d\d\d)")


def _srt_seconds(m: re.Match) -> float:
    h, mm, s, ms = (int(g) for g in m.groups())
    return h * 3600 + mm * 60 + s + ms / 1000.0


def parse_srt(path: str) -> list[dict]:
    """[{t0, t1, text}] from a whisper .srt. The composer uses these timecodes to beat-lock
    captions/motion to the narration (contract §2 text-timed spectrum)."""
    if not path or not os.path.exists(path):
        return []
    out: list[dict] = []
    block: list[str] = []
    for line in open(path, encoding="utf-8").read().splitlines() + [""]:
        if line.strip():
            block.append(line)
            continue
        if block:
            ts = [m for m in (_SRT_TS.search(l) for l in block) if m]
            arrow = next((l for l in block if "-->" in l), "")
            times = _SRT_TS.findall(arrow)
            if len(times) >= 2:
                t0 = _srt_seconds(_SRT_TS.search(arrow))
                t1 = _srt_seconds(list(_SRT_TS.finditer(arrow))[1])
                txt = " ".join(l for l in block if "-->" not in l and not l.strip().isdigit())
                out.append({"t0": round(t0, 3), "t1": round(t1, 3), "text": txt.strip()})
            block = []
    return out


def _parse_beats(script: str) -> list[dict]:
    """script → beats. A beat is a paragraph (blank-line separated) or a numbered/bulleted line.
    Stdlib only — the composer maps beats to on-screen cards/segments."""
    # Break on a blank line OR a newline that starts a numbered / bulleted item (so a list packed
    # into one paragraph still becomes one beat per item).
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=\s*(?:\d+[.)]|[-*•]))", script) if p.strip()]
    return [{"i": i, "text": re.sub(r"^\s*(?:\d+[.)]|[-*•])\s*", "", p)} for i, p in enumerate(paras)]


# --------------------------------------------------------------------------- the entrypoint
def normalize(resource: dict, *, out_dir: str | None = None, account: str | None = None,
              transcribe=None, scrape=None, ocr=None, build_store=None) -> dict:
    """Normalize ONE resource into the composer's `normalized_resource` dict.

    `resource` = {"kind": video|link|screenshots|script|footage, ...kind-specific}. The heavy stages
    are injectable (default = the real reused pipelines). Returns a dict carrying `kind` + the
    normalized payload. Raises NormalizationError (after obs-capturing) on a real failure."""
    kind = (resource or {}).get("kind")
    transcribe = transcribe or _default_transcribe
    scrape = scrape or _default_scrape
    ocr = ocr or _default_ocr
    build_store = build_store or _default_build_store
    try:
        if kind == "video":
            path = resource.get("path") or resource.get("file")
            if not path:
                raise ValueError("video resource needs a local 'path'")
            tr = transcribe(path, account=account)
            return {
                "kind": "video", "text": tr.get("text") or "",
                "segments": parse_srt(tr.get("srt_path")),
                "srt_path": tr.get("srt_path"), "lang": tr.get("lang"),
                "status": tr.get("status", "ok"),
            }
        if kind == "link":
            url = resource.get("url")
            if not url:
                raise ValueError("link resource needs a 'url'")
            sc = scrape(url, account=account)
            return {"kind": "link", "url": url, "title": sc.get("title", ""),
                    "text": sc.get("text", ""), "status": "ok"}
        if kind == "screenshots":
            paths = resource.get("paths") or ([resource["path"]] if resource.get("path") else [])
            if not paths:
                raise ValueError("screenshots resource needs 'paths'")
            pages = []
            for p in paths:
                res = ocr(p, account=account)
                pages.append({"path": p, "text": res.get("text", ""),
                              "status": res.get("status", "ok")})
            status = "ok" if all(pg["status"] == "ok" for pg in pages) else "runtime_blocked"
            return {"kind": "screenshots", "pages": pages, "status": status}
        if kind == "script":
            text = resource.get("text") or resource.get("script") or ""
            if not text.strip():
                raise ValueError("script resource needs non-empty 'text'")
            return {"kind": "script", "beats": _parse_beats(text), "status": "ok"}
        if kind == "footage":
            clips = resource.get("clips")
            if not clips:
                raise ValueError("footage resource needs 'clips' [{clip, src, license?}]")
            dest = out_dir or resource.get("out_dir")
            if not dest:
                raise ValueError("footage normalization needs an out_dir (where assets/ is written)")
            store = build_store(clips, dest, account=account)
            return {"kind": "footage", **store}
        raise ValueError(f"unknown resource kind {kind!r}")
    except NormalizationError:
        raise
    except Exception as e:  # noqa: BLE001 — the normalization trust boundary (contract §3)
        from common import obs
        obs.capture("edit_studio",
                    f"resource normalize failed (kind={kind!r}): {type(e).__name__}: {e}",
                    location="edit_studio.resource.normalize.normalize", account=account)
        raise NormalizationError(f"normalize failed for kind={kind!r}: {e}") from e


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    # script: real stdlib parse — paragraphs and numbered lists both become beats.
    r = normalize({"kind": "script", "text": "Hook line.\n\n1. first point\n2. second point"})
    assert r["kind"] == "script" and [b["text"] for b in r["beats"]] == \
        ["Hook line.", "first point", "second point"], r

    # video: stub transcribe with a fixture .srt → transcript + parsed timecodes.
    import tempfile
    srt = os.path.join(tempfile.mkdtemp(), "t.srt")
    open(srt, "w").write(
        "1\n00:00:00,000 --> 00:00:01,500\nHello world\n\n"
        "2\n00:00:01,500 --> 00:00:03,000\nSecond line\n")
    fake_tr = lambda p, account=None: {"text": "Hello world Second line", "srt_path": srt,
                                       "lang": "en", "status": "ok"}
    rv = normalize({"kind": "video", "path": "/x.mp4"}, transcribe=fake_tr)
    assert rv["segments"] == [{"t0": 0.0, "t1": 1.5, "text": "Hello world"},
                              {"t0": 1.5, "t1": 3.0, "text": "Second line"}], rv["segments"]
    assert rv["text"].startswith("Hello"), rv

    # link: stub scrape (and prove the stdlib HTML→text stripper on a real snippet).
    title, text = _html_to_text(
        "<html><head><title>T</title></head><body><script>junk()</script>"
        "<p>Real body text.</p><style>x{}</style></body></html>")
    assert title == "T" and text == "Real body text.", (title, text)
    rl = normalize({"kind": "link", "url": "https://e.com"},
                   scrape=lambda u, account=None: {"title": "T", "text": "Real body text."})
    assert rl["kind"] == "link" and rl["text"] == "Real body text.", rl

    # screenshots: stub OCR; a runtime_blocked tool degrades (status), never raises.
    rs = normalize({"kind": "screenshots", "paths": ["a.png", "b.png"]},
                   ocr=lambda p, account=None: {"text": "seen " + p, "status": "ok"})
    assert [pg["text"] for pg in rs["pages"]] == ["seen a.png", "seen b.png"], rs
    rs2 = normalize({"kind": "screenshots", "paths": ["a.png"]},
                    ocr=lambda p, account=None: {"text": "", "status": "runtime_blocked"})
    assert rs2["status"] == "runtime_blocked", rs2

    # footage: stub the frame store (determinism is proven in framestore._self_check).
    rf = normalize({"kind": "footage", "clips": [{"clip": "a", "src": "/v.mp4", "license": "CC0"}]},
                   out_dir="/tmp/x",
                   build_store=lambda clips, out, account=None: {
                       "frame_store_ref": "cas://frames/sha256-deadbeef", "frames_manifest": {"a": {}},
                       "prep_chain": "fixed", "fps_src": {"a": 25}, "sources": "/tmp/x/SOURCES.jsonl"})
    assert rf["kind"] == "footage" and rf["frame_store_ref"].startswith("cas://"), rf

    # failure routing: an unknown kind obs-captures then raises NormalizationError.
    import sys
    import types as _types
    captured = []
    fake_obs = _types.ModuleType("common.obs")
    fake_obs.capture = lambda *a, **k: captured.append((a, k))
    saved = sys.modules.get("common.obs")
    sys.modules["common.obs"] = fake_obs
    try:
        raised = False
        try:
            normalize({"kind": "nope"})
        except NormalizationError:
            raised = True
        assert raised and captured, ("failure must capture + raise", captured)
        # a missing required field is also a captured failure (not a silent empty result).
        captured.clear()
        try:
            normalize({"kind": "video"})  # no path
        except NormalizationError:
            pass
        assert captured, "missing-field failure must be captured"
    finally:
        if saved is not None:
            sys.modules["common.obs"] = saved
        else:
            sys.modules.pop("common.obs", None)

    print("edit_studio.resource.normalize self-check: OK (5 kinds dispatch + failure captured)")


if __name__ == "__main__":
    _self_check()
