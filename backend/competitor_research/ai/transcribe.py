# node: instagram.research.ai
"""transcribe — the TRANSCRIBE stage (plan §13 component 2).

Takes ANY local media file and runs LOCAL whisper.cpp (offline, free, no cloud,
plan §6). It knows nothing about where the file came from, so a manually
uploaded file skips acquire and comes straight here. The vendored call path
(ffmpeg -> 16kHz mono WAV -> whisper.cpp -> .txt/.srt) lives in tools/transcribe.sh.

Default model is MULTILINGUAL (ggml-small/medium, plan §14 Language) so Hindi+
English and other code-mixed audio transcribe correctly; the model is
configurable per account via config competitor_research.whisper.model, and the
language via competitor_research.whisper.language (unset -> whisper auto-detects).

On success it upserts the `transcripts` row (latest wins, keyed by post_id) and
returns {"post_id", "text", "srt_path", "lang", "source"}.

TOOL-INSTALL GATED (plan §9.2): whisper.cpp and its model are NOT installed here.
When the binary or model is absent, transcribe returns status "runtime_blocked"
and writes nothing, so every caller degrades gracefully (plan §13/§14) — the
download/transcribe wiring is real, only the install is pending the user.

CLI (self-check): python -m competitor_research.ai.transcribe
"""
import argparse
import os
import subprocess

from . import _common
from ..store.store import now_iso

_TRANSCRIBE_SH = os.path.join(_common.TOOLS, "transcribe.sh")


def _whisper_bin():
    import shutil
    # 1) explicit config path, 2) vendored old-layout binary, 3) known names on PATH.
    cand = _common.cfg("competitor_research.whisper.bin")
    if cand:
        if os.path.exists(cand):
            return cand
        w = shutil.which(os.path.basename(cand))
        if w:
            return w
    vend = os.path.join(_common.TOOLS, "whisper.cpp", "main")
    if os.path.exists(vend):
        return vend
    # Homebrew whisper.cpp installs "whisper-cli"; older builds used "whisper-cpp"/"main".
    for name in ("whisper-cli", "whisper-cpp", "whisper", "main"):
        w = shutil.which(name)
        if w:
            return w
    return None


def _model_path(model):
    p = _common.cfg("competitor_research.whisper.model_path")
    if p:
        return _common._abs(p)
    return os.path.join(_common.MODELS, model + ".bin")


def _blocked(reason, lang):
    return {"post_id": None, "text": None, "srt_path": None, "lang": lang,
            "source": "whisper", "status": "runtime_blocked", "reason": reason}


def transcribe(file, lang=None, source="upload", post_id=None):
    """Transcribe one local media file. `source`/`post_id` are recorded, not required.

    `source` is the acquisition origin for the transcripts row
    ('media_url'|'yt_dlp'|'upload'); `post_id` links the transcript to its post
    (omit for an ad-hoc file). Returns the transcript dict, or a runtime_blocked
    dict when the local tools are not yet installed.
    """
    lang = lang or _common.cfg("competitor_research.whisper.language")  # None -> auto-detect
    model = _common.cfg("competitor_research.whisper.model", "ggml-small")

    whisper = _whisper_bin()
    model_file = _model_path(model)
    if not whisper or not os.path.exists(model_file):
        return _blocked(
            "whisper.cpp binary or model not vendored (%s / %s) — run the installer (plan §9.2)"
            % (whisper or "no binary", model_file), lang)
    if not os.path.exists(file):
        return {**_blocked("input file not found: " + file, lang), "status": "not_found"}

    out_base = os.path.splitext(file)[0]
    try:
        subprocess.run(
            ["bash", _TRANSCRIBE_SH, file, model_file, out_base, lang or "auto"],
            check=True, capture_output=True, timeout=1800,
            env={**os.environ, "WHISPER_BIN": whisper,
                 "FFMPEG_BIN": _common.cfg("competitor_research.ffmpeg_bin", "ffmpeg")},
        )
    except Exception as e:  # ffmpeg/whisper failure — degrade, never crash the batch
        return _blocked("transcription failed: " + str(e), lang)

    txt_path, srt_path = out_base + ".txt", out_base + ".srt"
    text = open(txt_path, encoding="utf-8").read().strip() if os.path.exists(txt_path) else ""

    row = {"post_id": post_id, "source": source, "text": text,
           "srt_path": srt_path if os.path.exists(srt_path) else None,
           "lang": lang, "created_at": now_iso()}
    if post_id:  # ad-hoc files (no post) transcribe without touching the store
        with _common.open_store() as s:
            s.upsert("transcripts", row)
    return {"post_id": post_id, "text": text, "srt_path": row["srt_path"],
            "lang": lang, "source": source, "status": "ok"}


def _self_check():
    """Read-only: asserts graceful degradation without installing whisper."""
    import tempfile
    # No tools installed in this build -> runtime_blocked, nothing written.
    f = os.path.join(tempfile.mkdtemp(), "clip.mp4")
    open(f, "wb").write(b"\x00")
    r = transcribe(f)
    assert r["status"] in ("runtime_blocked", "ok"), r
    if r["status"] == "runtime_blocked":
        assert r["text"] is None and r["post_id"] is None
    # Missing file is reported, not crashed, when (hypothetically) tools exist.
    r2 = transcribe("/no/such/file.mp4")
    assert r2["status"] in ("runtime_blocked", "not_found"), r2
    print("transcribe self-check OK (runtime-blocked pending tool install — plan §9.2)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="competitor_research.ai.transcribe")
    ap.add_argument("--self-check", action="store_true", default=True)
    ap.parse_args()
    _self_check()
