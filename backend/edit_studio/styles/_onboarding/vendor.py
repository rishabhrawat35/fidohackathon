#!/usr/bin/env python3
"""Vendor one upstream style into the Edit Studio catalog — the mechanical 80%.

Reliable, variance-tolerant steps only (the per-style judgment — STYLE.md grammar, the 9:16 port,
captions — stays with the agent). This tool:

  analyze  print a style's entry, transitive local modules, core/ deps, WebGL?, data files, fonts
  vendor   copy render modules (preserving subdirs) + data + fonts(→ _shared, deduped) into the
           catalog, scaffold manifest + docs from templates, pin the real SHA. Optionally render a
           thumbnail from the SOURCE demo (where /core/ resolves). Then runs the validator.

Rendering uses the upstream SOURCE demo dir (its /core/ server root), not our vendored copy, so our
render/ stays a clean read-reference. Fonts live once in styles/_shared/fonts/.

Usage:
  vendor.py analyze  --src <clone> --slug <slug>
  vendor.py vendor   --src <clone> --slug <slug> [--family lemo-opuscar] [--render] [--t 31.0]
                     [--content reel,story] [--dest <styles-dir>]

Run `_onboarding/setup.sh` first (clone + npm + browser env). Picture-only: no audio stack is touched.
"""
from __future__ import annotations
import argparse, json, os, re, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STYLES = HERE.parent                         # product/src/edit_studio/styles
SHARED_FONTS = STYLES / "_shared" / "fonts"
IMPORT_RE = re.compile(r"""(?:import|export)\b[^'"]*?from\s*['"]([^'"]+)['"]|import\s*['"]([^'"]+)['"]""")
# Any quoted path-like *.js literal — catches static, bare, and dynamic import() (incl. ternaries
# with nested parens) in one shot. Existence is checked on resolve, so non-module hits drop out.
PATHJS_RE = re.compile(r"""['"]((?:\./|\.\./|/)[^'"]+\.js)['"]""")
FETCH_RE = re.compile(r"""fetch\(\s*['"]([^'"]+)['"]""")
SRC_RE = re.compile(r"""<script[^>]*\bsrc=['"]([^'"]+)['"]""", re.I)
CSS_RE = re.compile(r"""<link[^>]*\bhref=['"]([^'"]+\.css)['"]""", re.I)
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac"}


def sh(cmd, **kw):
    return subprocess.run(cmd, text=True, capture_output=True, **kw)


def clone_sha(src: Path) -> str:
    r = sh(["git", "-C", str(src), "rev-parse", "HEAD"])
    return r.stdout.strip() if r.returncode == 0 else "UNKNOWN"


def _specifiers(js: str):
    for m in IMPORT_RE.finditer(js):
        yield m.group(1) or m.group(2)
    for s in PATHJS_RE.findall(js):                     # dynamic import(), ternaries, any .js path
        yield s


def discover(demo: Path):
    """BFS the import graph from index.html. Returns (entry, local_files, core_specs, uses_three)."""
    html = (demo / "index.html").read_text(errors="replace") if (demo / "index.html").exists() else ""
    entries = [s for s in SRC_RE.findall(html) if s.endswith(".js")]
    # inline <script type=module>import './x.js'</script> — many styles have no external src
    for spec in PATHJS_RE.findall(html):
        if (demo / spec.lstrip("/")).exists() and spec not in entries:
            entries.append(spec.lstrip("/") if not spec.startswith("/") else spec)
    css = CSS_RE.findall(html)
    seen, local, core, three = set(), set(), set(), False
    queue = list(entries)
    while queue:
        rel = queue.pop()
        if rel in seen:
            continue
        seen.add(rel)
        if rel.startswith("/core/") or "/core/" in rel:
            core.add(rel); continue
        if rel == "three" or rel.startswith("three/") or "three" in rel.split("/"):
            three = True; continue
        f = (demo / rel).resolve()
        if not str(f).startswith(str(demo.resolve())) or not f.exists():
            # points outside the demo (… /core, node_modules); record and skip
            (core if "core" in rel else local).add(rel); continue
        local.add(rel)
        base = f.parent
        for spec in _specifiers(f.read_text(errors="replace")):
            if spec.endswith(".js"):
                nxt = os.path.relpath((base / spec).resolve(), demo.resolve())
                if nxt not in seen:
                    queue.append(nxt if not spec.startswith("/") else spec)
            elif spec == "three" or "three" in spec.split("/"):
                three = True
    return entries, css, sorted(local), sorted(core), three


