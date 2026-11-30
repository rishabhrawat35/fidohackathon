# node: edit_studio.web.uploads
"""Per-account upload store for Edit Studio brief bundles.

PORTABILITY CONTRACT (the whole point of this module): a Build's input carries uploaded-asset REFS
— opaque ids — never an absolute laptop path. A path won't exist on another machine; a ref resolves
to a file under the account's own assets dir (beside the account DB, like outputs already go to
Drive), so the same brief replays anywhere the account's store lives.

    ref = save(account, "me.mp4", data)["ref"]      # -> "ab12….mp4"  (portable)
    path = path_for(account, ref)                    # -> abs path, server-side only, traversal-proof

`ref` is a single filename (uuid + original extension); it NEVER contains a path separator, so a
resolved ref is always inside the account's uploads dir — a crafted ref is a miss, not an escape.

    python -m edit_studio.web.uploads     # assert-based self-check (offline, tmp dir)
"""
from __future__ import annotations

import os
import pathlib
import re
import uuid

from edit_studio.registry import store as store_mod

# Keep the input surface to what normalize() handles: video → transcript, image → OCR.
_VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff"}
_ALLOWED_EXTS = _VIDEO_EXTS | _IMAGE_EXTS
_MAX_BYTES = 200 * 1024 * 1024          # 200 MB — a short self-shot clip, not a feature film
_REF_RE = re.compile(r"[0-9a-f]{32}\.[A-Za-z0-9]{1,12}")   # uuid4 hex + a sane extension


def uploads_dir(account=None) -> pathlib.Path:
    """<account-db-dir>/uploads/ — the per-account assets dir, beside the DB (same tenancy as outputs)."""
    d = pathlib.Path(os.path.dirname(store_mod.default_db_path(account))) / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def kind_for(name: str) -> str:
    """normalize() dispatch kind for an uploaded file, by extension. 'video' | 'image' | 'other'."""
    ext = os.path.splitext(name or "")[1].lower()
    if ext in _VIDEO_EXTS:
        return "video"
    if ext in _IMAGE_EXTS:
        return "image"
    return "other"


def save(account, filename: str, reader, *, max_bytes: int = _MAX_BYTES) -> dict:
    """Store one upload under the account's uploads dir; return a PORTABLE ref (no laptop path).

    `reader` is bytes OR any object with .read(n) (FastAPI's UploadFile.file). The ext is taken from
    `filename` and validated against the allow-list; the stored name is uuid4+ext so two uploads of
    `me.mp4` never collide and the ref carries no user-controlled path component.
    """
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in _ALLOWED_EXTS:
        raise ValueError(f"unsupported file type {ext or '(none)'}; allowed: {', '.join(sorted(_ALLOWED_EXTS))}")
    ref = f"{uuid.uuid4().hex}{ext}"
    dest = uploads_dir(account) / ref
    written = 0
    try:
        with open(dest, "wb") as out:
            if isinstance(reader, (bytes, bytearray)):
                if len(reader) > max_bytes:
                    raise ValueError(f"file exceeds {max_bytes // (1024 * 1024)} MB cap")
                out.write(reader)
                written = len(reader)
            else:
                while True:
                    chunk = reader.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > max_bytes:
                        raise ValueError(f"file exceeds {max_bytes // (1024 * 1024)} MB cap")
                    out.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)       # never leave a half-written / oversized file behind
        raise
    return {"ref": ref, "name": os.path.basename(filename or ref), "kind": kind_for(filename or ref),
            "bytes": written}


def path_for(account, ref: str) -> str:
    """Resolve a portable ref back to the local file for the worker to read. Traversal-proof: a ref
    must match the uuid+ext shape (no separators), so the join can't leave the uploads dir. Raises
    FileNotFoundError for an unknown/crafted ref."""
    if not ref or not _REF_RE.fullmatch(ref):
        raise FileNotFoundError(f"bad upload ref {ref!r}")
    p = uploads_dir(account) / ref
    if not p.is_file():
        raise FileNotFoundError(f"unknown upload ref {ref!r}")
    return str(p)


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    import tempfile
    tmp = tempfile.mkdtemp()
    # Point the store's db dir at tmp so uploads_dir lands under it (no config needed).
    orig = store_mod.default_db_path
    store_mod.default_db_path = lambda account=None: os.path.join(tmp, account or "default", "edit_studio.db")
    try:
        acct = "acct_up"
        # 1. a saved video returns a portable ref (uuid+ext, no path), resolves back, kind=video.
        rec = save(acct, "My Clip.mp4", b"\x00\x00video-bytes")
        assert _REF_RE.fullmatch(rec["ref"]) and rec["kind"] == "video", rec
        assert "/" not in rec["ref"] and ".." not in rec["ref"], "ref must be a bare filename"
        back = path_for(acct, rec["ref"])
        assert os.path.isfile(back) and tmp in back, back

        # 2. an image via a file-like reader (UploadFile.file shape) round-trips, kind=image.
        import io
        rec2 = save(acct, "graph.PNG", io.BytesIO(b"PNGDATA"))
        assert rec2["kind"] == "image" and open(path_for(acct, rec2["ref"]), "rb").read() == b"PNGDATA"

        # 3. portability + tenancy: another account can't resolve this ref (its dir, miss not escape).
        try:
            path_for("other_acct", rec["ref"])
            assert False, "a ref is account-scoped"
        except FileNotFoundError:
            pass

        # 4. traversal / crafted refs are a FileNotFoundError, never a path escape.
        for bad in ["../../etc/passwd", "a/b.mp4", "..", "nope.mp4", ""]:
            try:
                path_for(acct, bad)
                assert False, f"bad ref must raise: {bad!r}"
            except FileNotFoundError:
                pass

        # 5. a disallowed type is refused up front (no file written).
        try:
            save(acct, "evil.exe", b"x")
            assert False, "disallowed ext must raise"
        except ValueError:
            pass

        # 6. the size cap trips and leaves nothing behind.
        before = len(os.listdir(uploads_dir(acct)))
        try:
            save(acct, "big.mp4", b"x" * 50, max_bytes=10)
            assert False, "oversized must raise"
        except ValueError:
            pass
        assert len(os.listdir(uploads_dir(acct))) == before, "oversized upload must not persist"
    finally:
        store_mod.default_db_path = orig
    print("edit_studio.web.uploads self-check: OK (portable ref, resolve, tenancy, traversal, caps)")


if __name__ == "__main__":
    _self_check()
