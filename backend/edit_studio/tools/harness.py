# node: edit_studio.tools
"""Onboard-a-tool harness (Developer ask 10) — validate, SHA-pin and feed a tool folder.

Mirror of edit_studio.styles.harness in STRUCTURE (folder-scan + the manifest gate + a feed the
registry syncs), but with the TOOL capability contract (TOOL_CAPABILITY.md), NOT validate_style —
the style validator checks reel semantics (ports/captions/determinism-seed) a command-line tool
cannot satisfy. What carries over is the discipline: scan the folder, pin the source by a content
hash, record provenance, emit one uniform row per valid tool.

  validate_tool(dir)   -> list[str] contract violations (empty = clean)
  source_hash(dir)     -> content hash over the vendored folder (pin; reject a silent overwrite)
  tools_feed(dir)      -> registry rows for every valid tool folder (sync.sync_tools upserts them)

    python -m edit_studio.tools.harness validate tools/silence_cut
    python -m edit_studio.tools.harness index
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from edit_studio.tools.artifacts import ARTIFACT_TYPES

INPUT_KINDS = {"footage", "audio", "video"}
# The required capability-contract fields (TOOL_CAPABILITY.md). A missing one is a rejection.
REQUIRED_KEYS = (
    "id", "version", "source", "artifact_type", "input_kinds",
    "params_schema", "determinism", "runtime", "entrypoint", "io",
)
CORE_FILES = ("manifest.json", "PROVENANCE.md", "runner.py")


def _load_manifest(d: Path) -> tuple[dict | None, list[str]]:
    f = d / "manifest.json"
    if not f.exists():
        return None, ["manifest.json: missing"]
    try:
        return json.loads(f.read_text()), []
    except json.JSONDecodeError as e:
        return None, [f"manifest.json: invalid JSON ({e})"]


def validate_tool(d: Path) -> list[str]:
    """Contract violations for one tool folder (empty = clean). The onboarding trust boundary."""
    errs: list[str] = []
    for rel in CORE_FILES:
        if not (d / rel).exists():
            errs.append(f"{rel}: missing (required by the tool capability contract)")

    m, merrs = _load_manifest(d)
    errs += merrs
    if m is None:
        return errs

    for k in REQUIRED_KEYS:
        if k not in m or m[k] in (None, "", [], {}):
            errs.append(f"manifest.{k}: missing (required capability-contract field)")

    # artifact_type must be a SHARED typed kind — not a consumer-private format.
    at = m.get("artifact_type")
    if at and at not in ARTIFACT_TYPES:
        errs.append(f"artifact_type: {at!r} is not a shared typed kind {sorted(ARTIFACT_TYPES)} "
                    "(an output shaped for a private consumer is rejected)")

    # io: the typed input→output declaration. output must equal artifact_type (a shared kind); a
    # `consumer`/`feature` key naming ONE downstream consumer means it is shaped for that consumer.
    io = m.get("io") or {}
    if io:
        if io.get("output") and io.get("output") != at:
            errs.append(f"io.output {io.get('output')!r} must equal artifact_type {at!r}")
        if io.get("input") and io.get("input") not in INPUT_KINDS:
            errs.append(f"io.input {io.get('input')!r} not in {sorted(INPUT_KINDS)}")
        if io.get("consumer") or io.get("feature"):
            errs.append("io: names a specific downstream consumer (shaped-for-one-consumer) — "
                        "an artifact must be read by type, not by feature")

    bad_inputs = set(m.get("input_kinds") or []) - INPUT_KINDS
    if bad_inputs:
        errs.append(f"input_kinds: unknown {sorted(bad_inputs)} (allowed {sorted(INPUT_KINDS)})")

    src = m.get("source") or {}
    if isinstance(src, dict):
        for k in ("repo", "commit", "license"):
            if not src.get(k):
                errs.append(f"source.{k}: missing (immutable version pin + license)")

    ps = m.get("params_schema")
    if ps is not None and not isinstance(ps, dict):
        errs.append("params_schema: must be an object {param: {type, default}}")
    return errs


def source_hash(d: Path) -> str:
    """Content hash over the vendored tool folder (manifest + runner + provenance, sorted paths).
    The PIN: re-onboarding the same id@version with changed bytes yields a different hash, which
    sync_tools refuses to silently overwrite. Mirrors styles vendor.py's SHA-pin discipline."""
    h = hashlib.sha256()
    for p in sorted(d.rglob("*")):
        if p.is_file() and not p.name.endswith((".pyc",)) and "__pycache__" not in p.parts:
            h.update(str(p.relative_to(d)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def tools_feed(tools_dir: Path) -> list[dict]:
    """Registry rows for every structurally-valid tool folder (a half-made tool never lands).
    One row per tool: the full capability contract + the pinned source_hash + provenance ref."""
    rows = []
    for d in sorted(p for p in tools_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
        if validate_tool(d):                       # skip tools that fail the contract gate
            continue
        m, _ = _load_manifest(d)
        if not m:
            continue
        rows.append({
            "id": m["id"], "version": str(m["version"]), "name": m.get("name"),
            "source": m.get("source"), "artifact_type": m["artifact_type"],
            "input_kinds": m.get("input_kinds", []), "params_schema": m.get("params_schema", {}),
            "provenance": f"{d.name}/PROVENANCE.md", "license": (m.get("source") or {}).get("license"),
            "determinism": m.get("determinism"), "runtime": m.get("runtime", []),
            "entrypoint": m.get("entrypoint") or f"{d.name}:run",
            "source_hash": source_hash(d),
        })
    return rows


def build_index(tools_dir: Path) -> dict:
    """Index every valid tool by artifact_type + collect warnings for invalid ones (mirror styles)."""
    by_type: dict[str, list[str]] = {t: [] for t in ARTIFACT_TYPES}
    tools, warnings = [], []
    for d in sorted(p for p in tools_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
        errs = validate_tool(d)
        m, _ = _load_manifest(d)
        if m is None:
            warnings.append({"tool": d.name, "errors": errs})
            continue
        tools.append({"id": m.get("id"), "artifact_type": m.get("artifact_type"), "errors": errs})
        if errs:
            warnings.append({"tool": d.name, "errors": errs})
        elif m.get("artifact_type") in by_type:
            by_type[m["artifact_type"]].append(m["id"])
    return {"count": len(tools), "by_artifact_type": by_type, "tools": tools, "warnings": warnings}


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    here = Path(__file__).parent
    # The 3 vendored Phase-1 tools must all pass the contract gate.
    feed = tools_feed(here)
    ids = {r["id"] for r in feed}
    assert {"edit.silence_cut", "edit.scene_detect", "edit.word_timing"} <= ids, ("3 tools must onboard", ids)
    for r in feed:
        assert r["artifact_type"] in ARTIFACT_TYPES and r["source_hash"], r
        assert r["version"] and (r.get("source") or {}).get("commit"), ("version pinned", r)

    # source_hash is stable on a second read (the pin recomputes identically).
    d = here / "silence_cut"
    assert source_hash(d) == source_hash(d), "pin must be stable"

    import json as _json
    import tempfile
    import shutil

    # a tool missing a required field is rejected, the field named.
    tmp = Path(tempfile.mkdtemp()) / "bad"
    shutil.copytree(d, tmp)
    m = _json.loads((tmp / "manifest.json").read_text())
    m.pop("params_schema")
    (tmp / "manifest.json").write_text(_json.dumps(m))
    errs = validate_tool(tmp)
    assert any("params_schema" in e for e in errs), ("missing field rejected", errs)

    # an output shaped for a private consumer (unknown artifact_type) is rejected.
    m2 = _json.loads((d / "manifest.json").read_text())
    m2["artifact_type"] = "my-private-format"
    m2["io"] = dict(m2.get("io", {}), output="my-private-format")
    (tmp / "manifest.json").write_text(_json.dumps(m2))
    assert any("shared typed kind" in e for e in validate_tool(tmp)), "private format rejected"

    # io naming a specific consumer is rejected (shaped-for-one-consumer).
    m3 = _json.loads((d / "manifest.json").read_text())
    m3["io"] = dict(m3["io"], consumer="footage_tidy_only")
    (tmp / "manifest.json").write_text(_json.dumps(m3))
    assert any("downstream consumer" in e for e in validate_tool(tmp)), "consumer-coupled rejected"

    shutil.rmtree(tmp.parent, ignore_errors=True)

    idx = build_index(here)
    assert idx["count"] >= 3 and idx["by_artifact_type"]["cut-list"], idx
    print("edit_studio.tools.harness self-check: OK (3 tools onboard, pin stable, rejections fire)")


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[1] == "validate":
        errs = validate_tool(Path(argv[2]))
        if errs:
            print(f"{argv[2]}: {len(errs)} issue(s)")
            for e in errs:
                print(f"  - {e}")
            return 1
        print(f"{argv[2]}: clean")
        return 0
    if len(argv) >= 2 and argv[1] == "index":
        print(json.dumps(build_index(Path(__file__).parent), indent=2))
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 1:
        _self_check()
    else:
        raise SystemExit(main(sys.argv))