def data_files(demo: Path, local_rel):
    """Non-audio files fetched by the collected JS (lines.json, voices/dur.json, …)."""
    out = set()
    for rel in local_rel:
        for m in FETCH_RE.findall((demo / rel).read_text(errors="replace")):
            p = (demo / m)
            if p.suffix.lower() in AUDIO_EXT:
                continue
            if p.exists():
                out.add(m)
    return sorted(out)


GF_RE = re.compile(r"""^GF=(\S+)""", re.M)
GET_RE = re.compile(r"""^get\s+(\S+)\s+["']([^"']+)["']""", re.M)


def fetch_fonts(src: Path, slug: str):
    """Fetch the OFL ttfs a style's tools/fonts.sh names (not kept in git) into the clone's
    demo/fonts/ (so a source render finds them) and cache them in styles/_shared/fonts/. One-time:
    files already present are skipped. Returns the list of font filenames."""
    fsh = src / "styles" / slug / "demo" / "tools" / "fonts.sh"
    if not fsh.exists():
        return []
    t = fsh.read_text()
    gf = (GF_RE.search(t).group(1) if GF_RE.search(t) else "")
    demo_fonts = src / "styles" / slug / "demo" / "fonts"
    demo_fonts.mkdir(parents=True, exist_ok=True)
    SHARED_FONTS.mkdir(parents=True, exist_ok=True)
    names = []
    for dest, url in GET_RE.findall(t):
        dest = dest.strip("'\"")   # fonts.sh quotes bracket-names (get 'JosefinSans[wght].ttf' …);
        url = url.replace("$GF", gf).replace("${GF}", gf)   # keep the quotes OUT of the on-disk name
        names.append(dest)
        for target in (demo_fonts / dest, SHARED_FONTS / dest):
            if target.exists():
                continue
            r = sh(["curl", "-fsSL", "-g", "--retry", "2", "-o", str(target), url])
            if r.returncode != 0 and target.exists():
                target.unlink(missing_ok=True)
    return names


def uses_webgl(demo: Path, local_rel) -> bool:
    for rel in local_rel:
        t = (demo / rel).read_text(errors="replace")
        if re.search(r"webgl2?|getContext\(\s*['\"]webgl", t):
            return True
    return False


def cmd_analyze(a):
    demo = Path(a.src) / "styles" / a.slug / "demo"
    if not demo.exists():
        sys.exit(f"no demo dir: {demo}")
    entries, css, local, core, three = discover(demo)
    data = data_files(demo, local)
    fonts = sorted(p.name for p in (demo / "fonts").glob("*.ttf")) if (demo / "fonts").exists() else []
    print(json.dumps({
        "slug": a.slug, "sha": clone_sha(Path(a.src)),
        "entry": entries, "css": css, "local_modules": local,
        "core_deps": core, "uses_three": three, "uses_webgl": uses_webgl(demo, local) or three,
        "data_files": data, "fonts": fonts, "self_contained": not core and not three,
    }, indent=2))


