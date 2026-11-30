# node: edit_studio.registry.tools
"""Sync the tools/ catalog into the `tools` table — idempotent (mirror of registry.sync).

The tools tree is the source of truth (harness validates it; manifests carry the capability
contract). This reads the harness feed and upserts one `tools` row per valid tool, so the DB catalog
= the tree. Re-running changes nothing if the tree is unchanged.

Idempotent re-onboard with a GUARD: re-running at the same (id, version) but a DIFFERENT source_hash
is REFUSED (ToolPinConflict) — the pinned hash is never silently overwritten (D10 contract). A true
no-op (same bytes) just re-upserts the identical row.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from edit_studio.tools import harness
from edit_studio.registry.store import now_iso

_TOOLS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(harness.__file__)))  # .../edit_studio
_TOOLS_DIR = os.path.join(_TOOLS_DIR, "tools")


class ToolPinConflict(Exception):
    """Re-onboarding the same id@version with changed source bytes — never a silent overwrite."""


def tools_feed(tools_dir=None):
    return harness.tools_feed(Path(tools_dir) if tools_dir else Path(_TOOLS_DIR))


def sync_tools(store, tools_dir=None):
    """Upsert the tools feed into `store`. Idempotent. Returns the number of rows synced. Refuses a
    silent pin overwrite (same id@version, different source_hash) with ToolPinConflict."""
    rows = tools_feed(tools_dir)
    now = now_iso()
    for r in rows:
        existing = store.get("tools", {"id": r["id"], "version": r["version"]})
        if existing and existing.get("source_hash") and existing["source_hash"] != r["source_hash"]:
            raise ToolPinConflict(
                f"{r['id']}@{r['version']}: source bytes changed "
                f"({existing['source_hash'][:12]} -> {r['source_hash'][:12]}); bump the version")
        store.upsert("tools", {
            "id": r["id"], "version": r["version"], "name": r.get("name"),
            "source": json.dumps(r.get("source")) if r.get("source") is not None else None,
            "artifact_type": r["artifact_type"], "input_kinds": json.dumps(r.get("input_kinds", [])),
            "params_schema": json.dumps(r.get("params_schema", {})),
            "provenance": r.get("provenance"), "license": r.get("license"),
            "determinism": json.dumps(r.get("determinism")) if r.get("determinism") is not None else None,
            "runtime": json.dumps(r.get("runtime", [])), "entrypoint": r.get("entrypoint"),
            "source_hash": r.get("source_hash"),
            "retired_at": existing["retired_at"] if existing else None,
            "created_at": existing["created_at"] if existing else now,
        })
    return len(rows)


def _tool_out(r):
    r = dict(r)
    r["source"] = json.loads(r["source"]) if r.get("source") else None
    r["input_kinds"] = json.loads(r.get("input_kinds") or "[]")
    r["params_schema"] = json.loads(r.get("params_schema") or "{}")
    r["determinism"] = json.loads(r["determinism"]) if r.get("determinism") else None
    r["runtime"] = json.loads(r.get("runtime") or "[]")
    return r


def list_tools(store, *, input_kind=None, artifact_type=None):
    """Live (non-retired) tools, optionally filtered to those applicable to a resource kind or
    producing a given artifact type. The catalog orchestration matches tools against resources with."""
    rows = [_tool_out(r) for r in store.query(
        "SELECT * FROM tools WHERE retired_at IS NULL ORDER BY id, version")]
    if input_kind:
        rows = [r for r in rows if input_kind in r["input_kinds"]]
    if artifact_type:
        rows = [r for r in rows if r["artifact_type"] == artifact_type]
    return rows


def resolve_tool(store, tool_id, version):
    """Resolve one tool version EVEN IF retired — an artifact that pinned it must still resolve."""
    r = store.get("tools", {"id": tool_id, "version": version})
    return _tool_out(r) if r else None


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    import os
    import tempfile
    from edit_studio.registry import store as store_mod

    tmp = tempfile.mkdtemp()
    s = store_mod.open_store(account="acct_tools", db_path=os.path.join(tmp, "a", "edit_studio.db"))

    # 1. sync the REAL tools catalog; idempotent (re-sync = same count, no duplicate rows).
    n1 = sync_tools(s)
    assert n1 >= 3, ("3 Phase-1 tools must land", n1)
    n2 = sync_tools(s)
    assert n1 == n2 and len(s.query("SELECT * FROM tools")) == n1, "re-sync must not duplicate"

    tools = list_tools(s)
    ids = {t["id"] for t in tools}
    assert {"edit.silence_cut", "edit.scene_detect", "edit.word_timing"} <= ids, ids

    # a listed tool carries the decoded contract (input_kinds, params_schema, runtime).
    sc = next(t for t in tools if t["id"] == "edit.silence_cut")
    assert "footage" in sc["input_kinds"] and sc["artifact_type"] == "cut-list", sc
    assert isinstance(sc["params_schema"], dict) and "floor_db" in sc["params_schema"], sc

    # filters narrow by resource kind + artifact type.
    assert all("footage" in t["input_kinds"] for t in list_tools(s, input_kind="footage"))
    assert [t["id"] for t in list_tools(s, artifact_type="scenes")] == ["edit.scene_detect"]

    # resolve a specific version.
    assert resolve_tool(s, "edit.silence_cut", sc["version"]) is not None
    assert resolve_tool(s, "edit.silence_cut", "nope") is None

    # 2. the pin guard: same id@version with changed source bytes is REFUSED, not overwritten.
    row = s.get("tools", {"id": "edit.silence_cut", "version": sc["version"]})
    row["source_hash"] = "a" * 64                       # pretend the bytes changed
    s.upsert("tools", row)
    raised = False
    try:
        sync_tools(s)
    except ToolPinConflict:
        raised = True
    assert raised, "re-onboard with changed bytes at same id@version must refuse"

    s.close()
    print("edit_studio.registry.tools self-check: OK (sync idempotent, filters, pin-conflict guard)")


if __name__ == "__main__":
    _self_check()
