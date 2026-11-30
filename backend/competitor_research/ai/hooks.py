# node: instagram.research.ai
"""find_hooks + tag_topics — the Claude-at-runtime components (plan §2, §6, §14).

Both run on viral-eligible content and are driven by Claude at runtime. They are
callable components with fixed interfaces; the actual language judgment is a
pluggable hook (`CLAUDE`) so the chat interface — which IS Claude (plan §9.3) —
can wire a live call, while this build ships a deterministic offline fallback so
the functions are callable and self-checkable with no cloud dependency.

The prompts are SAVED as skill files (plan §6 "a saved AI skill prompt"):
  ai/skills/topic_tagging.md   two-level {broad_topic, subtopic}
  ai/skills/hook_finder.md     the scroll-stopping opening line
so the prompt text lives on disk and can be edited without touching code. When
`CLAUDE` is wired (see configure_claude), the saved prompt is sent to the model;
otherwise the offline heuristic stands in.

Graceful degradation (plan §13/§14): both work from the CAPTION alone — no video
needed. find_hooks returns hook_transcript="n/a" when there is no transcript.

  find_hooks(content) -> {"hook_caption": str, "hook_transcript": str|"n/a"}
  tag_topics(content) -> [{"broad_topic": str, "subtopic": str}, ...]   (1-5)

`content` carries at least {"caption": str}; optionally {"transcript": str}.
To use a live Claude call, set hooks.CLAUDE = lambda prompt: "<model answer>"
(configure_claude() wires it from config if a command is set).

CLI (self-check): python -m competitor_research.ai.hooks
"""
import argparse
import os
import re
import subprocess

# Set to a callable(prompt:str)->str to use a live Claude call. None -> the
# deterministic fallback below. This is the ONE seam (plan §6 — Claude at runtime).
CLAUDE = None

_SKILLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills")

# Coarse broad-topic buckets for the OFFLINE heuristic only (the saved skill +
# live Claude replace this with real judgment). Keyword -> broad category.
_BROAD = {
    "fitness": "fitness", "workout": "fitness", "gym": "fitness", "training": "fitness",
    "nutrition": "nutrition", "protein": "nutrition", "diet": "nutrition", "meal": "nutrition",
    "marketing": "marketing", "brand": "marketing", "growth": "marketing", "startup": "business",
    "business": "business", "money": "finance", "finance": "finance", "invest": "finance",
    "food": "food", "recipe": "food", "travel": "travel", "parenting": "parenting",
    "beauty": "beauty", "skincare": "beauty", "fashion": "fashion", "tech": "tech",
}


def _load_skill(name):
    """The saved prompt text for a skill, or '' if the file is missing."""
    path = os.path.join(_SKILLS, name + ".md")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _fill(template, **kw):
    """Insert values into a saved prompt by literal placeholder replacement
    (not str.format, so code fences / braces in the skill never break it)."""
    out = template
    for k, v in kw.items():
        out = out.replace("{" + k + "}", v or "")
    return out


def _ask(prompt, fallback):
    if CLAUDE is None:
        return fallback()  # offline heuristic (plan §6 — Claude at runtime)
    try:
        return (CLAUDE(prompt) or "").strip()
    except Exception:
        return fallback()


def _first_line(text):
    # ponytail: naive "hook = opening line/sentence" heuristic; the live Claude
    # call (saved hook_finder.md) replaces this with a real scroll-stop judgment.
    for chunk in re.split(r"[\n.!?]", text.strip()):
        s = chunk.strip()
        if s:
            return s
    return text.strip()


def find_hooks(content):
    """The opening hook from the caption (always) and from the transcript (if any).
    Uses the SAVED ai/skills/hook_finder.md prompt when CLAUDE is wired."""
    caption = (content.get("caption") or "").strip()
    transcript = (content.get("transcript") or "").strip()
    skill = _load_skill("hook_finder")

    hook_caption = _ask(
        _fill(skill, source="caption", content=caption),
        lambda: _first_line(caption),
    ) if caption else ""

    hook_transcript = _ask(
        _fill(skill, source="transcript", content=transcript),
        lambda: _first_line(transcript),
    ) if transcript else "n/a"

    return {"hook_caption": hook_caption, "hook_transcript": hook_transcript}