def cmd_vendor(a):
    src = Path(a.src); demo = src / "styles" / a.slug / "demo"
    if not demo.exists():
        sys.exit(f"no demo dir: {demo}")
    sha = clone_sha(src)
    fetch_fonts(src, a.slug)                              # OFL ttfs not in git → clone + _shared (cached)
    entries, css, local, core, three = discover(demo)
    data = data_files(demo, local)
    dest = Path(a.dest) if a.dest else STYLES
    sdir = dest / f"{a.family.split('-')[0]}__{a.slug}"
    render = sdir / "render"
    render.mkdir(parents=True, exist_ok=True)
    (sdir / "ports").mkdir(exist_ok=True)

    # 1. copy index.html + local modules (preserve subdir layout)
    shutil.copy2(demo / "index.html", render / "index.html")
    for rel in local:
        dst = render / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(demo / rel, dst)
    # 2. core deps → render/_core/, rewrite their import specifiers in the copied files
    core_map = {}
    for spec in core:
        name = spec.split("/core/")[-1] if "/core/" in spec else Path(spec).name
        srcf = (src / "core" / name)
        if srcf.exists():
            dst = render / "_core" / name          # name may be nested (e.g. three/post.js)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(srcf, dst)
            core_map[spec] = f"./_core/{name}"
    if core_map:
        for rel in local:
            f = render / rel
            t = f.read_text(errors="replace"); changed = False
            for old, new in core_map.items():
                depth = "/".join([".."] * (len(Path(rel).parts) - 1)) or "."
                t2 = t.replace(f"'{old}'", f"'{depth}/{new[2:]}'" if depth != "." else f"'{new}'")
                if t2 != t:
                    t, changed = t2, True
            if changed:
                f.write_text(t)
    # 3. fonts → _shared (dedup), rewrite fonts.css into render/fonts/
    SHARED_FONTS.mkdir(parents=True, exist_ok=True)
    if (demo / "fonts").exists():
        (render / "fonts").mkdir(exist_ok=True)
        for ttf in list((demo / "fonts").glob("*.ttf")) + list((demo / "fonts").glob("*.otf")):
            tgt = SHARED_FONTS / ttf.name
            if not tgt.exists():
                shutil.copy2(ttf, tgt)
        ofl = demo / "fonts" / "OFL.txt"
        if ofl.exists() and not (SHARED_FONTS / "OFL.txt").exists():
            shutil.copy2(ofl, SHARED_FONTS / "OFL.txt")
        cssf = demo / "fonts" / "fonts.css"
        if cssf.exists():
            css_t = re.sub(r"""url\(\s*['"]?([^'")]+?\.(?:ttf|otf))['"]?\s*\)""",
                           lambda m: f"url(../../../_shared/fonts/{Path(m.group(1)).name})", cssf.read_text())
            (render / "fonts" / "fonts.css").write_text(
                "/* fonts live once in styles/_shared/fonts/ (deduped). OFL 1.1. */\n" + css_t)
    # 4. data files (non-audio)
    for rel in data:
        dst = render / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(demo / rel, dst)
    # 5. license + credits
    for src_name, dst_name in [("LICENSE", "UPSTREAM_LICENSE"), (f"styles/{a.slug}/demo/CREDITS", "UPSTREAM_CREDITS")]:
        p = src / src_name
        if p.exists():
            shutil.copy2(p, render / dst_name)
    # 6. thumbnail from SOURCE demo (optional)
    thumb = None
    if a.render:
        thumb = render_thumbnail(src, a.slug, a.t, sdir)
    # 7. scaffold manifest + docs
    scaffold(sdir, a, sha, entries, local, core, three, data, thumb)
    # 8. validate
    print(f"\n== vendored {sdir.name} ==")
    r = sh([sys.executable, "-m", "edit_studio.styles.harness", "validate", str(sdir)],
           env={**os.environ, "PYTHONPATH": str(STYLES.parent.parent)})
    print(r.stdout + r.stderr)
    print("core_deps:", core or "none", "| uses_webgl:", uses_webgl(demo, local) or three,
          "| NEXT: fill STYLE.md grammar + ports/9x16.md + captions, then status->verified")


