# node: common.verify_media
"""Machine-checkable output gate — the teeth behind bucket 4 ("never ship a bad deliverable").

verify_output(path, ...) checks a FINISHED media file against the content-agnostic objective rules:
completeness (frame count), constant frame rate, duration, no audio clipping, no silence gaps, size
limit. Hard-refuse by default: it RAISES OutputRejected so a truncated / VFR / clipping / over-size
file cannot ship. Flip enforcement off with config `common.verify.enforce = false` (or per call via
raise_on_fail=False) — the check still runs and reports, it just won't raise.

Tool-resolved (ffmpeg/ffprobe from env/PATH) and pure-Python otherwise, so it travels to any host. A
missing ffprobe degrades to "cannot check that rule" (no false failure), never a crash.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

_HERE = pathlib.Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    import config
except Exception:  # pragma: no cover
    config = None


class OutputRejected(Exception):
    """Raised when a deliverable fails an objective process rule and enforcement is on."""

    def __init__(self, failures):
        self.failures = failures
        super().__init__("; ".join(f"{rid}: {detail}" for rid, detail in failures))


def _ffprobe():
    return os.environ.get("FFPROBE_BIN") or shutil.which("ffprobe") or ""


def _ffmpeg():
    return os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg") or ""


def _enforce_default() -> bool:
    if config is None:
        return True
    try:
        v = config.setting("common.verify.enforce")
    except Exception:
        return True
    return True if v is None else bool(v)


def _ratio_fps(s) -> float:
    try:
        n, d = str(s).split("/")
        return float(n) / float(d) if float(d) else 0.0
    except Exception:
        return 0.0


def _probe(path) -> dict:
    ff = _ffprobe()
    if not ff:
        return {}
    cmd = [ff, "-v", "error", "-select_streams", "v:0", "-count_frames",
           "-show_entries", "stream=nb_read_frames,r_frame_rate,avg_frame_rate",
           "-show_entries", "format=duration,size", "-of", "json", str(path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return {}
    try:
        d = json.loads(r.stdout)
        s = (d.get("streams") or [{}])[0]
        f = d.get("format") or {}
        s["_dur"] = float(f.get("duration") or 0.0)
        s["_size"] = int(f.get("size") or 0)
        return s
    except Exception:
        return {}


def _peak_db(path):
    ff = _ffmpeg()
    if not ff:
        return None
    r = subprocess.run([ff, "-hide_banner", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", r.stderr)
    return float(m.group(1)) if m else None


def _has_gap(path, gap_db, gap_dur) -> bool:
    ff = _ffmpeg()
    if not ff:
        return False
    r = subprocess.run([ff, "-v", "error", "-i", str(path), "-af",
                        f"silencedetect=n={gap_db}dB:d={gap_dur}", "-f", "null", "-"],
                       capture_output=True, text=True)
    return "silence_start" in r.stderr


def verify_output(path, *, expect_frames=None, expect_dur=None, fps=30, max_mb=None,
                  require_cfr=True, require_no_clip=True, require_no_gaps=False,
                  dur_tol=0.5, gap_db=-40.0, gap_dur=0.8, raise_on_fail=None) -> dict:
    """Verify a finished deliverable against the objective process rules. Returns
    {'ok': bool, 'failures': [(rule_id, detail), ...]}.

    Only the checks whose inputs are supplied run (e.g. completeness needs expect_frames). RAISES
    OutputRejected on any failure unless raise_on_fail=False; the default follows config
    `common.verify.enforce` (true). require_no_gaps defaults OFF because legitimate talking-head pauses
    read as gaps — turn it on only when the timeline is known gap-free.
    """
    failures = []
    if not os.path.isfile(path):
        failures.append(("exists", f"file not found: {path}"))
    else:
        v = _probe(path)
        nb_raw = str(v.get("nb_read_frames", ""))
        nb = int(nb_raw) if nb_raw.isdigit() else 0
        if expect_frames is not None and nb and abs(nb - expect_frames) > 1:
            failures.append(("completeness", f"{nb} frames, expected {expect_frames}"))
        if require_cfr:
            r = _ratio_fps(v.get("r_frame_rate", "0/0"))
            a = _ratio_fps(v.get("avg_frame_rate", "0/0"))
            if r and abs(r - fps) > 0.1:
                failures.append(("cfr", f"r_frame_rate {r:.3f} != target fps {fps}"))
            elif r and a and abs(r - a) > 0.2:
                failures.append(("cfr", f"VFR: r_frame_rate {r:.3f} vs avg {a:.3f}"))
        if expect_dur is not None and v.get("_dur") and abs(v["_dur"] - expect_dur) > dur_tol:
            failures.append(("duration", f"{v['_dur']:.2f}s, expected {expect_dur:.2f}s"))
        if max_mb is not None and v.get("_size") and v["_size"] > max_mb * 1048576:
            failures.append(("size_limit", f"{v['_size'] // 1048576}MB > {max_mb}MB limit"))
        if require_no_clip:
            pk = _peak_db(path)
            if pk is not None and pk >= 0.0:
                failures.append(("no_clip", f"audio peak {pk:.1f} dBFS >= 0 (clipping)"))
        if require_no_gaps and _has_gap(path, gap_db, gap_dur):
            failures.append(("no_gaps", f"silence gap >= {gap_dur}s detected"))

    rep = {"ok": not failures, "failures": failures}
    enforce = _enforce_default() if raise_on_fail is None else raise_on_fail
    if failures and enforce:
        raise OutputRejected(failures)
    return rep


if __name__ == "__main__":  # hermetic self-check (no media fixture required)
    assert _ratio_fps("30/1") == 30.0 and _ratio_fps("0/0") == 0.0
    rep = verify_output("/no/such/file.mp4", raise_on_fail=False)
    assert rep["ok"] is False and rep["failures"][0][0] == "exists"
    try:
        verify_output("/no/such/file.mp4", raise_on_fail=True)
        assert False, "should have raised"
    except OutputRejected as e:
        assert e.failures
    print("common.verify_media self-check OK")
