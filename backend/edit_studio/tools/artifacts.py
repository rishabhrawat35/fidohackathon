# node: edit_studio.tools
"""Typed artifact store (Developer ask 9) — the content-addressed home for a tool's output.

A processing tool (silence-cut, scene-detect, word-timing) emits a TYPED artifact — a cut-list,
scenes, or word-timings — that many features read BY TYPE, not by the tool that made it. This store
copies resource/framestore.py's discipline: a content-addressed reference (`cas://tool/<type>/
sha256-<hash>`), a `manifest.json`, and a `SOURCES.jsonl` provenance ledger. Same bytes ⇒ same ref,
so the reference is part of the determinism/cache key.

Unlike the frame store (many JPEGs), one tool run = one small JSON payload, so the "content" hashed
is the canonical JSON of the typed payload. The store is otherwise identical in shape.

    python -m edit_studio.tools.artifacts        # assert-based self-check
"""
from __future__ import annotations

import hashlib
import json
import pathlib

# The shared typed kinds. A tool whose artifact_type is NOT one of these is "shaped for a private
# consumer" and is rejected at onboarding (harness.validate_tool). One live consumer per kind today
# (footage segments) is fine — one-consumer-so-far is not shaped-for-one-consumer.
#
# normalized-audio (Phase 3, Developer ask 15) is the one typed kind whose "content" is NOT a small
# JSON payload but an AUDIO FILE. We keep the store content-addressed by hashing the JSON payload AS
# USUAL — the payload carries the audio's own sha256 (`audio_sha256`), so the cas ref is still a pure
# function of the audio bytes + params — and write the audio bytes as a `blob` sidecar in the artifact
# dir. The render-side audio-mux consumer reads the blob back off `dir`. (See store_artifact.)
ARTIFACT_TYPES = {"cut-list", "scenes", "word-timings", "normalized-audio"}


