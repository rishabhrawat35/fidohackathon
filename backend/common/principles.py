# node: common.principles
"""Tenant-aware editing-principles loader.

Returns the GLOBAL golden principles (principles.md — content-agnostic, all accounts) merged with
the ACTIVE account's per-tenant learnings (taste/overrides live there, never in the global file).
Called at the start of every editing process so the rules are LOADED, not just documented. Lives in
common/ (the single shared package both footage_edit and edit_studio import) and resolves every path
relative to this file, so it travels to any host. Never raises; a missing file yields empty text.
"""
import os
import pathlib
import sys

_HERE = pathlib.Path(__file__).resolve().parent              # product/src/common
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

_PRINCIPLES_MD = _HERE / "principles.md"
# per-account overlay lives beside the reel learnings (human-editable; taste stays here, not global)
_LEARNINGS_DIR = _HERE.parent / "footage_edit" / "learnings"

try:
    import config  # noqa: E402  single-source account resolver (active_account_key)
except Exception:  # pragma: no cover - standalone/offline
    config = None


def _read(p: pathlib.Path) -> str:
    try:
        return p.read_text(encoding="utf-8") if p.is_file() else ""
    except Exception:
        return ""


def _active_key(account):
    if account is not None:
        return account
    if config is None:
        return None
    try:
        return config.active_account_key()
    except Exception:
        return None


def load_principles(account=None) -> str:
    """Global golden principles + the account's per-tenant overlay, concatenated. `account` defaults
    to the active account (config.active_account_key). No account / no overlay -> global only. The
    returned text is meant to be surfaced at the START of an edit (prompt context or a printed brief).
    """
    key = _active_key(account)
    g = _read(_PRINCIPLES_MD)
    o = _read(_LEARNINGS_DIR / f"{key}.md") if key else ""
    if g and o:
        return f"{g}\n\n---\n\n# Per-account learnings ({key})\n\n{o}"
    return g or o


def process_rules():
    """The machine-checkable subset of bucket 4, as structured data (content-free). verify_media
    enforces these; this list is the single source for what 'objective process rule' means."""
    return [
        {"id": "completeness", "desc": "Never ship a partial output: frame count == expected."},
        {"id": "cfr", "desc": "Constant frame rate at the target fps."},
        {"id": "duration", "desc": "Output duration matches the intended duration."},
        {"id": "no_clip", "desc": "Audio peak < 0 dBFS (no clipping)."},
        {"id": "no_gaps", "desc": "No unintended silence gaps in the audio."},
        {"id": "size_limit", "desc": "Output within the delivery medium's size limit."},
    ]


if __name__ == "__main__":  # hermetic self-check (no network, no media)
    assert "GOLDEN EDITING PRINCIPLES" in _read(_PRINCIPLES_MD), "principles.md sentinel must load"
    assert load_principles("no_such_tenant_xyz").startswith("# GOLDEN"), "unknown tenant -> global only"
    assert isinstance(load_principles(), str)
    ids = {r["id"] for r in process_rules()}
    assert {"completeness", "cfr", "no_clip"} <= ids
    print("common.principles self-check OK")
