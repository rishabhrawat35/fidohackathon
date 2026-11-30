# Reel Studio — the whole backend entrypoint. One FastAPI app that mounts the reel
# engine's /api/edit/* routes and serves the static frontend from the same origin, so the
# page can call the API with relative paths and no CORS. Single-tenant: one built-in
# "creator" account, no secrets, so it boots with zero keys (the AI-authoring key is
# optional and only upgrades which render code gets authored).
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# The engine imports `config`/`obs` as top-level modules (they live under common/), and
# `edit_studio`/`competitor_research` as packages — so both HERE and HERE/common are on the path.
sys.path.insert(0, os.path.join(HERE, "common"))
sys.path.insert(0, HERE)
# Point the engine's config at our single-tenant, secret-free config (the supported override seam).
os.environ.setdefault("CREATOR_CONFIG", os.path.join(HERE, "config.json"))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

import config  # noqa: E402  (common/config.py)
from edit_studio.web.routes import router as edit_router  # noqa: E402

app = FastAPI(title="Reel Studio", docs_url="/api/docs")


@app.get("/api/health")
def health():
    """Tells the frontend whether AI authoring is wired, so it can show the right note.
    Never blocks the app — authoring is optional; the engine always renders a baseline."""
    return {"ok": True, "ai_authoring": bool(os.environ.get("ANTHROPIC_API_KEY"))}


@app.middleware("http")
async def _bind_account(request: Request, call_next):
    """Bind the single creator account for every request (the engine reads the active
    account from a contextvar). Kept from the multi-tenant engine, trimmed to one account."""
    if request.method == "OPTIONS":
        return await call_next(request)
    hdr = request.headers.get("X-Account")
    try:
        token = config.use_account(hdr) if hdr else config.use_account(None)
    except Exception:
        return JSONResponse(status_code=400, content={"error": f"unknown account: {hdr}"})
    try:
        return await call_next(request)
    finally:
        config.reset_account(token)


app.include_router(edit_router, prefix="/api/edit")

# Serve the static single-page frontend (built separately) at the root. Mounted last so the
# API routes above win; html=True serves index.html for "/".
_FRONTEND = os.path.join(HERE, "..", "frontend")
if os.path.isdir(_FRONTEND):
    app.mount("/", StaticFiles(directory=_FRONTEND, html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