def _canonical(payload: dict) -> bytes:
    """Stable bytes for the content hash — the same payload hashes the same every run."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def content_ref(artifact_type: str, payload: dict) -> str:
    """The content-addressed reference for a typed payload (no write). Part of the determinism key."""
    return f"cas://tool/{artifact_type}/sha256-" + hashlib.sha256(_canonical(payload)).hexdigest()


def store_artifact(root: str, artifact_type: str, payload: dict, *, provenance: dict,
                   blob_path: str | None = None) -> dict:
    """Write one typed artifact content-addressed under `root`. Returns the artifact handle:
    {artifact_type, ref, dir, manifest, sources}. Idempotent — the same payload lands at the same
    path and simply overwrites with identical bytes.

    `blob_path` (Phase 3): an optional binary sidecar (the normalized-audio file). It is copied into
    the artifact dir under the name `payload["blob"]` (default "blob.bin"); the payload MUST already
    carry the blob's own content hash (e.g. `audio_sha256`) so the cas ref stays a pure function of
    the bytes. A consumer resolves it by joining the returned `dir` with `payload["blob"]`.

    provenance: {tool, version, source, input_hash, params} — recorded in SOURCES.jsonl (one line)
    exactly as framestore records a source per clip."""
    if artifact_type not in ARTIFACT_TYPES:
        raise ValueError(f"unknown artifact_type {artifact_type!r} (allowed {sorted(ARTIFACT_TYPES)})")
    ref = content_ref(artifact_type, payload)
    digest = ref.rsplit("sha256-", 1)[-1]
    d = pathlib.Path(root) / artifact_type / digest
    d.mkdir(parents=True, exist_ok=True)
    (d / "artifact.json").write_bytes(_canonical(payload))
    if blob_path:
        import shutil
        blob_name = str(payload.get("blob") or "blob.bin")
        shutil.copyfile(blob_path, d / blob_name)
    manifest = {
        "artifact_type": artifact_type,
        "ref": ref,
        "sha256": digest,
        "tool": provenance.get("tool"),
        "tool_version": provenance.get("version"),
        "schema": _schema_hint(artifact_type),
    }
    (d / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    with open(d / "SOURCES.jsonl", "w") as f:              # provenance ledger (framestore shape)
        f.write(json.dumps({**provenance, "ref": ref}, sort_keys=True) + "\n")
    return {"artifact_type": artifact_type, "ref": ref, "dir": str(d),
            "manifest": manifest, "sources": str(d / "SOURCES.jsonl"), "payload": payload}


def load_artifact(root: str, ref: str) -> dict | None:
    """Resolve a stored artifact by its cas ref → {artifact_type, ref, payload, manifest}. None if absent.
    A re-run that cache-hits reads the artifact back from here (never recomputes)."""
    try:
        _, _, rest = ref.partition("cas://tool/")
        artifact_type, _, digest = rest.partition("/")
        digest = digest.replace("sha256-", "")
        d = pathlib.Path(root) / artifact_type / digest
        payload = json.loads((d / "artifact.json").read_bytes())
        manifest = json.loads((d / "manifest.json").read_text())
        return {"artifact_type": artifact_type, "ref": ref, "payload": payload, "manifest": manifest,
                "dir": str(d), "sources": str(d / "SOURCES.jsonl")}
    except Exception:  # noqa: BLE001 — a missing/garbled ref is a miss, not a crash
        return None


def _schema_hint(artifact_type: str) -> dict:
    """The minimal shape a consumer/validator expects per type (also used by edit_plan's block gate)."""
    return {
        "cut-list": {"segments": "[{t0,t1,keep}]"},        # kept spans over the source timeline
        "scenes": {"scenes": "[{t0,t1}]"},                 # shot boundaries
        "word-timings": {"words": "[{t0,t1,text}]"},       # per-word onsets
        "normalized-audio": {"blob": "audio.<ext>", "audio_sha256": "<hex>",
                             "codec": "...", "duration": "s"},  # sidecar audio + its content hash
    }[artifact_type]


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    import tempfile
    root = tempfile.mkdtemp(prefix="edit_studio_artifacts_")

    cut = {"segments": [{"t0": 0.0, "t1": 2.0, "keep": True}, {"t0": 2.0, "t1": 3.0, "keep": False}]}
    prov = {"tool": "silence-cut", "version": "deadbeef", "input_hash": "abc", "params": {"floor_db": -30}}

    h1 = store_artifact(root, "cut-list", cut, provenance=prov)
    assert h1["ref"].startswith("cas://tool/cut-list/sha256-"), h1["ref"]

    # determinism: the same payload hashes/stores to the SAME ref (part of the cache key).
    h2 = store_artifact(root, "cut-list", dict(cut), provenance=prov)
    assert h1["ref"] == h2["ref"], ("same payload must be content-addressed identically", h1["ref"], h2["ref"])

    # a different payload → a different ref.
    cut2 = {"segments": [{"t0": 0.0, "t1": 5.0, "keep": True}]}
    assert store_artifact(root, "cut-list", cut2, provenance=prov)["ref"] != h1["ref"], "different bytes differ"

    # round-trip: load by ref returns the exact payload + manifest + a provenance ledger on disk.
    back = load_artifact(root, h1["ref"])
    assert back and back["payload"] == cut and back["artifact_type"] == "cut-list", back
    recs = [json.loads(l) for l in open(h1["sources"]) if l.strip()]
    assert recs and recs[0]["tool"] == "silence-cut" and recs[0]["ref"] == h1["ref"], recs

    # an unknown artifact_type is refused (the shared-kind gate).
    try:
        store_artifact(root, "private-thing", cut, provenance=prov)
        assert False, "unknown artifact_type must raise"
    except ValueError:
        pass

    # a missing ref is a miss, not a crash.
    assert load_artifact(root, "cas://tool/cut-list/sha256-nope") is None

    # Phase 3: a normalized-audio artifact carries a binary blob sidecar; the cas ref is content-
    # addressed on the payload (which includes the audio hash), and the blob is resolvable off `dir`.
    import os as _os
    src_audio = _os.path.join(root, "src.wav")
    open(src_audio, "wb").write(b"RIFFfake-wav-bytes")
    ap = {"blob": "audio.wav", "audio_sha256": "a" * 64, "codec": "pcm_s16le", "duration": 1.2}
    h = store_artifact(root, "normalized-audio", ap, provenance={"tool": "edit.audio_normalize",
                       "version": "v1", "input_hash": "xx", "params": {"normalize": True}}, blob_path=src_audio)
    assert h["ref"].startswith("cas://tool/normalized-audio/sha256-"), h["ref"]
    blob = _os.path.join(h["dir"], "audio.wav")
    assert _os.path.isfile(blob) and open(blob, "rb").read() == b"RIFFfake-wav-bytes", "blob sidecar written"
    back = load_artifact(root, h["ref"])
    assert back and back["payload"]["audio_sha256"] == "a" * 64 and _os.path.isfile(
        _os.path.join(back["dir"], back["payload"]["blob"])), "blob resolvable off the loaded dir"
    # same payload (same audio hash) → same ref; a different audio hash → a different ref.
    assert store_artifact(root, "normalized-audio", dict(ap), provenance={"tool": "t", "version": "v"},
                          blob_path=src_audio)["ref"] == h["ref"], "content-addressed on the payload"
    assert content_ref("normalized-audio", {**ap, "audio_sha256": "b" * 64}) != h["ref"], "different audio differs"
    print("edit_studio.tools.artifacts self-check: OK (cas ref + manifest + provenance + audio blob sidecar)")


if __name__ == "__main__":
    _self_check()
