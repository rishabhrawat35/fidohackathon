# node: edit_studio.resource
"""End-to-end footage proof — frame store → renderer → MP4, and it's bit-stable.

Ties W8 (resource/framestore.py) to W5 (engine/renderer + render_live): builds a canonical frame
store from a SAMPLE clip, drops it next to the `_probe/` footage page (the smallest page that honors
the inline-footage contract), and renders it through the REAL headless-Chrome + ffmpeg path, twice,
asserting the decoded-frame hash is identical. This proves the footage seam the vendored styles need:
`assets/<clip>/NNN.jpg` decode, async `render(t)` awaited, the cut/freeze/slow-mo primitives draw,
and re-render is deterministic — all without committing any footage (scratch only).

Why a probe page and not a vendored style: every vendored inline-footage style (telestrator,
visual-investigation, newsreel, game-show, countdown) is picture-only — its `timeline.json`, stills,
fonts and frame store are stripped at vendor time and NOT committed, so none can render end to end
until the composer (W4) re-authors its data. The probe exercises the identical page contract they
use, so the store→renderer seam is proven now; the styles stay `vendored` with a note (see README).

Needs node + playwright-core + system Chrome + ffmpeg (same as engine/renderer's live check), so it
is env-gated and never part of the offline gate:

    EDIT_STUDIO_FOOTAGE_RENDER=1 python -m edit_studio.resource.render_proof
"""
from __future__ import annotations

import os
import pathlib
import shutil
import tempfile

from edit_studio.resource import framestore


def _probe_src() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent / "_probe" / "render" / "index.html"


def build_proof_scene(scratch: str | None = None) -> dict:
    """Assemble a renderable scene in scratch: <scratch>/probe/render/{index.html, assets/, manifest}.
    Returns {catalog, style_id, footage} — catalog + style_id feed renderer._render_index_url."""
    if not framestore.have_ffmpeg():
        raise RuntimeError("ffmpeg/ffprobe not on PATH — cannot build the footage proof")
    root = pathlib.Path(scratch or tempfile.mkdtemp(prefix="edit_studio_footage_"))
    render_dir = root / "probe" / "render"
    render_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(_probe_src(), render_dir / "index.html")

    # Two deterministic sample clips (testsrc2) → the canonical store, written NEXT TO the page so the
    # renderer's static server serves assets/<clip>/NNN.jpg + frames_manifest.json.
    clips_dir = root / "src"
    clips_dir.mkdir(exist_ok=True)
    a, b = clips_dir / "a.mp4", clips_dir / "b.mp4"
    framestore._make_sample_clip(a, seconds=1, fps=24)
    framestore._make_sample_clip(b, seconds=1, fps=24)
    footage = framestore.build_frame_store(
        [{"clip": "a", "src": str(a), "license": "CC0"},
         {"clip": "b", "src": str(b)}],              # 'b' has no licence → recorded, not refused
        str(render_dir))
    return {"catalog": str(root), "style_id": "probe", "footage": footage, "render_dir": str(render_dir)}


def _proof_plan(scene: dict, fps: int = 12):
    from edit_studio.engine.edit_plan import Captions, Engine, EditPlan, Footage, Segment
    man = scene["footage"]["frames_manifest"]
    # a couple of canonical EDL segments (the probe page builds its own full timeline from the
    # manifest; these satisfy the plan validator + represent the footage EDL shape).
    segs = [Segment(t=0.0, clip="a", f0=1, f1=1, mode="freeze"),
            Segment(t=0.5, clip="a", f0=1, f1=man["a"]["frame_count"], mode="cut")]
    return EditPlan(
        style_id="probe", source_ref="w8-proof:_probe/render", shape="inline-footage",
        engine=Engine(stack=["canvas2d", "ffmpeg"], audio="none",
                      runtime=["node>=20", "ffmpeg>=7", "chromium-headless-shell"]),
        duration=4.0, fps=fps, aspect="16:9", seed="probe:fixed-timeline",
        captions=Captions(enabled=True),
        authored_code=[{"path": "render/index.html", "sha": "probe"}],
        footage=Footage(
            frame_store_ref=scene["footage"]["frame_store_ref"],
            frames_manifest=man, prep_chain=scene["footage"]["prep_chain"],
            fps_src=scene["footage"]["fps_src"], sources=scene["footage"]["sources"], segments=segs),
        prompt="(proof) footage frame-store end-to-end", account="shetalkswork")


def run(fps: int = 12) -> dict:
    from edit_studio.engine import renderer
    from edit_studio.engine.render_live import decoded_hash, ffprobe

    scene = build_proof_scene()
    plan = _proof_plan(scene, fps)
    out_dir = pathlib.Path(tempfile.mkdtemp(prefix="edit_studio_footage_out_"))
    out1, out2 = out_dir / "a.mp4", out_dir / "b.mp4"

    print(f"W8 footage proof: catalog={scene['catalog']} store={scene['footage']['frame_store_ref'][:28]}…")
    rep = renderer.render_plan(plan, scene["catalog"], out1)
    probe = ffprobe(out1)
    print(f"  render #1: {rep['frames']} frames, dur={rep['dur']}s ({rep['dur_source']}), gpu={rep['gpu']}")
    print(f"  ffprobe: {probe['codec_name']} {probe['width']}x{probe['height']} pix={probe['pix_fmt']}")
    assert probe["codec_name"] == "h264" and probe["width"] == 1920 and probe["height"] == 1080, probe

    h1 = decoded_hash(out1)
    renderer.render_plan(plan, scene["catalog"], out2)
    h2 = decoded_hash(out2)
    print(f"  decoded-frame sha256 #1: {h1}\n  decoded-frame sha256 #2: {h2}")
    assert h1 == h2, "footage re-render must be bit-stable through the frame store"
    print("  determinism: IDENTICAL ✓\nedit_studio.resource.render_proof: OK")
    return {"out": str(out1), "hash": h1, "frames": rep["frames"]}


if __name__ == "__main__":
    if os.environ.get("EDIT_STUDIO_FOOTAGE_RENDER") == "1":
        run(int(os.environ.get("EDIT_STUDIO_FPS", "12")))
    else:
        print("render_proof: set EDIT_STUDIO_FOOTAGE_RENDER=1 to run the live chromium+ffmpeg proof")