def _broad_for(tag):
    """Offline broad-topic bucket for a subtopic tag (heuristic stand-in)."""
    t = tag.lower()
    for kw, broad in _BROAD.items():
        if kw in t:
            return broad
    return t.split()[0] if t.split() else "general"


def _heuristic_pairs(text):
    """Offline two-level tags: hashtags (or longest distinct words) -> subtopics,
    each mapped to a coarse broad bucket. A stand-in until live Claude tags."""
    subs = [h.lower() for h in re.findall(r"#(\w+)", text)]
    if not subs:
        subs = sorted({w.lower() for w in re.findall(r"[A-Za-z]{5,}", text)},
                      key=len, reverse=True)[:3]
    seen, pairs = set(), []
    for s in subs:
        if s in seen:
            continue
        seen.add(s)
        pairs.append({"broad_topic": _broad_for(s), "subtopic": s})
    return pairs[:5]


def _parse_pairs(answer):
    """Parse the saved-skill CSV output ('broad,subtopic' per line) into pairs."""
    pairs = []
    for line in answer.splitlines():
        line = line.strip().strip("`").strip()
        if not line or line.startswith("#") or "," not in line:
            continue
        broad, _, sub = line.partition(",")
        broad, sub = broad.strip().lower(), sub.strip().lower()
        if sub:
            pairs.append({"broad_topic": broad or _broad_for(sub), "subtopic": sub})
    return pairs[:5]


def tag_topics(content):
    """One-or-more TWO-LEVEL topic tags for this content (works from caption
    alone). -> [{"broad_topic", "subtopic"}, ...] (1-5). Uses the SAVED
    ai/skills/topic_tagging.md prompt when CLAUDE is wired, else the heuristic."""
    caption = (content.get("caption") or "").strip()
    transcript = (content.get("transcript") or "").strip()
    text = (caption + "\n" + transcript).strip()
    if not text:
        return []
    prompt = _fill(_load_skill("topic_tagging"), content=text)
    answer = _ask(prompt, lambda: None)
    pairs = _parse_pairs(answer) if answer else []
    return pairs or _heuristic_pairs(text)


def _as_pairs(topics):
    """Normalise a caller-supplied `topics` (list of pairs, or legacy list of
    subtopic strings) into two-level pairs."""
    out = []
    for t in topics:
        if isinstance(t, dict):
            sub = (t.get("subtopic") or t.get("topic") or "").strip().lower()
            if sub:
                out.append({"broad_topic": (t.get("broad_topic") or _broad_for(sub)).strip().lower(),
                            "subtopic": sub})
        elif t and str(t).strip():
            sub = str(t).strip().lower()
            out.append({"broad_topic": _broad_for(sub), "subtopic": sub})
    return out[:5]


def store_topics(post_id, topics, source="heuristic"):
    """Persist two-level topic tags for a post (one row per subtopic). Idempotent
    upsert. `topic` column = subtopic (keeps existing aggregation working)."""
    from ..store.store import now_iso, open_store
    pairs = _as_pairs(topics)
    with open_store() as s:
        for p in pairs:
            s.upsert("post_topics", {
                "post_id": str(post_id), "topic": p["subtopic"],
                "subtopic": p["subtopic"], "broad_topic": p["broad_topic"],
                "source": source, "created_at": now_iso()})
    return pairs


