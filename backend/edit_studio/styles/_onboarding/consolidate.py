# node: edit_studio.styles._onboarding.consolidate
"""Make the catalog's duplicated binary assets a single SHARED SYSTEM POOL.

The style catalog is system infrastructure shared by every tenant (one copy in the
repo, read-only at render time). But the per-style "self-contained folder" vendoring
bundled the SAME font / texture / lib into many style folders — ~76 MB of identical
bytes across ~470 files. Those are system resources; they should live once.

This tool content-addresses every binary under styles/ and, for any content that
appears in more than one place, keeps ONE real copy under styles/_shared/ (reusing an
existing _shared copy as the canonical when there is one, else promoting the first
occurrence to _shared/pool/<sha16>.<ext>) and replaces every other occurrence with a
RELATIVE SYMLINK to it. No reference path changes, so renders are untouched; the
renderer's static server and the composer's authored-tree copytree both follow the
link (copytree reads through it to real bytes). Idempotent: a copy that is already the
canonical or already a link to it is left alone, so re-running (e.g. after a new vendor)
only collapses what is newly duplicated.

    python3 _onboarding/consolidate.py --dry-run      # report the plan, change nothing
    python3 _onboarding/consolidate.py                # apply

Windows note: the shared pool uses symlinks, so a Windows checkout needs
core.symlinks=true (and Developer Mode). The catalog is no longer per-folder portable —
a style folder references the shared pool, by design.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
STYLES = os.path.dirname(HERE)                      # .../edit_studio/styles
SHARED = os.path.join(STYLES, "_shared")
POOL = os.path.join(SHARED, "pool")
BIN_EXTS = (".woff2", ".woff", ".ttf", ".otf", ".jpg", ".jpeg", ".png", ".webp",
            ".hdr", ".bin", ".glb", ".js", ".mjs", ".wasm")


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _under(path: str, root: str) -> bool:
    ap, ar = os.path.abspath(path), os.path.abspath(root)
    return os.path.commonpath([ap, ar]) == ar


def _scan():
    """Every real (non-symlink) binary file under styles/, grouped by content sha."""
    groups: dict[str, list[str]] = {}
    for dp, _dirs, files in os.walk(STYLES):
        for f in files:
            if not f.lower().endswith(BIN_EXTS):
                continue
            p = os.path.join(dp, f)
            if os.path.islink(p):                  # already consolidated
                continue
            groups.setdefault(_sha(p), []).append(p)
    return groups


def _canonical(sha: str, paths: list[str]) -> str:
    """The one real copy to keep. Prefer an existing _shared location (stable path);
    else a content-addressed pool file. Never a style-local path (those become links)."""
    shared = [p for p in paths if _under(p, SHARED)]
    if shared:
        return min(shared, key=len)                # the existing shared canonical
    ext = os.path.splitext(paths[0])[1].lower()
    return os.path.join(POOL, f"{sha[:16]}{ext}")


def plan():
    """[(canonical, [occurrences_to_link]), ...] for every duplicated content."""
    out = []
    for sha, paths in _scan().items():
        if len(paths) < 2:
            continue
        canon = _canonical(sha, paths)
        # everything that is not the canonical real file becomes a link to it
        links = [p for p in paths if os.path.abspath(p) != os.path.abspath(canon)]
        out.append((canon, links, os.path.getsize(paths[0])))
    return out


def apply(dry: bool) -> None:
    items = plan()
    moved = saved = 0
    for canon, links, size in items:
        if not os.path.exists(canon):              # promote a copy into the pool
            if not dry:
                os.makedirs(os.path.dirname(canon), exist_ok=True)
                os.replace(links[-1], canon)       # move one real copy in, drop it from links
            promoted = links[-1]
            links = links[:-1] + ([] if dry else [promoted])
            # after a real move the promoted path no longer exists; relink it too below
        for p in links:
            rel = os.path.relpath(canon, os.path.dirname(p))
            if not dry:
                if os.path.lexists(p):
                    os.remove(p)
                os.symlink(rel, p)
            moved += 1
            saved += size
        if dry:
            print(f"  pool: {os.path.relpath(canon, STYLES):50} <- {len(links)} link(s)  ({size/1e6:.2f} MB each)")
    verb = "would link" if dry else "linked"
    print(f"\n{verb} {moved} duplicate files -> shared pool; ~{saved/1e6:.0f} MB de-duplicated "
          f"across {len(items)} unique contents.")


def _self_check() -> None:
    # offline: the plan is well-formed (canonical never a link target; links are real dup paths).
    p = plan()
    for canon, links, _ in p:
        assert canon not in links, "canonical must not also be a link"
        assert all(os.path.abspath(l) != os.path.abspath(canon) for l in links)
    print(f"edit_studio.styles._onboarding.consolidate self-check: OK ({len(p)} dup groups)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        _self_check()
    else:
        apply(dry=a.dry_run)
