# node: edit_studio.resource
"""Resource normalization (W8) — the pre-composer stage.

`normalize(resource)` turns any raw input (video / link / screenshots / script / footage) into the
normalized form the composer reads (ComposerInput.normalized_resource). Footage additionally goes
through the canonical frame store (`framestore.build_frame_store`): the FIXED ffmpeg grade/scale
chain + frames manifest + SOURCES.jsonl provenance ledger that STYLE_ENGINE_CONTRACT.md §3 pins as
part of determinism.
"""
# Import from the submodules directly (keeps `python -m edit_studio.resource.<mod>` warning-free):
#   from edit_studio.resource.normalize import normalize
#   from edit_studio.resource import framestore
