# node: edit_studio.recommend
"""The "let the agent decide" scorer (osprd D5 / ask 5).

Given a normalized resource context, rank the styles the account may see/use by a
transparent weighted fit, each candidate carrying the reasons it scored where it
did, so the cart can show the choice for the user to confirm or override. No model
call: the score is a pure, deterministic function of the resource signals + the
style's registry row. The output is a PROPOSAL; checkout is the user's.

What we can actually score against. `repo.list_styles` returns a style's synced
row, and only these fields of it are fit signals: `content_types[]` (reel/story/
carousel/image), `shape` (the catalog bucket, e.g. "data-driven"), `family`, and
the style `id`. The manifest also carries tone/caption/duration prose, but sync
does NOT land those on the row, so they are not available here. So the fit is:

  score = 0.6 * content-type match  +  up to 0.4 * resource-signal token overlap

Content type is the real, hard signal (the gallery is content-type-tabbed); the
token overlap (resource tone/platform/keyword tokens found in the style id/family/
shape) only breaks ties among same-content-type styles. Both contributions are
reported as reasons, so the ranking explains itself.

Fallback (never auto-build on a guess): if the catalog is empty, or the resource
yields no usable signal (no content type to resolve AND no tokens), `recommend`
returns an empty ranking with `fallback=True` and a `reason` — the UI then shows
the full gallery for manual selection.

ponytail: tone/platform/language are not structured on the style row yet, so fit
rests on content_type + a bag-of-words overlap. Richer per-signal fit tags and the
W11 feedback down-ranking both plug into `_score_style` as added weighted terms
when the row (or a feedback join) carries them — no caller change.
"""
from __future__ import annotations

import re

from edit_studio.registry.repo import list_styles

# How much each term is worth. content_type is the dominant, near-hard signal;
# token overlap only orders styles that already share the content type.
_W_CONTENT_TYPE = 0.6
_W_TOKENS = 0.4

# resource_context keys we read tokens from (tolerant — the resource/ session owns
# the exact shape; we take whatever of these it provides). content_type is handled
# separately (it resolves the gallery tab, it is not a free token).
_SIGNAL_KEYS = (
    "tone", "mood", "platform", "channel", "audience", "topic", "topics",
    "keywords", "tags", "subject", "genre", "style", "language", "aspect",
    "target_aspect", "length", "duration", "target_length",
)

# aspect/length hints -> the content type the agent picks when allowed and the
# resource did not name one. Vertical short-form is the product's core.
_VERTICAL = ("9:16", "reel", "story", "short", "vertical", "tiktok")
_SQUARE = ("4:5", "1:1", "carousel", "square", "post")


def _tokens(value):
    """Lower-cased alnum tokens from a str / number / list, recursively."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        out = []
        for v in value:
            out.extend(_tokens(v))
        return out
    return [t for t in re.split(r"[^a-z0-9]+", str(value).lower()) if t]


def _signal_tokens(resource_context):
    """The set of fit tokens the resource offers (everything but the content type)."""
    toks = set()
    for k in _SIGNAL_KEYS:
        if k in resource_context:
            toks.update(_tokens(resource_context[k]))
    return toks


def _style_text_tokens(style):
    """Tokens drawn from the style row's fit-bearing fields (id / family / shape)."""
    toks = set()
    for k in ("id", "family", "shape"):
        toks.update(_tokens(style.get(k)))
    return toks


def _resolve_content_type(resource_context, *, content_type, allow_pick_content_type):
    """(content_type, agent_picked). An explicit arg (the user's tab) wins. Else, if
    the agent may pick, take resource_context['content_type'], else infer from the
    aspect/platform hints. Returns (None, False) when nothing resolves."""
    if content_type:
        return content_type, False
    if not allow_pick_content_type:
        return None, False
    ct = resource_context.get("content_type")
    if ct:
        return ct, True
    # Scan the raw signal text (not tokens — "9:16" must survive as a marker).
    blob = " ".join(str(resource_context.get(k, "")).lower() for k in _SIGNAL_KEYS)
    if any(m in blob for m in _SQUARE):
        return "carousel", True
    if any(m in blob for m in _VERTICAL):
        return "reel", True
    return None, False


