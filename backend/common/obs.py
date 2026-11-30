# node: common.obs
"""Observability bridge — the one safe entry point any module/thread uses to record a failure
in the global Error Log.

WHY this exists: the Error Log (errlog) captures RAISED exceptions on the request thread and
client-logged UI errors. But much of the system fails in ways that escape that:
  - GRACEFUL soft-failures returned as data (res['valid']=False, render_error, drive_error, a
    failed ask) never raise;
  - work in BACKGROUND THREADS (scheduler workers, thread pools) raises off the request path,
    where the app's handler can't see it.
Those are exactly the operationally-important failures (nothing built, nothing hosted, nothing
posted). This bridge lets any of them record themselves.

It lazy-imports errlog and NEVER raises — observability must not crash the thing it observes.
It lives in `common/` so every module imports it cleanly, without errlog having to move out of
the web layer it was built in.
"""
import contextlib


def capture(area, message, *, klass="flow", severity="error", account=None, location=None, stack=None):
    """Record one failure in the global Error Log. Safe: returns a fingerprint or None, never raises.
    `klass` is one of errlog's classes (system/flow/ui_react/backend/network); invalid → 'system'.
    `stack` is an optional traceback string — pass traceback.format_exc() so a background-worker
    failure stores WHERE it broke, not just the message (makes RCA a lookup, not a reproduction)."""
    try:
        from competitor_research.web.errlog import capture as _cap
    except Exception:
        return None
    try:
        return _cap(area, klass, severity, str(message)[:2000], stack=stack,
                    location=location, account=account)
    except Exception:
        return None


@contextlib.contextmanager
def guard(area, *, account=None, location=None, reraise=True):
    """Capture any exception raised inside a background-worker body (where the request-path handler
    can't reach), then optionally re-raise. Use around a thread target / pool task:

        with obs.guard("story_studio", location="scheduler._work", account=key):
            ...worker body...
    """
    try:
        yield
    except BaseException as e:                       # noqa: BLE001 - boundary of a detached worker
        capture(area, f"{type(e).__name__}: {e}", account=account, location=location)
        if reraise:
            raise


def _self_check():
    # capture is safe even when errlog is unreachable (returns None, never raises).
    import sys
    import types as _types
    # force the errlog import to fail and confirm capture swallows it.
    bad = _types.ModuleType("competitor_research.web.errlog")
    saved = sys.modules.get("competitor_research.web.errlog")
    sys.modules["competitor_research.web.errlog"] = bad   # no `capture` attr -> ImportError path
    try:
        assert capture("x", "msg") is None
    finally:
        if saved is not None:
            sys.modules["competitor_research.web.errlog"] = saved
        else:
            sys.modules.pop("competitor_research.web.errlog", None)
    # guard captures then re-raises (default), and can also swallow.
    seen = {}
    import unittest.mock as mock
    with mock.patch.object(sys.modules[__name__], "capture",
                           lambda area, message, **k: seen.update(area=area, message=message)):
        try:
            with guard("story_studio", location="L"):
                raise ValueError("boom")
            raised = False
        except ValueError:
            raised = True
        assert raised and seen["area"] == "story_studio" and "boom" in seen["message"], seen
        seen.clear()
        with guard("asks", reraise=False):
            raise KeyError("quiet")
        assert seen["area"] == "asks", "guard(reraise=False) must still capture"
    print("obs self-check OK (capture safe-on-failure + guard capture/re-raise)")


if __name__ == "__main__":
    _self_check()
