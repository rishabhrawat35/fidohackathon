# node: config
"""The one place everything reads account settings from.

Single source of truth: product/config.json (git-ignored). It holds the active
account's identifiers and settings. Secrets may be inline, or kept in a .env and
referenced as "FROM_ENV:VAR_NAME". No other file hardcodes an account, id, or key.

Switch influencer / business profile = edit config.json only.

    from config import account, setting, feature_on, use_account
    use_account(key)            # bind this account to the context (IG client + DB paths read it)
    acc = account()             # {platform, user_id, app_id, app_secret, access_token}
"""
import json
import os
import sys

_HERE = os.path.abspath(__file__)
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(_HERE))))
CONFIG = os.path.join(REPO_ROOT, "product", "config.json")
EXAMPLE = os.path.join(REPO_ROOT, "product", "config.example.json")
_SAT = os.path.join(REPO_ROOT, "social-api-tests")

# Where secrets referenced by FROM_ENV may live. First match wins.
_ENV_FILES = [
    os.path.join(REPO_ROOT, "product", ".env"),
    os.path.join(REPO_ROOT, ".env"),
    os.path.join(REPO_ROOT, "social-api-tests", ".env"),
]

# IG_* env names the verified client (ig.py / common.py) reads.
def _load_env_files():
    for path in _ENV_FILES:
        if not os.path.exists(path):
            continue
        for line in open(path):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def _config_path():
    """The config file to read. CREATOR_CONFIG env override is a TEST-ONLY seam so
    self-checks can point at a hermetic temp config (CI provisions none); unset in
    production, where the real config.json (else the committed example) is used."""
    p = os.environ.get("CREATOR_CONFIG")
    if p:
        return p
    return CONFIG if os.path.exists(CONFIG) else EXAMPLE


def _load():
    with open(_config_path()) as f:
        return json.load(f)


def _resolve(val):
    """Resolve a 'FROM_ENV:NAME' reference to its env value; pass literals through."""
    if isinstance(val, str) and val.startswith("FROM_ENV:"):
        _load_env_files()
        name = val.split(":", 1)[1]
        v = os.environ.get(name, "")
        if not v:
            raise RuntimeError(f"config references {val} but {name} is not set")
        return v
    return val


def account(account_id=None):
    """Return the active (or named) account with secrets resolved."""
    cfg = _load()
    aid = account_id or active_account_key()
    acc = cfg.get("accounts", {}).get(aid)
    if not acc:
        raise RuntimeError(f"account '{aid}' not found in config")
    return {k: _resolve(v) for k, v in acc.items()}


# --------------------------------------------------------------------------- #
# Multi-tenant: which influencer account is active for THIS execution context.
# The active account rides a ContextVar (account_ctx.current_account), set per
# request by the host-app middleware and per iteration by the schedulers. anyio
# copies the context into FastAPI's sync threadpool, so handlers + the IG client
# (common.env) observe it. A single global active_account is only the fallback
# default (CLI / one-account / no header).  # ponytail: contextvar, not a global.
# --------------------------------------------------------------------------- #
def _account_ctx():
    """The ONE contextvar module (unique name — the `common` namespace pkg can't
    shadow it). Imported the same way here, in common.env, and in the middleware."""
    if _SAT not in sys.path:
        sys.path.insert(0, _SAT)
    import account_ctx
    return account_ctx


def accounts():
    """All configured account keys -> their display label (slug if none set)."""
    accs = _load().get("accounts", {})
    return {k: (v.get("label") or k) for k, v in accs.items()}


def default_account_key():
    """The fallback account key (config active_account, else the first configured)."""
    cfg = _load()
    aid = cfg.get("active_account")
    if aid and aid in cfg.get("accounts", {}):
        return aid
    accs = list(cfg.get("accounts", {}).keys())
    return accs[0] if accs else None