def _score_style(style, *, content_type, signal_tokens):
    """-> (score in [0,1], reasons[]). Transparent + pure."""
    reasons = []
    score = 0.0

    if content_type and content_type in style.get("content_types", []):
        score += _W_CONTENT_TYPE
        reasons.append(f"matches content type '{content_type}'")

    if signal_tokens:
        hits = sorted(signal_tokens & _style_text_tokens(style))
        if hits:
            # fraction of the resource's signals this style's identity reflects
            frac = len(hits) / len(signal_tokens)
            score += _W_TOKENS * frac
            shown = ", ".join(hits[:4])
            reasons.append(f"resource signal{'s' if len(hits) > 1 else ''} {shown} in style identity")

    if not reasons:
        reasons.append("no matching signal — ranked by baseline fit only")
    return round(score, 4), reasons


def recommend(store, resource_context, *, content_type=None, top_n=5,
              allow_pick_content_type=False):
    """Rank the account's visible/usable styles against the resource context.

    Returns a dict the cart consumes:
        {
          "ranking": [ {style_id, version, score, reasons[], content_type}, ... ],
          "content_type": resolved content type or None,
          "agent_picked_content_type": bool,   # True iff the agent chose it here
          "fallback": bool,                     # True -> show the full gallery
          "reason": str,                        # why (always set)
        }
    `ranking` is the "-> ranked [...]" payload; it is top_n long, best first,
    deterministic (score desc, then style_id asc). On the fallback path `ranking`
    is empty and `reason` says why, so the UI shows the full gallery and nothing
    auto-builds on a guess.

    `resource_context` is read tolerantly (the resource/ session owns its shape):
    an optional 'content_type' plus any of tone/platform/keywords/aspect/length/…
    `allow_pick_content_type` lets the agent choose the content type from the
    resource (shown in the cart) when the user has not set a tab.
    """
    resource_context = resource_context or {}
    ct, agent_picked = _resolve_content_type(
        resource_context, content_type=content_type,
        allow_pick_content_type=allow_pick_content_type)

    # Candidate feed — already scoped to styles this account may see/use, and
    # narrowed to the resolved content type so the gallery tab holds.
    candidates = list_styles(store, content_type=ct)
    signal_tokens = _signal_tokens(resource_context)

    if not candidates:
        why = (f"no styles for content type '{ct}'" if ct
               else "empty catalog") + " — showing the full gallery"
        return {"ranking": [], "content_type": ct,
                "agent_picked_content_type": agent_picked,
                "fallback": True, "reason": why}

    # No signal at all (no content type to resolve AND no tokens) -> cannot score.
    if not ct and not signal_tokens:
        return {"ranking": [], "content_type": None,
                "agent_picked_content_type": False, "fallback": True,
                "reason": "no resource signals to score on — showing the full gallery"}

    ranked = []
    for s in candidates:
        score, reasons = _score_style(s, content_type=ct, signal_tokens=signal_tokens)
        if agent_picked:
            reasons = [f"content type '{ct}' chosen from the resource"] + reasons
        ranked.append({
            "style_id": s["id"], "version": s.get("version"),
            "score": score, "reasons": reasons, "content_type": ct,
        })

    ranked.sort(key=lambda r: (-r["score"], r["style_id"]))
    ranked = ranked[:top_n]
    reason = (f"scored {len(candidates)} style(s)"
              + (f" for content type '{ct}'" if ct else "")
              + (" (agent-picked content type)" if agent_picked else ""))
    return {"ranking": ranked, "content_type": ct,
            "agent_picked_content_type": agent_picked,
            "fallback": False, "reason": reason}


# --------------------------------------------------------------------------- self-check
def _fixture_catalog():
    """A hand-made list_styles-shaped catalog (no store needed) for the pure scorer."""
    return [
        {"id": "mg.synthwave", "version": "0.1.0", "family": "mg-styles-15",
         "shape": "neon", "content_types": ["reel", "story"]},
        {"id": "lemo.newsreel", "version": "0.1.0", "family": "lemo-opuscar",
         "shape": "documentary", "content_types": ["reel", "story"]},
        {"id": "mg.flat-vector", "version": "0.1.0", "family": "mg-styles-15",
         "shape": "vector", "content_types": ["carousel", "image"]},
    ]


