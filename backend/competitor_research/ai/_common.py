# node: instagram.research.ai
"""Shared plumbing for the AI layer: config access, paths, lazy store.

Kept tiny on purpose — acquire, transcribe and hooks all need the same config
reader and the same vendored-tool/media paths, so they live in one place rather
than being copy-pasted three times. No business logic here.
"""
import os
import sys

_HERE = os.path.abspath(__file__)
AI_DIR = os.path.dirname(_HERE)                       # .../competitor_research/ai
PKG = os.path.dirname(AI_DIR)                          # .../competitor_research
_SRC = os.path.dirname(os.path.dirname(PKG))           # product/src
TOOLS = os.path.join(AI_DIR, "tools")                  # vendored whisper.cpp / yt-dlp
MODELS = os.path.join(AI_DIR, "models")                # vendored ggml-*.bin

# Reuse the single-source config (same path trick the store uses); degrade to
# defaults when config is absent so every self-check runs with zero config.
sys.path.insert(0, os.path.join(_SRC, "common"))
try:
    import config as _config  # noqa: E402
except Exception:  # pragma: no cover
    _config = None


def cfg(path, default=None):
    """Read a dotted competitor_research setting, falling back to `default`."""
    if _config is None:
        return default
    v = _config.setting(path, default)
    return default if v is None else v


def _abs(path):
    """Make a config-relative path absolute against the repo root."""
    if path and not os.path.isabs(path) and _config is not None:
        return os.path.join(_config.REPO_ROOT, path)
    return path


def media_dir():
    """Per-account media cache (D2): .status/<account>/media/. The per-day download
    cap globs this dir, so scoping it keeps each influencer's budget separate."""
    base = _abs(cfg("competitor_research.download.dir")) or \
        os.path.join(PKG, ".status", "media")
    try:
        import config
        base = config.account_scoped(base)
    except Exception:
        pass
    os.makedirs(base, exist_ok=True)
    return base


def open_store():
    """Open the shared store. Imported lazily so tool-less self-checks don't need it."""
    from ..store.store import open_store as _open  # local import: avoids import cost on CLI help
    return _open()