def active_account_key():
    """The account key for THIS context: the contextvar's, else the default."""
    acc = _account_ctx().current_account.get(None)
    if acc and acc.get("_key"):
        return acc["_key"]
    return default_account_key()


def use_account(account_id=None):
    """Bind an influencer account to THIS context (request / worker / CLI step).

    Resolves the account's IG_* secrets once and tags it with its slug, so both the
    IG client (common.env) and the per-account DB paths key off the same object.
    Returns the reset token; pass it to reset_account() in a finally. Raises if the
    account_id is unknown (the caller 400s)."""
    aid = account_id or default_account_key()
    acc = dict(account(aid))        # resolved IG_* dict (raises on unknown)
    acc["_key"] = aid
    return _account_ctx().current_account.set(acc)


def reset_account(token):
    """Undo a use_account() binding (in a finally)."""
    try:
        _account_ctx().current_account.reset(token)
    except (ValueError, LookupError):
        pass


def require_account_key():
    """The account bound to THIS context, or RAISE — the FAIL-CLOSED resolver (RCA tenant-context).

    Unlike active_account_key(), this never falls back to the default account. Use it at tenant-write
    and credential boundaries (the IG client, a per-account DB write on a worker) so an unbound worker
    thread errors loudly instead of silently acting on / publishing from the DEFAULT account. Reads
    (dashboards, CLI single-account) keep using active_account_key()."""
    acc = _account_ctx().current_account.get(None)
    if acc and acc.get("_key"):
        return acc["_key"]
    raise RuntimeError(
        "no account bound to this context — a tenant-scoped operation must run under "
        "config.use_account(<key>). Worker threads must re-bind: a ContextVar does not cross into a "
        "new threading.Thread (use config.spawn_bound).")


def spawn_bound(target, *, account, name=None, daemon=True, args=(), kwargs=None):
    """Start a daemon thread that binds `account` INSIDE the thread before running `target`.

    A ContextVar does not propagate into a new threading.Thread, so a worker spawned the plain way reads
    the DEFAULT account (the fail-open the RCA found). This captures the account at spawn and re-binds it
    in the thread (what scheduler._work / edit_studio._do_build did by hand). Fails closed: `account`
    must be a real key. Returns the started Thread."""
    import threading
    if not account:
        raise ValueError("spawn_bound requires an account key (fail-closed; no default fallback)")
    kw = kwargs or {}

    def _run():
        tok = use_account(account)
        try:
            target(*args, **kw)
        finally:
            reset_account(tok)
    t = threading.Thread(target=_run, name=name, daemon=daemon)
    t.start()
    return t


def account_scoped(path, account_id=None):
    """Insert the active account key as a directory before the final path component,
    so each influencer gets physically separate files:
        .status/competitor_research.db -> .status/<key>/competitor_research.db
        .status/media                  -> .status/<key>/media
    This is how per-account isolation is enforced (D2): one SQLite file per account,
    zero query rewrites. db_for() ignores no config — it scopes whatever base path the
    store resolved, so a migrated file under <key>/ is found (SEV-3)."""
    key = account_id or active_account_key()
    if not key:
        # No account resolvable means a misconfig (zero accounts / nothing bound). Fail LOUDLY
        # instead of silently routing account-scoped data into a shared .status/default/ bucket.
        raise RuntimeError("no account resolvable for account_scoped path; bind an account "
                           "(config.use_account) or configure a default account")
    # defense-in-depth: this is a filesystem boundary. Callers validate keys via
    # account()/add_account, but strip anything non-slug here so a stray key can
    # never traverse out of its dir.
    key = "".join(c for c in str(key) if c in _SLUG_OK) or "default"
    d, leaf = os.path.split(path.rstrip(os.sep))
    return os.path.join(d, key, leaf)


def setting(path, default=None):
    """Read a dotted setting, e.g. setting('publish.require_confirm')."""
    node = _load().get("settings", {})
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def feature_on(name):
    return bool(_load().get("features", {}).get(name, False))


