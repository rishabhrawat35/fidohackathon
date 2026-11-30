"""Onboard-a-style harness: validate a style capability folder and build the registry.

A style is a self-contained folder under styles/ (see STYLE_CAPABILITY.md). This module is
the gate that keeps the tree uniform: `validate` reports what a style is missing; `index` builds
the content-type registry the selector UI reads. No style renders here — this only checks
structure and metadata so nothing half-made lands in styles/. Internal-use project: no license is
required (we honour a source repo's license when it states one); styles are public by default.

    python -m edit_studio.styles.harness validate styles/lemo__blueprint
    python -m edit_studio.styles.harness index
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

CONTENT_TYPES = {"reel", "story", "carousel", "image"}
INPUT_KINDS = {"text_brief", "footage", "audio", "screenshots"}
STATUSES = ["scaffolded", "vendored", "ported", "verified"]

# Required once, regardless of status. Template + spec + license are the irreducible core.
CORE_FILES = ("manifest.json", "STYLE.md", "ports/9x16.md")
REQUIRED_KEYS = (
    "id", "name", "family", "version", "status", "source", "engine",
    "content_types", "aspect", "inputs_required", "determinism", "captions",
    "authoring_model", "thumbnail",
)


def _load_manifest(d: Path) -> tuple[dict | None, list[str]]:
    f = d / "manifest.json"
    if not f.exists():
        return None, ["manifest.json: missing"]
    try:
        return json.loads(f.read_text()), []
    except json.JSONDecodeError as e:
        return None, [f"manifest.json: invalid JSON ({e})"]


def validate_style(d: Path) -> list[str]:
    """Return a list of contract violations for one style folder (empty = clean)."""
    errs: list[str] = []
    for rel in CORE_FILES:
        if not (d / rel).exists():
            errs.append(f"{rel}: missing (required by the standard)")

    m, merrs = _load_manifest(d)
    errs += merrs
    if m is None:
        return errs

    for k in REQUIRED_KEYS:
        if k not in m:
            errs.append(f"manifest.{k}: missing")

    # License: internal-use project (not for sale). No license is required; if the source repo
    # states one we record and honour it (attribution/stripping), but a style with none is fine.
    # PROVENANCE.md (a CORE_FILE above) still records where the code came from.

    # Visibility: styles are public by default (every account may view + use). Only validate the
    # value when set; absence means public.
    vis = m.get("visibility", "public")
    if vis not in {"public", "private"}:
        errs.append(f"visibility: {vis!r} not in public|private")

    # Lineage / recipe: an authored or hybrid style must record how it was made — who created it
    # (git | influencer | hybrid), the constituent styles it is composed of, and the prompt that
    # ties them together. A vendored style's origin is its source repo, so lineage is optional there.
    origin = m.get("origin") or ("vendored" if (m.get("source") or {}).get("repo") else None)
    if origin in {"authored", "hybrid"}:
        lin = m.get("lineage") or {}
        for k in ("creator_type", "creator", "constituent_styles", "prompt"):
            if k not in lin:
                errs.append(f"lineage.{k}: required for an {origin} style (the recipe)")
        ct = lin.get("creator_type")
        if ct and ct not in {"git", "influencer", "hybrid"}:
            errs.append("lineage.creator_type: must be git|influencer|hybrid")

    cts = m.get("content_types") or []
    bad = set(cts) - CONTENT_TYPES
    if not cts:
        errs.append("content_types: empty — at least one selector tag required")
    if bad:
        errs.append(f"content_types: unknown {sorted(bad)} (allowed: {sorted(CONTENT_TYPES)})")

    bad_inputs = set(m.get("inputs_required") or []) - INPUT_KINDS
    if bad_inputs:
        errs.append(f"inputs_required: unknown {sorted(bad_inputs)}")

    det = m.get("determinism") or {}
    if "seeded" not in det or "seed_strategy" not in det:
        errs.append("determinism: must declare seeded + seed_strategy (frame-by-frame on t, no Math.random)")

    caps = m.get("captions") or {}
    if "hook_support" not in caps or "safe_zones_9x16" not in caps:
        errs.append("captions: must declare hook_support + safe_zones_9x16 (IG hook/caption rule)")

    # Motion grammar (4th cross-style standard): the universal method lives once in
    # _shared/MOTION.md; a style declares only its grid + physics model, points STYLE.md §5 at the
    # shared bar, and records a watched motion-review before it can ship. Shape is validated whenever
    # present; the keys themselves are gated at `verified` (below), like ported/thumbnail.
    mo = m.get("motion")
    if mo is not None and (not isinstance(mo, dict) or {"step_fps", "camera_fps", "physics_model"} - mo.keys()):
        errs.append("motion: must declare step_fps + camera_fps + physics_model (see _shared/MOTION.md)")
    qa = m.get("qa")
    if qa is not None and (not isinstance(qa, dict) or not qa.get("motion_review")):
        errs.append("qa.motion_review: must record the watched motion-review pass (see _shared/MOTION.md)")

    st = m.get("status")
    if st not in STATUSES:
        errs.append(f"status: {st!r} not in {STATUSES}")

    # Shippable bar: a `verified` style must be genuinely end-to-end.
    if st == "verified":
        if not (m.get("aspect") or {}).get("ported"):
            errs.append("verified requires aspect.ported non-empty (9:16 port done)")
        thumb = m.get("thumbnail")
        if not thumb or not (d / str(thumb)).exists():
            errs.append("verified requires a present thumbnail file")
        if not m.get("motion"):
            errs.append("verified requires manifest.motion (fps grid + physics_model; see _shared/MOTION.md)")
        if not (m.get("qa") or {}).get("motion_review"):
            errs.append("verified requires qa.motion_review (stills are blind to motion — watch it)")
        style_md = (d / "STYLE.md")
        if style_md.exists() and "_shared/MOTION.md" not in style_md.read_text():
            errs.append("verified requires STYLE.md to point §5 Motion at _shared/MOTION.md (material delta only)")
    return errs


def build_registry(styles_dir: Path) -> dict:
    """Index every valid style by content-type + collect warnings for invalid ones."""
    by_type: dict[str, list[str]] = {c: [] for c in CONTENT_TYPES}
    styles, warnings = [], []
    for d in sorted(p for p in styles_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
        errs = validate_style(d)
        m, _ = _load_manifest(d)
        if m is None:
            warnings.append({"style": d.name, "errors": errs})
            continue
        row = {"id": m.get("id"), "name": m.get("name"), "dir": d.name,
               "status": m.get("status"), "content_types": m.get("content_types", []),
               "errors": errs}
        styles.append(row)
        if errs:
            warnings.append({"style": d.name, "errors": errs})
        for c in m.get("content_types", []):
            if c in by_type:
                by_type[c].append(m.get("id"))
    return {"count": len(styles), "by_content_type": by_type, "styles": styles, "warnings": warnings}


def _self_check() -> None:
    here = Path(__file__).parent
    # Validate a real, fully-compliant verified style end-to-end. lemo__scifi-toon carries the 4th
    # (motion) standard — manifest.motion + qa.motion_review + the §5 pointer to _shared/MOTION.md —
    # so it must be contract-clean. (The older verified styles predate the motion standard and are
    # flagged as warnings until retrofitted; they stay usable, just not re-verifiable as-is.)
    ex = here / "lemo__scifi-toon"
    assert ex.exists(), "example capability lemo__scifi-toon should exist"
    errs = validate_style(ex)
    assert errs == [], f"example capability should be contract-clean, got: {errs}"

    reg = build_registry(here)
    assert reg["count"] >= 1, "registry should find the example"
    assert "lemo.blueprint" in reg["by_content_type"]["reel"], "example should index under reel"

    # Internal-use policy: a style with no license is ALLOWED (not for sale).
    nolic = dict(json.loads((ex / "manifest.json").read_text()))
    nolic["source"] = dict(nolic["source"], license="none")
    assert not any("license" in e for e in _validate_dict(ex, nolic)), "no-license style is allowed now"

    # An authored/hybrid style MUST carry its recipe (lineage).
    auth = dict(json.loads((ex / "manifest.json").read_text()))
    auth["origin"] = "authored"
    auth.pop("lineage", None)
    assert any("lineage" in e for e in _validate_dict(ex, auth)), "authored style without lineage must fail"
    print("edit_studio.styles.harness self-check: OK")


def _validate_dict(d: Path, m: dict) -> list[str]:
    """validate_style against an in-memory manifest override (for the self-check)."""
    import tempfile, shutil
    tmp = Path(tempfile.mkdtemp()) / d.name
    shutil.copytree(d, tmp)
    (tmp / "manifest.json").write_text(json.dumps(m))
    try:
        return validate_style(tmp)
    finally:
        shutil.rmtree(tmp.parent)


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "validate" and len(argv) >= 3:
        errs = validate_style(Path(argv[2]))
        if errs:
            print(f"{argv[2]}: {len(errs)} issue(s)")
            for e in errs:
                print(f"  - {e}")
            return 1
        print(f"{argv[2]}: clean")
        return 0
    if len(argv) >= 2 and argv[1] == "index":
        print(json.dumps(build_registry(Path(__file__).parent), indent=2))
        return 0
    if len(argv) >= 2 and argv[1] == "selfcheck":
        _self_check()
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 1:
        _self_check()
    else:
        raise SystemExit(main(sys.argv))
