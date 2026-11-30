"""Self-check for the motion-grammar contract (4th cross-style standard).

Run: python3 -m edit_studio.styles.test_motion_contract   (from product/src)
Fails loudly if the validator stops enforcing the motion/qa/pointer gate, or if a seeded
reference style drifts out of compliance.
"""
from __future__ import annotations
import json
import tempfile
from pathlib import Path

from .harness import validate_style

HERE = Path(__file__).parent


def _verified_style(d: Path, **manifest_over) -> None:
    (d / "STYLE.md").write_text("5. **Motion.** author against _shared/MOTION.md\n")
    (d / "PROVENANCE.md").write_text("src\n")
    (d / "render").mkdir(exist_ok=True); (d / "render/README.md").write_text("x\n")
    (d / "ports").mkdir(exist_ok=True); (d / "ports/9x16.md").write_text("x\n")
    (d / "th.jpg").write_text("x")
    m = {"id": "t", "name": "t", "family": "f", "version": "0", "status": "verified",
         "source": {"repo": "r"}, "engine": {}, "content_types": ["reel"],
         "aspect": {"native": "16:9", "ported": ["9:16"]}, "inputs_required": ["text_brief"],
         "determinism": {"seeded": True, "seed_strategy": "t"},
         "captions": {"hook_support": "x", "safe_zones_9x16": "x"},
         "authoring_model": "agent-authors-per-piece", "thumbnail": "th.jpg",
         "motion": {"step_fps": 12, "camera_fps": 24, "physics_model": "ballistic"},
         "qa": {"motion_review": "2026-11-20: watched, ok"}}
    m.update(manifest_over)
    (d / "manifest.json").write_text(json.dumps(m))


def demo() -> None:
    # 1. The seeded reference styles stay clean.
    for s in ("lemo__scifi-toon", "lemo__brick-toy"):
        errs = validate_style(HERE / s)
        assert not errs, f"{s} regressed: {errs}"

    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        # 2. A compliant verified style is clean.
        _verified_style(d)
        assert not validate_style(d), validate_style(d)

        # 3. Drop each of the three new requirements → each must bite.
        _verified_style(d, motion=None)
        assert any("manifest.motion" in e for e in validate_style(d))
        _verified_style(d); (d / "manifest.json").write_text(
            json.dumps({**json.loads((d / "manifest.json").read_text()), "qa": {}}))
        assert any("qa.motion_review" in e for e in validate_style(d))
        _verified_style(d); (d / "STYLE.md").write_text("5. Motion. no pointer\n")
        assert any("point §5 Motion" in e for e in validate_style(d))

        # 4. A malformed motion block is caught at any status (not just verified).
        _verified_style(d, status="vendored", motion={"step_fps": 12})
        assert any(e.startswith("motion:") for e in validate_style(d))

    print("motion-contract self-check OK")


if __name__ == "__main__":
    demo()
