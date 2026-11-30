"""The one holder of 'which IG account is active for THIS execution context'.

Lives here, next to the token code that reads it (common.py:env), and has a
UNIQUE name on purpose: product/src/common/ is a namespace package also called
`common`, so anything named `common` can be silently rebound to the wrong module
(see competitor_research/ingest/_client.py:18-25). A unique name cannot be shadowed,
so env(), the host-app middleware, and config.use_account() all share ONE object.

The value is the resolved account dict (app_id/app_secret/access_token/user_id,
from config.account()) tagged with its slug under "_key", or None (→ fall back to
os.environ / config active_account). Set per request by the middleware and per
iteration by the schedulers; anyio copies the context into the sync threadpool so
plain-def handlers and everything they call observe it.
"""
import contextvars

# ponytail: one ContextVar, uniquely named — the whole concurrency-safety of the
# multi-tenant design rests on this object never being shadowed or made global.
current_account = contextvars.ContextVar("current_ig_account", default=None)
