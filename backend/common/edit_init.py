# node: common.edit_init
"""edit_init(account) — the one call that opens any editing process.

Returns the global golden principles + the active account's learnings, for the editor (or a
hand-built composite-reel builder, or an agent) to LOAD at the start of an edit so the rules are in
hand before the first decision. Thin, never-raising wrapper over common.principles.load_principles.

Convention for every editing process: call edit_init(account) first; call
common.verify_media.verify_output(...) on the finished file before it ships.
"""
import pathlib
import sys

_HERE = pathlib.Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    import principles
except Exception:  # pragma: no cover
    principles = None


def edit_init(account=None) -> str:
    """Global + per-tenant editing principles to load at the start of an edit. Never raises."""
    if principles is None:
        return ""
    try:
        return principles.load_principles(account)
    except Exception:
        return ""


if __name__ == "__main__":
    s = edit_init("no_such_tenant_xyz")
    assert isinstance(s, str) and "GOLDEN" in s
    print("common.edit_init self-check OK")