def tag_post(post_id, topics=None):
    """Tag one stored post and persist. `topics` lets Claude (the interface) pass
    real two-level tags; omitted -> hydrate the caption from the store and use the
    heuristic. Returns {post_id, topics: [{broad_topic, subtopic}], source}."""
    from ..store.store import open_store
    source = "provided" if topics is not None else "heuristic"
    if topics is None:
        with open_store() as s:
            rows = s.query("SELECT caption FROM post_snapshots WHERE post_id = ? "
                           "ORDER BY fetched_at DESC LIMIT 1", (str(post_id),))
        pairs = tag_topics({"caption": rows[0]["caption"] if rows else ""})
    else:
        pairs = _as_pairs(topics)
    if pairs:
        store_topics(post_id, pairs, source)
    return {"post_id": str(post_id), "topics": pairs, "source": source}


def configure_claude():
    """Wire the CLAUDE seam to a live model IF the account configured a command
    (competitor_research.ai.claude_cmd — an argv list; the prompt is piped on
    stdin, the model's text is read from stdout). No command -> stays None ->
    offline heuristic. This is how the running app gets 'live Claude' topic/hook
    tagging without hard-coding a cloud dependency.
    # ponytail: shell-out seam; swap for a direct SDK call if one is vendored.
    """
    global CLAUDE
    try:
        from . import _common
        cmd = _common.cfg("competitor_research.ai.claude_cmd")
    except Exception:
        cmd = None
    if not cmd:
        CLAUDE = None
        return False
    argv = cmd if isinstance(cmd, list) else [cmd]

    def _call(prompt):
        # Honour the ONE process-wide Claude concurrency ceiling (common.claude),
        # same as the story + trend_radar seams — else N concurrent /ai/topics
        # calls spawn N unbounded `claude` subprocesses.
        try:
            import claude as _shared
            sem = _shared.semaphore()
        except Exception:
            sem = None
        if sem is not None:
            with sem:
                r = subprocess.run(argv, input=prompt, capture_output=True, text=True, timeout=120)
        else:
            r = subprocess.run(argv, input=prompt, capture_output=True, text=True, timeout=120)
        return (r.stdout or "").strip()

    CLAUDE = _call
    return True


def _self_check():
    # caption-only content: hook_caption present, transcript hook is n/a (§14 degrade).
    r = find_hooks({"caption": "Stop scrolling. Here is the one trick. Do this daily."})
    assert r["hook_caption"] and r["hook_transcript"] == "n/a", r
    # with a transcript: transcript hook is filled, not n/a.
    r = find_hooks({"caption": "cap", "transcript": "Nobody tells you this about money."})
    assert r["hook_transcript"] != "n/a" and r["hook_transcript"], r
    # empty content: no crash.
    assert find_hooks({})["hook_transcript"] == "n/a"
    # two-level topics: list of {broad_topic, subtopic} from caption alone.
    tags = tag_topics({"caption": "Marketing growth hacks #marketing #startup"})
    assert isinstance(tags, list) and tags, tags
    assert all({"broad_topic", "subtopic"} <= set(t) for t in tags), tags
    subs = {t["subtopic"] for t in tags}
    assert "marketing" in subs, tags
    # a known keyword maps to its broad bucket.
    gym = tag_topics({"caption": "full body gym workout #gym"})
    assert any(t["broad_topic"] == "fitness" for t in gym), gym
    assert tag_topics({}) == []
    # the saved skill prompts exist on disk and are used to build the prompt.
    assert _load_skill("topic_tagging") and "{content}" in _load_skill("topic_tagging")
    assert _load_skill("hook_finder") and "{content}" in _load_skill("hook_finder")
    # the CLAUDE seam is honoured: a stub model returns real CSV pairs.
    global CLAUDE
    CLAUDE = lambda _p: "fitness,home workouts\nnutrition,high protein"
    try:
        live = tag_topics({"caption": "anything"})
        assert {t["subtopic"] for t in live} == {"home workouts", "high protein"}, live
        assert live[0]["broad_topic"] == "fitness", live
    finally:
        CLAUDE = None
    print("hooks self-check OK (two-level topics; saved skills; CLAUDE seam honoured)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="competitor_research.ai.hooks")
    ap.add_argument("--self-check", action="store_true", default=True)
    ap.parse_args()
    _self_check()
