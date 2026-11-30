# node: edit_studio.registry.sync
"""Sync the styles/ catalog into the `styles` table — idempotent.

The styles tree is the source of truth (harness validates it; manifests carry the
metadata). This reads that feed and upserts one `styles` row per valid style, so
the DB catalog = the tree. Re-running changes nothing if the tree is unchanged
(upsert on (id, version)).

`shape` (a LOCKED renderer field) is NOT in the manifest — it lives in
styles/_onboarding/catalog_analysis.json keyed by slug (the manifest carries
engine.stack but not the catalog bucket). So the feed joins manifest + catalog.
We read styles/ (not harness.build_registry's trimmed rows) because the locked
fields aren't in that projection; harness.validate_style is still the gate.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from edit_studio.styles import harness
from edit_studio.registry.store import now_iso

_STYLES_DIR = os.path.dirname(os.path.abspath(harness.__file__))
_CATALOG = os.path.join(_STYLES_DIR, "_onboarding", "catalog_analysis.json")

# The grouping key for the style gallery is a style's PARENT REPO (manifest
# source.repo) — one UI section per parent repo, account-agnostic (lives on the
# shared catalog style, never on an influencer). This maps the known parent repos
# to their owner-facing section label; an unmapped repo falls back to a prettified
# last-path-segment, and a style with no parent repo groups under "General".
# NB: the migration's backfill CASE must stay in step with this map.
PARENT_LABELS = {
    "lemomo-ai/lemo-opuscar": "Lemo",
    "Vincentwei1021/mg-styles-15": "mg-styles-15",
    "alchaincyf/huashu-art-motion": "Huashu",
    "bangtutorial/bang-motion": "Bang Motion",
    "cloveric/claude-drawing-skill": "Claude Drawing",
}
GENERAL = "General"


def parent_of(manifest):
    """(parent_repo, parent_label) for a style, from its manifest. Key = source.repo;
    no real repo => (None, "General"). A mapped repo gets its friendly label, an
    unmapped one a prettified name (last path segment, title-cased)."""
    repo = ((manifest.get("source") or {}).get("repo") or "").strip()
    if not repo or repo == "owner/repo":          # "" or the _template placeholder = no parent
        return None, GENERAL
    label = PARENT_LABELS.get(repo)
    if not label:
        seg = repo.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ").strip()
        label = seg.title() or GENERAL
    return repo, label


def _shape_by_slug():
    """slug -> shape (catalog `category`), from catalog_analysis.json. {} if absent."""
    try:
        cat = json.loads(open(_CATALOG).read())
    except Exception:
        return {}
    return {s.get("slug"): s.get("category") for s in cat.get("styles", []) if s.get("slug")}


def styles_feed(styles_dir=None):
    """Enriched style rows from the tree: id, version, family, owner, visibility,
    content_types[], shape, engine_stack[], thumbnail, source_ref, provenance,
    spec_ref, code_ref, origin, lineage. Only structurally-valid styles (clean
    harness.validate_style) are emitted — a half-made style never lands."""
    styles_dir = Path(styles_dir) if styles_dir else Path(_STYLES_DIR)
    shapes = _shape_by_slug()
    rows = []
    for d in sorted(p for p in styles_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
        if harness.validate_style(d):          # skip styles that fail the structural gate
            continue
        m, _ = harness._load_manifest(d)
        if not m:
            continue
        slug = d.name.split("__", 1)[-1]       # lemo__archive-lighttable -> archive-lighttable
        src = m.get("source") or {}
        source_ref = None
        if src.get("repo"):
            source_ref = f"{src['repo']}@{src.get('commit', '')}:{src.get('path', '')}"
        parent_repo, parent_label = parent_of(m)
        rows.append({
            "id": m.get("id"),
            "version": m.get("version") or "0",
            "family": m.get("family"),
            "parent_repo": parent_repo,                     # grouping key (source.repo) — account-agnostic
            "parent_label": parent_label,                   # owner-facing section name
            "owner": (m.get("lineage") or {}).get("creator") if m.get("visibility") == "private" else None,
            "visibility": m.get("visibility", "public"),
            "content_types": m.get("content_types", []),
            "shape": shapes.get(slug),                      # LOCKED (renderer branch input)
            "engine_stack": (m.get("engine") or {}).get("stack", []),  # LOCKED
            "thumbnail": m.get("thumbnail"),
            "source_ref": source_ref,
            "provenance": f"{d.name}/PROVENANCE.md",
            "spec_ref": f"{d.name}/STYLE.md",
            "code_ref": f"{d.name}/render",
            "origin": m.get("origin") or ("vendored" if src.get("repo") else None),
            "lineage": m.get("lineage"),
        })
    return rows


def sync_styles(store, styles_dir=None):
    """Upsert the styles feed into `store`. Idempotent. Returns the number of rows
    synced. A style already RETIRED in the DB is NOT un-retired by a re-sync (the
    sync sets fields, never clears retired_at) — retirement is an explicit act."""
    rows = styles_feed(styles_dir)
    now = now_iso()
    for r in rows:
        existing = store.get("styles", {"id": r["id"], "version": r["version"]})
        store.upsert("styles", {
            "id": r["id"], "version": r["version"], "family": r["family"],
            "parent_repo": r["parent_repo"], "parent_label": r["parent_label"],
            "owner": r["owner"], "visibility": r["visibility"],
            "content_types": json.dumps(r["content_types"]),
            "shape": r["shape"], "engine_stack": json.dumps(r["engine_stack"]),
            "thumbnail": r["thumbnail"], "source_ref": r["source_ref"],
            "provenance": r["provenance"], "spec_ref": r["spec_ref"],
            "code_ref": r["code_ref"], "origin": r["origin"],
            "lineage": json.dumps(r["lineage"]) if r["lineage"] is not None else None,
            "retired_at": existing["retired_at"] if existing else None,  # never resurrect
            "created_at": existing["created_at"] if existing else now,   # stable birth time
        })
    return len(rows)
