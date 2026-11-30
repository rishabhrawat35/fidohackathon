# node: instagram.research.ai
"""CLI for the AI layer. Dispatched from the top-level CLI as
`python -m competitor_research ai <cmd>` (plan §14 arch — Claude drives
components by running their CLI), and runnable directly as
`python -m competitor_research.ai <cmd>`.

Commands (all read settings from config; none take an account/key):
  acquire <post_id> [--source auto|upload] [--upload-path PATH]
  transcribe <path|post_id> [--lang L]      # a file path transcribes directly;
                                            # a post_id acquires then transcribes
  hooks <post_id>
  topics <post_id>

Content for a post_id is read from the shared store (latest post_snapshot +
current transcript) — the one source of truth, never a per-view backend.
"""
import argparse
import json
import os
import sys

from . import acquire as _acquire
from . import transcribe as _transcribe
from . import hooks as _hooks


def _load_content(post_id):
    """Assemble a content dict for one post from the shared store."""
    with _acquire._common.open_store() as s:
        rows = s.query(
            "SELECT * FROM post_snapshots WHERE post_id = ? ORDER BY fetched_at DESC LIMIT 1",
            (post_id,),
        )
        post = rows[0] if rows else {"post_id": post_id}
        t = s.get("transcripts", {"post_id": post_id})
    if t:
        post["transcript"] = t.get("text")
    return post


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog="competitor_research ai")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("acquire", help="acquire a local media file for a post")
    pa.add_argument("post_id")
    pa.add_argument("--source", choices=["auto", "upload"], default="auto")
    pa.add_argument("--upload-path", default=None)

    pt = sub.add_parser("transcribe", help="transcribe a file path, or a post_id (acquire+transcribe)")
    pt.add_argument("target", help="local file path OR a post_id")
    pt.add_argument("--lang", default=None)

    ph = sub.add_parser("hooks", help="find caption + transcript hooks for a post")
    ph.add_argument("post_id")

    pg = sub.add_parser("topics", help="topic tags for a post")
    pg.add_argument("post_id")

    args = ap.parse_args(argv)

    if args.cmd == "acquire":
        post = _load_content(args.post_id)
        if args.upload_path:
            post["upload_path"] = args.upload_path
        _emit(_acquire.acquire_media(post, source=args.source))

    elif args.cmd == "transcribe":
        if os.path.exists(args.target):  # a file path -> transcribe directly (external input)
            _emit(_transcribe.transcribe(args.target, lang=args.lang, source="upload"))
        else:                            # a post_id -> acquire then transcribe
            post = _load_content(args.target)
            acq = _acquire.acquire_media(post)
            if acq["status"] != "available":
                _emit({"stage": "acquire", **acq})
            else:
                _emit(_transcribe.transcribe(
                    acq["file"], lang=args.lang, source=acq["via"], post_id=args.target))

    elif args.cmd == "hooks":
        _emit(_hooks.find_hooks(_load_content(args.post_id)))

    elif args.cmd == "topics":
        _emit(_hooks.tag_topics(_load_content(args.post_id)))


if __name__ == "__main__":
    main()