def render_thumbnail(src: Path, slug: str, t: float, sdir: Path):
    env = {**os.environ}
    env.setdefault("PLAYWRIGHT_CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    out = sdir / "_thumb_src"
    r = sh(["node", "core/render/still.mjs", f"styles/{slug}/demo", str(t), "--out", str(out)], cwd=src, env=env)
    jpgs = sorted(out.glob("*.jpg")) if out.exists() else []
    if not jpgs:
        print("thumbnail render failed:\n" + r.stdout + r.stderr); return None
    tgt = sdir / "thumbnail.jpg"
    ff = sh(["ffmpeg", "-y", "-loglevel", "error", "-i", str(jpgs[0]), "-vf", "scale=960:-2", "-q:v", "4", str(tgt)])
    shutil.rmtree(out, ignore_errors=True)
    return "thumbnail.jpg" if tgt.exists() else None


def scaffold(sdir, a, sha, entries, local, core, three, data, thumb):
    slug, family = a.slug, a.family
    sid = f"{family.split('-')[0]}.{slug.replace('-', '')}"
    stack = (["canvas2d"] + (["webgl2"] if three else []) + ["ffmpeg"])
    entry = entries[0] if entries else "main.js"
    m = {
        "id": sid, "name": slug.replace("-", " ").title(), "family": family,
        "version": "0.1.0", "status": "scaffolded",
        "source": {"repo": "lemomo-ai/lemo-opuscar", "commit": sha, "path": f"styles/{slug}/demo", "license": "MIT"},
        "engine": {"stack": stack, "audio": "none (picture-only vendor)",
                   "runtime": ["node>=20", "ffmpeg>=7", "chromium-headless-shell"]},
        "content_types": a.content.split(","),
        "aspect": {"native": "16:9", "ported": [], "target": ["9:16", "4:5"]},
        "inputs_required": ["text_brief"],
        "determinism": {"seeded": True,
                        "seed_strategy": "frame-by-frame on time t, fixed seed, no Math.random / wall-clock — VERIFY per style",
                        "reproducible": True},
        "captions": {"hook_support": "TODO: author §8 — hook on first ~2s + caption placement",
                     "safe_zones_9x16": "TODO on port — text inside 84% height, clear of IG chrome"},
        "authoring_model": "agent-authors-per-piece",
        "motion": {"step_fps": 12, "camera_fps": 24,
                   "physics_model": "TODO: name how motion is derived (ballistic / rigid-presim / spring) — author §5 against _shared/MOTION.md"},
        "qa": {"motion_review": "TODO before verified: watch a clip against _shared/MOTION.md failure catalogue, record date + verdict"},
        "thumbnail": thumb,
    }
    _w(sdir / "manifest.json", json.dumps(m, indent=2) + "\n")
    if not (sdir / "STYLE.md").exists():
        _w(sdir / "STYLE.md", f"# {m['name']} — style grammar\n\n> TODO: author the 13-section grammar "
           f"(see STYLE_CAPABILITY.md). Read the upstream `styles/{slug}/STYLE.md` + render modules.\n")
    _w(sdir / "render" / "README.md", render_readme(m, entry, local, core, three, data, sha, slug))
    _w(sdir / "PROVENANCE.md", provenance(m, sha, slug, local, core, three))
    if not (sdir / "ports" / "9x16.md").exists():
        _w(sdir / "ports" / "9x16.md", f"# 9:16 port — {m['name']}\n\n> TODO: concrete vertical re-author "
           "— 1080×1920, text inside 84% height (y 154..1766), hook top-third, recomposed layout. "
           "Native is 16:9; a resize is not a port.\n")


def _w(p: Path, s: str):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(s)


def render_readme(m, entry, local, core, three, data, sha, slug):
    mods = "\n".join(f"  {r}" for r in local)
    coretxt = ("\n**Core deps** (copied to `render/_core/`, imports rewritten — VERIFY): "
               + ", ".join(core)) if core else "\n**Self-contained**: modules import only each other."
    return (f"# render/ — {m['name']} reference (vendored)\n\n"
            f"Vendored from `lemomo-ai/lemo-opuscar` @ `{sha}`, path `styles/{slug}/demo`. "
            f"License **MIT** (`UPSTREAM_LICENSE`); fonts OFL in `../../_shared/fonts/`. Picture-only "
            f"(audio pipeline excluded).\n\n## Files (self-contained read reference)\n```\n"
            f"index.html      # entry: {entry}\n{mods}\n```{coretxt}\n\n"
            f"WebGL: {'yes (needs Metal; CI → LEMO_ANGLE=swiftshader)' if three else 'no (pure canvas2d — fast)'}. "
            f"Data: {', '.join(data) or 'none'}.\n\n## Page contract\n"
            "`window.READY`, `window.render(t)` (deterministic, function of t + seed, no Math.random), "
            "`window.DUR`. Viewport 1920×1080.\n\n## Authoring model (agent-authors-per-piece)\n"
            "A reference, not a callable renderer. Per brief the agent reads `../STYLE.md` + these "
            "modules and authors fresh, seeded, frame-by-frame film code; the harness renders it "
            "headless → ffmpeg → MP4. Target 9:16 per `../ports/9x16.md`.\n")


def provenance(m, sha, slug, local, core, three):
    return (f"# Provenance — {m['name']}\n\n"
            f"- **Source:** `lemomo-ai/lemo-opuscar`, path `styles/{slug}/demo`, commit `{sha}`.\n"
            f"- **License:** MIT (`render/UPSTREAM_LICENSE`); fonts OFL 1.1 (`../_shared/fonts/OFL.txt`); "
            f"demo stills CC BY 4.0. **Excluded:** TTS voice tracks, music, foley (picture-only).\n"
            f"- **Vendored:** render modules {local} into `render/`"
            f"{' + core deps ' + str(core) + ' into render/_core/ (imports rewritten)' if core else ''}; "
            f"fonts deduped into `styles/_shared/fonts/`.\n"
            f"- **WebGL:** {'yes' if three else 'no'}.\n"
            f"- **Thumbnail:** `thumbnail.jpg` — self-rendered from the source demo (Metal, ffmpeg-scaled).\n"
            f"- **Modifications by us:** 9:16/4:5 ports in `ports/`; IG caption/hook rules (§8); "
            f"picture-only scope.\n")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("analyze", "vendor"):
        q = sub.add_parser(name)
        q.add_argument("--src", required=True, help="path to the lemo-opuscar clone")
        q.add_argument("--slug", required=True)
        q.add_argument("--family", default="lemo-opuscar")
        if name == "vendor":
            q.add_argument("--dest", default=None)
            q.add_argument("--content", default="reel,story")
            q.add_argument("--render", action="store_true")
            q.add_argument("--t", type=float, default=None, help="thumbnail time (default: DUR/2)")
    a = p.parse_args()
    if a.cmd == "vendor" and a.t is None:
        a.t = 10.0
    (cmd_analyze if a.cmd == "analyze" else cmd_vendor)(a)


if __name__ == "__main__":
    main()