def bootstrap(account_id=None):
    """Bind an account to THIS context (the single source of truth) so the verified IG
    client resolves its creds. Prefer config.use_account() directly.

    RCA tenant-context (d): this used to copy the account's IG_* into process-wide
    os.environ — a SECOND source of truth that never reset, so once any account booted,
    an unbound read elsewhere could leak that account's token into another tenant's run.
    It now binds the context instead. With no account_id: keep an already-bound account
    (workers bind per-job), else bind the default (the CLI path). Never writes os.environ."""
    if account_id is not None:
        use_account(account_id)
    else:
        try:
            require_account_key()                  # already bound -> keep this tenant
        except RuntimeError:
            use_account(default_account_key())     # CLI: bind the default (contextvar, not env)
    return account()


# --------------------------------------------------------------------------- #
# write path (the Settings "gear"). The ONLY writer of config.json.
# --------------------------------------------------------------------------- #
def _deep_merge(dst, src):
    """Recursively merge src into dst (dicts merge, scalars/lists replace)."""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = v
    return dst


def _validate_settings(settings):
    """Guard the one setting that gates downloads + virality. Raises ValueError."""
    cr = settings.get("competitor_research", {})
    v = cr.get("viral", {})
    if "threshold" in v:
        t = v["threshold"]
        if not isinstance(t, (int, float)) or t <= 0:
            raise ValueError(f"viral.threshold must be a number > 0, got {t!r}")
    for key in ("window_posts", "window_days"):
        if key in v:
            w = v[key]
            if not isinstance(w, int) or isinstance(w, bool) or w <= 0:
                raise ValueError(f"viral.{key} must be an int > 0, got {w!r}")


import fcntl  # noqa: E402  POSIX advisory lock (darwin/linux) for config RMW

_LOCK = os.path.join(REPO_ROOT, "product", ".config.lock")
_SLUG_OK = set("abcdefghijklmnopqrstuvwxyz0123456789-_")


