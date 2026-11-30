# node: common.claude
"""The ONE `claude -p` seam + ONE process-wide concurrency bound.

Every pipeline that shells out to Claude (insights, the orchestrator, and all N
content-engine runs the orchestrator fans out) goes through `run()` here, so they
share a single BoundedSemaphore and can't COLLECTIVELY blow the CLI rate limit —
one global bound across the whole process, not per-caller (plan §3.6).

Two shapes, one seam:
- plain text:  run(prompt)                      -> `claude -p` (stdin->stdout text)
- tool-using:  run(prompt, allowed_tools=[...],
                   cwd=run_dir)                  -> `claude -p --allowedTools "..."`
  the agentic path run_engine.py uses to drive the content-engine protocol chain
  (it reads protocols, calls tools/, writes artifacts in `cwd`).

Offline-safe: `available()` is False when no `claude` binary is found, so callers
keep their deterministic/offline path and self-checks never touch the network.

    from claude import run, available, max_concurrency
"""
import os
import shutil
import subprocess
import sys
import threading

_SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # product/src
if os.path.join(_SRC, "common") not in sys.path:
    sys.path.insert(0, os.path.join(_SRC, "common"))
try:
    import config
except Exception:  # pragma: no cover - config optional for the seam itself
    config = None

# Test seam: set claude.BIN to a fake binary (e.g. /bin/cat) to prove plumbing
# without the real CLI. None => probe config then PATH.
BIN = None

_DEFAULT_CONCURRENCY = 3
_DEFAULT_TIMEOUT = 120
_AGENT_TIMEOUT = 1800  # a tool-using content run is long-lived; 30 min ceiling.

_sem = None
_sem_lock = threading.Lock()


def _setting(key, default):
    try:
        v = config.setting(key, default) if config is not None else default
        return v if v is not None else default
    except Exception:
        return default


def max_concurrency():
    """Process-wide cap on in-flight `claude` calls (config common.max_concurrency)."""
    n = _setting("common.max_concurrency", _DEFAULT_CONCURRENCY)
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = _DEFAULT_CONCURRENCY
    return max(1, n)


def semaphore():
    """The ONE shared BoundedSemaphore (built once, process-wide)."""
    global _sem
    if _sem is None:
        with _sem_lock:
            if _sem is None:
                _sem = threading.BoundedSemaphore(max_concurrency())
    return _sem


def _bin():
    if BIN:
        return BIN
    cfg = _setting("common.claude_bin", None)
    if cfg:
        return cfg
    return shutil.which("claude")


def available():
    """True when a claude binary is resolvable (else callers stay offline)."""
    b = _bin()
    return bool(b and (os.path.isfile(b) or shutil.which(b)))


def run(prompt, *, allowed_tools=None, cwd=None, timeout=None, check=True):
    """Call Claude once, under the global concurrency bound. Returns stdout (str).

    allowed_tools: list of tool names -> an agentic `--allowedTools "A B C"` session
      (permission-mode bypass, non-interactive). None -> a plain text completion.
    cwd: working dir for a tool-using run (where it reads/writes artifacts).
    check: raise RuntimeError on a non-zero exit (default). False -> return stdout anyway.
    """
    b = _bin()
    if not b:
        raise RuntimeError("no `claude` binary found (set config common.claude_bin or PATH)")
    argv = [b, "-p", "--output-format", "text"]
    if allowed_tools:
        argv += ["--allowedTools", " ".join(allowed_tools),
                 "--permission-mode", "bypassPermissions"]
        timeout = timeout or _AGENT_TIMEOUT
    timeout = timeout or _DEFAULT_TIMEOUT
    with semaphore():
        r = subprocess.run(argv, input=prompt, capture_output=True, text=True,
                           cwd=cwd, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"claude exited {r.returncode}: {(r.stderr or '').strip()[:500]}")
    out = (r.stdout or "").strip()
    # A non-zero exit under check=False (e.g. a rate-limit/API/overload error) prints
    # to stderr, which was otherwise dropped on the floor — leaving callers that keep
    # only the tail (drive_live -> driver_tail) with a blank and an undiagnosable fail.
    # Surface the exit code + stderr tail so the REAL reason can be persisted.
    if not check and r.returncode != 0:
        out = (out + f"\n[claude exited {r.returncode}] "
               f"{(r.stderr or '').strip()[:500]}").strip()
    return out


def _self_check():
    # 1. semaphore is the configured, process-wide BoundedSemaphore (built once).
    s = semaphore()
    assert s is semaphore(), "semaphore must be a singleton"
    # 2. plumbing: fake the binary with a wrapper that ignores argv and echoes stdin
    #    -> stdout, proving the prompt round-trips through run() under the semaphore.
    #    No real CLI, no network.
    import stat
    import tempfile
    fake = os.path.join(tempfile.mkdtemp(), "fakeclaude")
    with open(fake, "w") as f:
        f.write("#!/bin/sh\nexec cat\n")
    os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
    global BIN
    BIN = fake
    try:
        assert available() is True
        out = run("hello orchestrator")
        assert out == "hello orchestrator", repr(out)
        # concurrency bound actually gates: with N permits, the (N+1)th acquire blocks.
        n = max_concurrency()
        held = [semaphore().acquire(blocking=False) for _ in range(n)]
        assert all(held), "should grant exactly max_concurrency permits"
        assert semaphore().acquire(blocking=False) is False, "N+1th must block"
        for _ in range(n):
            semaphore().release()
    finally:
        BIN = None
    print(f"common.claude self-check OK (concurrency={max_concurrency()})")


if __name__ == "__main__":
    _self_check()
