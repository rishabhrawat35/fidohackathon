-- node: edit_studio.registry
-- Processing tools (Developer ask 9) — a SECOND capability kind beside styles.
-- A tool turns raw footage/audio into a typed, reusable artifact (cut-list, scenes,
-- word-timings). Tools are registered SEPARATELY from styles so no style-only field
-- (styles.shape / styles.engine_stack) and no locked edit-job field (plan_ref / seed)
-- is touched. A tool RUN reuses edit_jobs + edit_assets (no new job/cache tables),
-- discriminated by edit_jobs.job_kind so a tool-run cache lookup can never return a
-- Build job and vice-versa (R-8 collision guard — structural, not hash-domain alone).

-- ---------- tools (the shared catalog, sibling to `styles`) ----------
-- One row per (id, version). A version is NEVER hard-deleted while an artifact pins it
-- (retired_at set, like styles) so a prior artifact still resolves its exact tool. The
-- version is a commit-hash pin; source_hash is the content hash over the vendored folder
-- (reject a silent overwrite at the same id@version with changed bytes). All the
-- capability-contract metadata (artifact_type, input_kinds, params_schema, provenance,
-- license, determinism, runtime, entrypoint) is stored as JSON TEXT, same as styles.
CREATE TABLE IF NOT EXISTS tools (
    id              TEXT NOT NULL,
    version         TEXT NOT NULL,              -- commit-hash pin (immutable)
    name            TEXT,
    source          TEXT,                       -- JSON {repo, commit, license, path}
    artifact_type   TEXT NOT NULL,              -- shared typed kind: cut-list | scenes | word-timings
    input_kinds     TEXT NOT NULL DEFAULT '[]', -- JSON array: footage | audio | video
    params_schema   TEXT NOT NULL DEFAULT '{}', -- JSON: {param: {type, default}}
    provenance      TEXT,                       -- ref to the folder's PROVENANCE.md
    license         TEXT,                       -- SPDX-ish id (tool-code license)
    determinism     TEXT,                       -- JSON {seeded, note}
    runtime         TEXT NOT NULL DEFAULT '[]', -- JSON array of runtime tokens (ffmpeg | auto-editor | ...)
    entrypoint      TEXT,                       -- "<folder>:run" — the vendored runner
    source_hash     TEXT,                       -- content hash over the vendored tool folder
    retired_at      TEXT,                       -- soft-delete; NULL = live
    created_at      TEXT NOT NULL,
    PRIMARY KEY (id, version)
);

-- ---------- edit_jobs.job_kind (keyspace discriminator) ----------
-- A Build and a tool run both live in edit_jobs keyed by `seed`. Without a discriminator
-- a tool-run lookup could cache-hit a Build job (the existing lookup selects on seed only).
-- Default 'build' so every existing row (and every Build) reads as a build; a tool run
-- sets job_kind='tool'. The cache lookups filter on it (repo.find_cached / find_cached_tool).
ALTER TABLE edit_jobs ADD COLUMN job_kind TEXT NOT NULL DEFAULT 'build';  -- build | tool

CREATE INDEX IF NOT EXISTS idx_edit_jobs_kind_seed ON edit_jobs (job_kind, seed, created_at);