def _rank(catalog, resource_context, *, content_type=None, allow_pick=False, top_n=5):
    """Pure path: score a fixture catalog without a store (mirrors recommend's body)."""
    ct, agent_picked = _resolve_content_type(
        resource_context, content_type=content_type,
        allow_pick_content_type=allow_pick)
    cands = [s for s in catalog if not ct or ct in s["content_types"]]
    toks = _signal_tokens(resource_context)
    if not cands or (not ct and not toks):
        return {"ranking": [], "content_type": ct,
                "agent_picked_content_type": agent_picked, "fallback": True,
                "reason": "fallback"}
    out = []
    for s in cands:
        score, reasons = _score_style(s, content_type=ct, signal_tokens=toks)
        if agent_picked:
            reasons = [f"content type '{ct}' chosen from the resource"] + reasons
        out.append({"style_id": s["id"], "version": s["version"], "score": score,
                    "reasons": reasons, "content_type": ct})
    out.sort(key=lambda r: (-r["score"], r["style_id"]))
    return {"ranking": out[:top_n], "content_type": ct,
            "agent_picked_content_type": agent_picked, "fallback": False,
            "reason": "ok"}


def _self_check():
    cat = _fixture_catalog()

    # 1. Ranking orders sensibly: a reel resource whose tone/platform tokens land in
    #    'synthwave' (tone 'neon') ranks it above the other reel style, and reasons
    #    are present on every candidate.
    res = {"tone": "neon", "platform": "reel"}
    r = _rank(cat, res, content_type="reel")  # user set the reel tab
    ids = [c["style_id"] for c in r["ranking"]]
    assert not r["fallback"], "a scored input must not fall back"
    assert set(ids) == {"mg.synthwave", "lemo.newsreel"}, ("content-type filter + scope", ids)
    assert ids[0] == "mg.synthwave", ("token overlap must lift the matching style", ids)
    assert r["ranking"][0]["score"] > r["ranking"][1]["score"], "scores must separate"
    assert all(c["reasons"] for c in r["ranking"]), "every candidate carries reasons"
    assert all(c["content_type"] == "reel" for c in r["ranking"]), "content type on each"

    # 2. content_type filter narrows (carousel sees only the carousel style).
    r2 = _rank(cat, {"tone": "clean"}, content_type="carousel")
    assert [c["style_id"] for c in r2["ranking"]] == ["mg.flat-vector"], "filter narrows"

    # 3. No-signal input -> empty ranking with a reason (UI shows the full gallery).
    empty = _rank(cat, {})
    assert empty["fallback"] and empty["ranking"] == [], "no signal must fall back"
    assert empty["reason"], "fallback must carry a reason"

    # 4. allow_pick_content_type: no tab, resource aspect 9:16 -> agent picks 'reel'
    #    and the choice is surfaced (agent_picked True, content type on candidates).
    picked = _rank(cat, {"aspect": "9:16", "tone": "neon"}, allow_pick=True)
    assert picked["content_type"] == "reel" and picked["agent_picked_content_type"], picked
    assert picked["ranking"] and picked["ranking"][0]["style_id"] == "mg.synthwave", picked
    assert picked["ranking"][0]["reasons"][0].startswith("content type 'reel' chosen"), \
        "agent-picked content type must be explained first"

    # 5. Deterministic: same input twice -> identical ranking.
    assert _rank(cat, res, content_type="reel") == _rank(cat, res, content_type="reel"), \
        "scoring must be pure/deterministic"

    # 6. Integration: recommend() through a REAL synced store (proves list_styles
    #    composes + the account-scope is honoured end to end).
    import os
    import tempfile
    from edit_studio.registry import store as store_mod, sync
    tmp = tempfile.mkdtemp()
    s = store_mod.open_store(account="acct_rec",
                             db_path=os.path.join(tmp, "acct_rec", "edit_studio.db"))
    sync.sync_styles(s)
    live = recommend(s, {"tone": "blueprint"}, content_type="reel", top_n=3)
    assert not live["fallback"], "a real reel catalog should score"
    assert 1 <= len(live["ranking"]) <= 3, ("top_n honoured", len(live["ranking"]))
    assert all(c["content_type"] == "reel" for c in live["ranking"]), "content type on each"
    assert all(c["reasons"] for c in live["ranking"]), "reasons present on live ranking"
    # empty content type with no signals -> fallback, never a guess.
    assert recommend(s, {})["fallback"], "no-signal live input must fall back"

    print("recommend self-check OK:",
          "fixture ranked", len(cat), "styles;",
          "live ranked", len(live["ranking"]), "reel styles")


if __name__ == "__main__":
    _self_check()