def _locked_rmw(mutate):
    """Read-modify-write config.json under an exclusive file lock, atomically.
    Serializes concurrent writers (a settings save vs. two account adds) so none
    is lost (the whole-file RMW race). `mutate(cfg)` edits the raw dict in place."""
    with open(_LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(CONFIG) as f:
                cfg = json.load(f)
        except FileNotFoundError:
            cfg = _load()
        mutate(cfg)
        tmp = CONFIG + ".tmp"
        with open(tmp, "w") as f:
            json.dump(cfg, f, indent=2)
            f.write("\n")
        os.replace(tmp, CONFIG)
        return cfg


def add_account(key, user_id, app_id, access_token, app_secret, label=None,
                platform="instagram"):
    """Add a new influencer account to config.json (the switcher's source of truth).

    Enrolls the account in NO feature — it writes cfg["accounts"] only. The new page
    is silent (no stories, insights, or orchestrator) until you opt it in explicitly
    with enroll_account(key, feature). Onboarding must NOT hand-edit the roster arrays.

    Secrets may be inline or `FROM_ENV:NAME` refs (preferred — the raw value never
    lands on disk). Raises on a bad slug or a duplicate. Its per-account DBs are
    created lazily on first use (open_store migrates a fresh file). File-locked."""
    key = (key or "").strip().lower()
    if not key or any(c not in _SLUG_OK for c in key):
        raise ValueError("account key must be a slug [a-z0-9-_]")

    def _mut(cfg):
        accs = cfg.setdefault("accounts", {})
        if key in accs:
            raise ValueError(f"account '{key}' already exists")
        accs[key] = {"platform": platform, "user_id": user_id, "app_id": app_id,
                     "app_secret": app_secret, "access_token": access_token}
        if label:
            accs[key]["label"] = label
    _locked_rmw(_mut)
    return key


# --------------------------------------------------------------------------- #
# Feature enrollment (the guardrail). add_account() enrolls a new account in NOTHING
# — it only writes cfg["accounts"]. A new page is therefore SILENT until it is opted
# into a feature HERE, on purpose. This is the one sanctioned door; onboarding must
# never hand-edit the roster arrays (that is how a page silently started getting
# stories). feature: 'stories' (daily schedule), 'stories:<type>' (one story type),
# 'insights', or 'content_orchestrator'.
# --------------------------------------------------------------------------- #
_FEATURE_ROSTER = {
    "stories": ("story_studio", "schedule", "accounts"),
    "insights": ("insights", "accounts"),
    "content_orchestrator": ("content_orchestrator", "accounts"),
    "dm_automation": ("dm_automation", "accounts"),
    # dm_automation LIVE-SEND opt-in: an account in `dm_automation` is polled + reconciled,
    # but the worker only sends REAL DMs for accounts ALSO enrolled here. A new account is
    # dry-run (polls + logs "would send") until this deliberate, file-locked opt-in. The
    # single source of truth for live sending — never a CLI flag.
    "dm_live": ("dm_automation", "dm_live", "accounts"),
    # Trend Radar opt-in content/metric sources (Google News is always on, not a roster).
    "trend_radar_hackernews": ("trend_radar", "sources", "hackernews", "accounts"),
    "trend_radar_wikipedia": ("trend_radar", "sources", "wikipedia", "accounts"),
    # Email content agent MASTER opt-in: the daily email runs ONLY for accounts enrolled
    # here (tick_all gates on it), so a new account gets no email until explicitly turned on.
    "email_agent": ("content_orchestrator", "email", "accounts"),
    # Email content agent (slice 2) opt-in FORMATS. math_questions (and other Q&A story
    # types) ride the existing stories:<type> rosters; carousel + reel are their own
    # opt-in so a batch gains them only when the account is explicitly enrolled.
    "email_carousel": ("content_orchestrator", "email", "carousel", "accounts"),
    "email_reel": ("content_orchestrator", "email", "reel", "accounts"),
}


def _roster_for(cfg, feature):
    """Return the roster list for `feature`, creating the path if absent. Supports
    'stories:<story_type>' for a single story type's roster. Raises on unknown."""
    s = cfg.setdefault("settings", {})
    if feature.startswith("stories:"):
        t = feature.split(":", 1)[1]
        node = s.setdefault("story_studio", {}).setdefault("story_types", {}).get(t)
        if node is None:
            raise ValueError(f"no story type '{t}'")
        return node.setdefault("accounts", [])
    path = _FEATURE_ROSTER.get(feature)
    if not path:
        raise ValueError(f"unknown feature '{feature}' "
                         f"(known: {list(_FEATURE_ROSTER)} or 'stories:<type>')")
    node = s
    for k in path[:-1]:
        node = node.setdefault(k, {})
    return node.setdefault(path[-1], [])


def enroll_account(key, feature):
    """Explicitly opt an EXISTING account into one feature's roster. The ONLY
    sanctioned way to turn a feature on for an account — so enrollment is a deliberate,
    file-locked, auditable action, never a side effect of adding the account."""
    key = (key or "").strip().lower()

    def _mut(cfg):
        if key not in cfg.get("accounts", {}):
            raise ValueError(f"no such account '{key}' — add it with add_account() first")
        arr = _roster_for(cfg, feature)
        if key not in arr:
            arr.append(key)
    _locked_rmw(_mut)
    return key


def unenroll_account(key, feature):
    """Remove an account from one feature's roster (the inverse of enroll_account)."""
    key = (key or "").strip().lower()

    def _mut(cfg):
        arr = _roster_for(cfg, feature)
        if key in arr:
            arr.remove(key)
    _locked_rmw(_mut)
    return key


def remove_account(key):
    """LOW-LEVEL: remove an account from config.json ONLY (leaves its data dirs in place).
    Prefer retire_account(key, confirm=True), the sanctioned REVERSIBLE public path, which
    archives the data first — calling this plus a manual data-dir delete is how riranaut was
    nearly lost. Refuses the active default or the last account. File-locked. Does NOT scrub
    feature rosters — unenroll_account first, or the scheduler's live-account check skips it."""
    key = (key or "").strip().lower()

    def _mut(cfg):
        accs = cfg.get("accounts", {})
        if key not in accs:
            raise ValueError(f"account '{key}' not found")
        if len(accs) <= 1:
            raise ValueError("cannot remove the last account")
        if cfg.get("active_account") == key:
            raise ValueError("cannot remove the active default account; switch default first")
        del accs[key]
    _locked_rmw(_mut)
    return key


# --------------------------------------------------------------------------- #
# Reversible account retirement (data-safety guardrail). An account's data lived in
# several per-account dirs across products; the old removal path hard-deleted them with
# shutil.rmtree (no backup, no undo) — that is how riranaut was nearly lost. Every
# destructive account path now goes through archive_account_data (reversible move to
# .removed-accounts) so a removal is ALWAYS restorable.
# --------------------------------------------------------------------------- #
# Canonical per-account data roots (each holds a <key>/ subdir). Centralized so no caller
# can operate on a partial list and leave data behind (or delete only some of it).
_ACCOUNT_DATA_ROOTS = (
    "product/.status",
    "product/.data",
    "product/src/competitor_research/.status",
    "product/src/trend_radar/.data",
    "product/src/story_studio/.status",
    "product/src/story_studio/output",
    "product/src/content_studio/.status",
    "product/src/content_orchestrator/.status",
    "product/src/insights/.status",
    "product/src/edit_studio/.status",
    "product/src/asks/.status",
)


def _slug_key(key):
    """Lowercase + strip to slug chars — the SAME filesystem-boundary sanitation account_scoped
    uses — so a key can never traverse out of its data dir via archive/restore."""
    return "".join(c for c in (key or "").strip().lower() if c in _SLUG_OK)


def _within(base, path):
    """True iff `path` resolves inside `base` (realpath) — guards against a manifest/key escaping."""
    base_r, p_r = os.path.realpath(base), os.path.realpath(path)
    return p_r == base_r or p_r.startswith(base_r + os.sep)


def account_data_dirs(key, *, base=None, roots=None):
    """Existing per-account data dirs for `key`: list of (abs_path, flat_archive_name)."""
    base = base or REPO_ROOT
    roots = roots if roots is not None else _ACCOUNT_DATA_ROOTS
    key = _slug_key(key)
    out = []
    for rel in roots:
        d = os.path.join(base, rel, key)
        if key and os.path.isdir(d):
            flat = rel.replace("/", "__") + "__" + key
            out.append((d, flat))
    return out


def archive_account_data(key, *, ts=None, base=None, roots=None, dest=None):
    """REVERSIBLY move all of `key`'s per-account data dirs into
    <base>/product/.removed-accounts/<key>-<ts>/, writing a _manifest.json that maps each archived
    dir back to its original path. Returns the archive dir, or None if there was no data. ATOMIC and
    non-destructive: a fresh archive dir is required (never reuses one), and if any move fails midway
    it rolls back every move it already did and removes the partial archive — so it can NEVER leave
    data half-moved and NEVER deletes. Undo a completed archive with restore_account_data."""
    import datetime as _dt
    import shutil
    base = base or REPO_ROOT
    dest = dest or os.path.join(base, "product", ".removed-accounts")
    key = _slug_key(key)
    dirs = account_data_dirs(key, base=base, roots=roots)
    if not dirs:
        return None
    ts = ts or _dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")   # microseconds: no same-second clash
    archive = os.path.join(dest, f"{key}-{ts}")
    if os.path.exists(archive):
        raise RuntimeError(f"archive dir already exists, refusing to reuse: {archive}")
    os.makedirs(archive)
    manifest, done = {}, []
    try:
        for d, flat in dirs:
            moved = os.path.join(archive, flat)
            shutil.move(d, moved)
            done.append((moved, d))
            manifest[flat] = os.path.relpath(d, base)
        with open(os.path.join(archive, "_manifest.json"), "w") as f:
            json.dump({"key": key, "archived_at": ts, "dirs": manifest}, f, indent=2)
    except Exception:
        for moved, orig in reversed(done):      # undo every move -> no stranded, no manifest-less state
            try:
                shutil.move(moved, orig)
            except Exception:
                pass
        shutil.rmtree(archive, ignore_errors=True)
        raise
    return archive


def restore_account_data(archive_dir, *, base=None):
    """Undo archive_account_data using the archive's _manifest.json. ALL-OR-NOTHING: every target is
    validated first (resolves inside base, and does not already exist) and only then moved, so a
    conflict or an escaping path can never leave a half-restored state. Returns the restored paths."""
    import shutil
    base = base or REPO_ROOT
    with open(os.path.join(archive_dir, "_manifest.json")) as f:
        man = json.load(f)
    moves = []                                  # pass 1: resolve + validate before touching anything
    for flat, rel in (man.get("dirs") or {}).items():
        src = os.path.join(archive_dir, flat)
        dst = os.path.join(base, rel)
        if not _within(base, dst):
            raise RuntimeError(f"manifest path escapes the base dir, refusing: {rel!r}")
        if os.path.exists(dst):
            raise RuntimeError(f"restore target already exists, refusing to overwrite: {dst}")
        moves.append((src, dst, rel))
    restored = []                               # pass 2: move (all targets were clear a moment ago)
    for src, dst, rel in moves:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        restored.append(rel)
    return restored


def retire_account(key, *, confirm=False):
    """The ONE sanctioned, REVERSIBLE way to remove an account: archive all its per-account data
    (restorable) THEN remove it from config.json. Requires confirm=True. If the config removal is
    refused (last / active-default account), the archive is rolled back so no data is left moved.
    Returns {"key", "archive"} (archive is None if the account had no data on disk)."""
    key = (key or "").strip().lower()
    if not confirm:
        raise ValueError("retire_account requires confirm=True "
                         "(removes an account; its data is archived to .removed-accounts, not deleted)")
    if key not in accounts():
        raise ValueError(f"account '{key}' not found")
    archive = archive_account_data(key)   # self-atomic: its own partial failure rolls itself back
    try:
        remove_account(key)
    except Exception:
        if archive:                       # removal refused -> undo the archive (no half-done state)
            import shutil
            restore_account_data(archive)
            shutil.rmtree(archive, ignore_errors=True)   # drop the now-empty archive (manifest only)
        raise
    return {"key": key, "archive": archive}


def enrolled_features(key):
    """Which feature rosters `key` appears in. Empty list = the account was ADDED but is not yet
    enrolled in anything (e.g. set up by hand) — 'pending', NOT an orphan to purge."""
    key = (key or "").strip().lower()
    cfg = _load()
    feats = []
    for feature in _FEATURE_ROSTER:
        try:
            if key in _roster_for(cfg, feature):
                feats.append(feature)
        except Exception:
            pass
    types = ((cfg.get("settings", {}) or {}).get("story_studio", {}) or {}).get("story_types", {}) or {}
    for t, node in types.items():
        if key in ((node or {}).get("accounts") or []):
            feats.append(f"stories:{t}")
    return feats


def pending_accounts():
    """Accounts present in config but enrolled in NO feature roster. These are 'added, pending
    enrollment' (often set up by hand) — they are NOT orphans. Removing one is DATA LOSS (this is
    how riranaut was nearly lost). Any reconcile/cleanup must FLAG these, never auto-delete them."""
    return [k for k in accounts() if not enrolled_features(k)]


def update_settings(updates):
    """Merge `updates` into config.json's `settings` block and write it atomically.

    The Settings gear's only write path. It NEVER touches `accounts` or
    `features`, so `FROM_ENV:` secret refs (which live under accounts) are
    preserved on disk exactly as written — a resolved secret is never persisted,
    because the raw file is loaded (unresolved) and those sections are copied
    through verbatim. `updates` is a nested dict merged under `settings`, e.g.
    {"competitor_research": {"viral": {"threshold": 6.0}}}. Validates before
    writing. -> the new settings dict.
    """
    if not isinstance(updates, dict):
        raise ValueError("updates must be a dict merged under settings")
    if "accounts" in updates or "features" in updates:
        raise ValueError("update_settings writes settings only; it never alters "
                         "accounts or features")

    def _mut(cfg):                      # raw, UNRESOLVED (FROM_ENV refs intact)
        settings = cfg.setdefault("settings", {})
        _deep_merge(settings, updates)
        _validate_settings(settings)
    cfg = _locked_rmw(_mut)             # file-locked + atomic; never lost/half-written
    return cfg.get("settings", {})


def _self_check():
    """HERMETIC self-check for the data-safety guardrails. Uses a throwaway temp base only —
    it NEVER reads or mutates the real config.json or any real per-account data dir."""
    import shutil
    import tempfile

    base = tempfile.mkdtemp(prefix="cfg-safety-")
    try:
        # build two fake per-account data dirs for 'acctx' under temp roots
        roots = ("product/.status", "product/src/story_studio/output")
        for rel in roots:
            d = os.path.join(base, rel, "acctx")
            os.makedirs(d)
            with open(os.path.join(d, "data.txt"), "w") as f:
                f.write("precious")
        # a dir for a DIFFERENT account must be untouched
        other = os.path.join(base, "product/.status", "accty")
        os.makedirs(other)

        # archive -> the account's dirs move out, the other account's dir stays
        arch = archive_account_data("acctx", base=base, roots=roots, ts="T",
                                    dest=os.path.join(base, "product", ".removed-accounts"))
        assert arch and os.path.isdir(arch), "archive dir created"
        assert not os.path.isdir(os.path.join(base, "product/.status", "acctx")), "data moved out"
        assert os.path.isdir(other), "a DIFFERENT account's data is never touched"
        assert os.path.isfile(os.path.join(arch, "_manifest.json")), "manifest written"

        # restore -> everything comes back to its exact original location, bytes intact
        restored = restore_account_data(arch, base=base)
        assert len(restored) == 2, restored
        back = os.path.join(base, "product/.status", "acctx", "data.txt")
        assert os.path.isfile(back) and open(back).read() == "precious", "restored byte-for-byte"

        # restore refuses to overwrite an existing target (no silent clobber)
        arch2 = archive_account_data("acctx", base=base, roots=roots, ts="T2",
                                     dest=os.path.join(base, "product", ".removed-accounts"))
        os.makedirs(os.path.join(base, "product/.status", "acctx"))  # recreate a conflicting target
        try:
            restore_account_data(arch2, base=base)
            raise AssertionError("restore must refuse to overwrite an existing target")
        except RuntimeError:
            pass

        # no data -> archive is a no-op returning None (never creates an empty archive)
        assert archive_account_data("nope", base=base, roots=roots,
                                    dest=os.path.join(base, "product", ".removed-accounts")) is None

        # retire_account requires confirm=True (guards against an accidental removal)
        try:
            retire_account("acctx", confirm=False)
            raise AssertionError("retire_account must require confirm=True")
        except ValueError:
            pass

        # --- atomicity (the deletion-code guarantees) ---
        rad = os.path.join(base, "product", ".removed-accounts")
        # restore is ALL-OR-NOTHING: a conflict on ANY target moves NOTHING (no half-restore)
        for rel in roots:
            os.makedirs(os.path.join(base, rel, "accz"))
            with open(os.path.join(base, rel, "accz", "d.txt"), "w") as f:
                f.write("z")
        arc = archive_account_data("accz", base=base, roots=roots, ts="Z", dest=rad)
        os.makedirs(os.path.join(base, roots[1], "accz"))     # recreate ONE target -> conflict
        try:
            restore_account_data(arc, base=base)
            raise AssertionError("restore must be all-or-nothing on a conflict")
        except RuntimeError:
            pass
        assert not os.path.isdir(os.path.join(base, roots[0], "accz")), \
            "a conflict on one target must leave the OTHERS unmoved (all-or-nothing)"

        # archive self-rolls-back a mid-move failure (no stranded data, no manifest-less archive)
        for rel in roots:
            d = os.path.join(base, rel, "accf")
            os.makedirs(d); open(os.path.join(d, "d.txt"), "w").write("f")
        import shutil as _sh
        _real_move, calls = _sh.move, {"n": 0}
        def _flaky_move(s, d):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("boom (simulated mid-archive failure)")
            return _real_move(s, d)
        _sh.move = _flaky_move
        try:
            archive_account_data("accf", base=base, roots=roots, ts="F", dest=rad)
            raise AssertionError("archive should propagate the move failure")
        except OSError:
            pass
        finally:
            _sh.move = _real_move
        for rel in roots:   # every source dir rolled back to its origin
            assert os.path.isfile(os.path.join(base, rel, "accf", "d.txt")), \
                "a mid-archive failure must roll back every move (no stranded data)"
        assert not os.path.isdir(os.path.join(rad, "accf-F")), "partial archive dir removed on rollback"

        # path-traversal: a manifest whose rel escapes base is refused (never writes outside base)
        evil = os.path.join(rad, "evil")
        os.makedirs(evil); os.makedirs(os.path.join(evil, "p"))
        with open(os.path.join(evil, "_manifest.json"), "w") as f:
            json.dump({"key": "x", "dirs": {"p": "../../../../etc/escaped"}}, f)
        try:
            restore_account_data(evil, base=base)
            raise AssertionError("restore must refuse a manifest path escaping base")
        except RuntimeError:
            pass

        # read-only API shape: pending_accounts / enrolled_features return lists, never raise
        assert isinstance(pending_accounts(), list)
        assert isinstance(enrolled_features("acctx"), list)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    # RCA tenant-context: require_account_key is FAIL-CLOSED; spawn_bound rejects an empty account.
    _c = _account_ctx()
    _t = _c.current_account.set(None)
    try:
        try:
            require_account_key()
            raise AssertionError("require_account_key must raise when unbound")
        except RuntimeError as _e:
            assert "no account bound" in str(_e)
    finally:
        _c.current_account.reset(_t)
    _t = _c.current_account.set({"_key": "acctZ"})
    try:
        assert require_account_key() == "acctZ", "require_account_key returns the bound key"
    finally:
        _c.current_account.reset(_t)
    try:
        spawn_bound(lambda: None, account="")
        raise AssertionError("spawn_bound must reject an empty account (fail-closed)")
    except ValueError:
        pass
    # RCA tenant-context (d): bootstrap() keeps an already-bound tenant (never rebinds to
    # default) and writes NO os.environ (the retired second source of truth). Stub account()
    # so the assertion needs no resolvable config.
    _t = _c.current_account.set({"_key": "acctZ"})
    _saved, globals()["account"] = account, (lambda aid=None: {"_key": "acctZ"})
    _env_before = dict(os.environ)
    try:
        bootstrap()
        assert require_account_key() == "acctZ", "bootstrap must not rebind an already-bound tenant"
        assert dict(os.environ) == _env_before, "bootstrap must not write os.environ"
    finally:
        globals()["account"] = _saved
        _c.current_account.reset(_t)

    print("config: ok (data-safety guardrails)")


if __name__ == "__main__":
    _self_check()
