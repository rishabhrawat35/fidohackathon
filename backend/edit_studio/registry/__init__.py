# node: edit_studio.registry
"""Edit Studio persistence: the per-account styles / edit_jobs / edit_assets /
edit_feedback store + the seed-keyed cache. The surface the Build glue calls.

    from edit_studio.registry import store, repo, sync
    s = store.open_store()              # active account (config.use_account)
    sync.sync_styles(s)                 # catalog -> db, idempotent
    repo.find_cached(s, seed)           # cache hit/miss by snapshot_seed
"""
from edit_studio.registry.store import open_store, EditStore  # noqa: F401
from edit_studio.registry.sync import sync_styles, styles_feed  # noqa: F401
from edit_studio.registry.repo import (  # noqa: F401
    create_job, settle_job, find_cached, record_asset, add_feedback,
    list_styles, resolve_style, retire_style, snapshot_seed,
)
