# node: instagram.research.ai
"""Layer 3 — Intelligence. Transcription split into two components (acquire vs
transcribe) plus the Claude-at-runtime hook finder and topic tagger.

Public surface (see CONTRACTS.md):
    acquire_media(post, source="auto") -> {file|status, via}
    transcribe(file, lang=None)        -> transcript dict
    find_hooks(content)                -> {hook_caption, hook_transcript}
    tag_topics(content)                -> [tags]
    main(argv)                         -> the `ai` CLI dispatcher

Exports are resolved lazily so `python -m competitor_research.ai.<module>` runs a
submodule as __main__ without the package pre-importing it.
"""
__all__ = ["acquire_media", "transcribe", "transcribe_batch", "find_hooks",
           "tag_topics", "tag_post", "store_topics", "configure_claude", "main"]

_LAZY = {
    "acquire_media": ".acquire",
    "transcribe_batch": ".acquire",
    "transcribe": ".transcribe",
    "find_hooks": ".hooks",
    "tag_topics": ".hooks",
    "tag_post": ".hooks",
    "store_topics": ".hooks",
    "configure_claude": ".hooks",
    "main": ".cli",
}


def __getattr__(name):
    mod = _LAZY.get(name)
    if mod is None:
        raise AttributeError(name)
    import importlib
    return getattr(importlib.import_module(mod, __name__), name)
