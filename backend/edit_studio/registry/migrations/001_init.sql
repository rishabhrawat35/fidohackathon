-- node: edit_studio.registry
-- Edit Studio — initial persistence schema.
-- Portable, standard SQL only (SQLite 3.24+ / Postgres 9.5+): no AUTOINCREMENT,
-- no WITHOUT ROWID. Arrays (content_types, engine_stack, style_ids) and the
-- lineage recipe are stored as JSON TEXT — SQLite has no array type and the repo
-- already keeps JSON in TEXT columns (competitor_research.metric_configs.json).
-- Timestamps are ISO-8601 UTC strings, like every other table in the platform.
--
-- The 4 engine-locked fields (engine/README.md "Registry-schema touchpoint",
-- DECIDED 2026-11-10) keep their exact names: styles.shape, styles.engine_stack
-- (the renderer's branch inputs) and edit_jobs.plan_ref, edit_jobs.seed (the EDL
-- ref + cache key). Everything else here is W6's design.

-- ---------- styles (the shared catalog) ----------
-- Public by default; a private style is visible only to its owner (owner = account
-- key). One row per (id, version): versions coexist so a job that pinned an old
-- version still resolves. A version is NEVER hard-deleted while a job references it
-- — it is RETIRED (retired_at set), so prior jobs keep resolving (plan replay).
-- shape + engine_stack are the LOCKED renderer branch inputs. Synced from
-- styles/harness + the per-style manifest by registry.sync.sync_styles (idempotent).
CREATE TABLE IF NOT EXISTS styles (
    id              TEXT NOT NULL,
    version         TEXT NOT NULL,
    family          TEXT,
    owner           TEXT,                       -- account key for a private/authored style; NULL = public
    visibility      TEXT NOT NULL DEFAULT 'public',  -- public | private
    content_types   TEXT NOT NULL DEFAULT '[]', -- JSON array: reel|story|carousel|image
    shape           TEXT,                       -- LOCKED: modular-webgl|modular-canvas2d|inline-single-file|inline-footage
    engine_stack    TEXT NOT NULL DEFAULT '[]', -- LOCKED: JSON array, renderer GPU branch input
    thumbnail       TEXT,
    source_ref      TEXT,                       -- repo@commit:path (vendored origin)
    provenance      TEXT,                       -- ref to PROVENANCE.md
    spec_ref        TEXT,                       -- ref to STYLE.md (the grammar)
    code_ref        TEXT,                       -- ref to render/ (the code authored against)
    origin          TEXT,                       -- vendored | authored | hybrid
    lineage         TEXT,                       -- JSON recipe for authored/hybrid, else NULL
    retired_at      TEXT,                       -- soft-delete; NULL = live
    created_at      TEXT NOT NULL,
    PRIMARY KEY (id, version)
);

-- ---------- edit_jobs (one row per Build) ----------
-- PRIVATE per account (physical isolation: one DB file per account). `account` is
-- stored for provenance / defense-in-depth. `seed` (snapshot_seed, LOCKED) is the
-- cache key; a cache hit = an existing job with the same seed. `plan_ref` (LOCKED)
-- points at the stored EDL that Re-render replays. style_ids is a JSON array of
-- "id@version" so a retired style stays resolvable.
CREATE TABLE IF NOT EXISTS edit_jobs (
    id              TEXT PRIMARY KEY,
    account         TEXT NOT NULL,
    style_ids       TEXT NOT NULL DEFAULT '[]', -- JSON array of "id@version"
    prompt          TEXT,
    content_type    TEXT,
    target_aspect   TEXT,
    plan_ref        TEXT,                       -- LOCKED: stored EDL ref
    seed            TEXT NOT NULL,              -- LOCKED: snapshot_seed() cache key
    status          TEXT NOT NULL DEFAULT 'pending',  -- pending | rendering | done | failed
    created_at      TEXT NOT NULL
);

-- Cache lookup: find the newest job with a given seed.
CREATE INDEX IF NOT EXISTS idx_edit_jobs_seed ON edit_jobs (seed, created_at);

-- ---------- edit_assets (the hosted outputs) ----------
-- PRIVATE per account. One row per rendered output hosted on Drive.
CREATE TABLE IF NOT EXISTS edit_assets (
    id              TEXT PRIMARY KEY,
    job_id          TEXT NOT NULL,
    account         TEXT NOT NULL,
    kind            TEXT,                       -- video | thumbnail | poster ...
    drive_ref       TEXT,
    duration        REAL,
    aspect          TEXT,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_edit_assets_job ON edit_assets (job_id, created_at);

-- ---------- edit_feedback (👍 / 👎 / report) ----------
-- PRIVATE per account.
CREATE TABLE IF NOT EXISTS edit_feedback (
    id              TEXT PRIMARY KEY,
    asset_id        TEXT NOT NULL,
    account         TEXT NOT NULL,
    rating          TEXT,                       -- up | down | report
    note            TEXT,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_edit_feedback_asset ON edit_feedback (asset_id, created_at);
