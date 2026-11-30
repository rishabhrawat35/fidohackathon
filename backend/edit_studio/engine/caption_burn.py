# node: edit_studio.engine
"""Caption burn (Developer ask 14, Phase 2) — the NEW render consumer of a word-timings artifact.

Today captions are authored INSIDE each style's render and only toggled on/off (renderer.load_url);
nothing composites external speech timing. This module is that missing consumer: it burns word-synced
captions onto the rendered frames from a `word-timings` artifact, visibly distinct from the authored-in
captions.

WHY a frame-overlay post-pass (not an ffmpeg subtitles filter, not a chromium overlay): this box's
ffmpeg has no libass/libfreetype (no `subtitles`/`ass`/`drawtext` filter), so the burn can't live in
the ffmpeg encode. It runs ONE step earlier, on the numbered PNG frames the renderer already captured,
with Pillow — then the SAME ffmpeg_encode runs. That keeps the whole path determinism-stable:
  burn = a pure function of (words + text + params + frame grid); Pillow raster is deterministic and
  libx264 is already `+bitexact` (render_live.ffmpeg_encode), so a re-render is bit-identical.

Respects the 9:16 caption safe-zone (central width, inset band) via `position`. Degrades, never
crashes: no words ⇒ nothing drawn (the caller records runtime_blocked).

    python -m edit_studio.engine.caption_burn        # assert-based self-check (real Pillow raster)
"""
from __future__ import annotations

import os

# System TrueType candidates (macOS first), overridable via env for a clean/cloud box. Falls back to
# Pillow's built-in bitmap font if none resolve — captions stay legible, just plainer.
_FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",   # common on Linux/CI
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


# --------------------------------------------------------------------------- caption lines (pure)
def lines_from_words(words: list[dict], *, max_words: int = 4, max_chars: int = 42,
                     max_gap: float = 0.7) -> list[dict]:
    """Group a flat word list [{t0,t1,text}] into readable caption lines. A new line starts when the
    current one would exceed `max_words`/`max_chars`, or when the silence before the next word exceeds
    `max_gap` (a natural pause). Each line spans [first.t0, last.t1]. Pure + deterministic — the whole
    burn is a function of this, so it is the one piece that carries a self-check."""
    lines: list[dict] = []
    cur: list[dict] = []

    def _flush():
        if cur:
            lines.append({"t0": float(cur[0]["t0"]), "t1": float(cur[-1]["t1"]),
                          "text": " ".join((w.get("text") or "").strip() for w in cur).strip()})
            cur.clear()

    for w in words:
        txt = (w.get("text") or "").strip()
        if not txt:
            continue
        if cur:
            gap = float(w["t0"]) - float(cur[-1]["t1"])
            width = len(" ".join((x.get("text") or "") for x in cur)) + 1 + len(txt)
            if gap > max_gap or len(cur) >= max_words or width > max_chars:
                _flush()
        cur.append(w)
    _flush()
    return [ln for ln in lines if ln["text"]]


def active_line(lines: list[dict], t: float) -> dict | None:
    """The caption line visible at time `t` (half-open [t0, t1)), or None. Last match wins if lines
    overlap (they don't, by construction)."""
    hit = None
    for ln in lines:
        if ln["t0"] <= t < ln["t1"]:
            hit = ln
    return hit


# --------------------------------------------------------------------------- Pillow raster
def _resolve_font(size: int):
    from PIL import ImageFont
    path = os.environ.get("EDIT_STUDIO_CAPTION_FONT")
    cands = ([path] if path else []) + list(_FONT_CANDIDATES)
    for c in cands:
        if c and os.path.exists(c):
            try:
                return ImageFont.truetype(c, size)
            except Exception:  # noqa: BLE001 — a bad/unsupported font file just falls through
                continue
    return ImageFont.load_default()


def _wrap(draw, text: str, font, max_w: int) -> list[str]:
    """Greedy word-wrap `text` to lines no wider than `max_w` px under `font`."""
    out, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and draw.textlength(trial, font=font) > max_w:
            out.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        out.append(cur)
    return out or [text]


def draw_caption(img, text: str, *, position: str = "bottom", font_scale: float = 1.0) -> None:
    """Draw ONE caption (band + centered text) onto a Pillow image in place. Respects a 9:16-style
    caption safe-zone: text stays within the central ~84% width and an inset band, never on the bezel.
    `position` picks the band's vertical placement (bottom|center|top)."""
    from PIL import ImageDraw

    w, h = img.size
    safe_w = int(w * 0.84)                              # central 84% width (9:16 caption safe-zone)
    base = max(14, int(h * 0.045 * max(0.1, font_scale)))
    font = _resolve_font(base)
    draw = ImageDraw.Draw(img, "RGBA")

    lines = _wrap(draw, text, font, safe_w - int(base * 0.6))
    # line metrics
    ascent, descent = (font.getmetrics() if hasattr(font, "getmetrics") else (base, int(base * 0.25)))
    line_h = ascent + descent + int(base * 0.18)
    block_h = line_h * len(lines)
    pad = int(base * 0.45)

    if position == "top":
        y0 = int(h * 0.08)
    elif position == "center":
        y0 = (h - block_h) // 2
    else:  # bottom — sit above the lower caption-safe margin
        y0 = h - int(h * 0.10) - block_h

    # translucent band behind the whole block (max line width + padding), centered.
    band_w = min(safe_w, max(int(draw.textlength(ln, font=font)) for ln in lines) + pad * 2)
    bx0 = (w - band_w) // 2
    draw.rectangle([bx0, y0 - pad, bx0 + band_w, y0 + block_h + pad], fill=(0, 0, 0, 170))

    y = y0
    for ln in lines:
        tw = draw.textlength(ln, font=font)
        x = (w - tw) / 2
        # subtle stroke for legibility over bright footage
        draw.text((x, y), ln, font=font, fill=(255, 255, 255, 255),
                  stroke_width=max(1, base // 20), stroke_fill=(0, 0, 0, 220))
        y += line_h


def overlay_captions(frame_paths, fps: int, words: list[dict], *, position: str = "bottom",
                     font_scale: float = 1.0, lines: list[dict] | None = None) -> dict:
    """Burn word-synced captions onto numbered PNG frames IN PLACE (the renderer's captured frames,
    before ffmpeg_encode). `frame_paths` is in capture order (frame i shows at t = i/fps). Returns
    {lines, frames_captioned}. No words ⇒ nothing drawn (caller degrades to runtime_blocked)."""
    from PIL import Image

    lines = lines if lines is not None else lines_from_words(words or [])
    if not lines:
        return {"lines": 0, "frames_captioned": 0}
    painted = 0
    for i, fp in enumerate(frame_paths):
        ln = active_line(lines, i / float(fps))
        if not ln:
            continue
        with Image.open(fp) as im:
            img = im.convert("RGB")
        draw_caption(img, ln["text"], position=position, font_scale=font_scale)
        img.save(fp)
        painted += 1
    return {"lines": len(lines), "frames_captioned": painted}


# --------------------------------------------------------------------------- self-check
def _self_check() -> None:
    import hashlib
    import tempfile
    from PIL import Image

    # 1. lines_from_words: grouping by word count, by char width, and by a pause gap.
    words = [{"t0": 0.0, "t1": 0.3, "text": "one"}, {"t0": 0.3, "t1": 0.6, "text": "two"},
             {"t0": 0.6, "t1": 0.9, "text": "three"}, {"t0": 0.9, "t1": 1.2, "text": "four"},
             {"t0": 1.2, "t1": 1.5, "text": "five"},                       # 5th word → new line (max 4)
             {"t0": 3.0, "t1": 3.4, "text": "pause"}]                      # big gap → its own line
    lines = lines_from_words(words, max_words=4)
    assert [ln["text"] for ln in lines] == ["one two three four", "five", "pause"], lines
    assert lines[0]["t0"] == 0.0 and lines[0]["t1"] == 1.2, lines[0]
    # a pause splits even under the word cap
    g = lines_from_words([{"t0": 0, "t1": 0.2, "text": "a"}, {"t0": 2.0, "t1": 2.2, "text": "b"}], max_gap=0.5)
    assert [ln["text"] for ln in g] == ["a", "b"], g
    # empty / whitespace words never make a line (no crash, no empty caption).
    assert lines_from_words([{"t0": 0, "t1": 1, "text": "   "}]) == []

    # 2. active_line: half-open window.
    assert active_line(lines, 0.0)["text"].startswith("one")
    assert active_line(lines, 1.2)["text"] == "five"     # boundary belongs to the next line
    assert active_line(lines, 2.0) is None               # the gap shows nothing

    # 3. the real Pillow burn: frames IN the active window get painted (pixels change), frames OUTSIDE
    #    are untouched, and the burn is deterministic (re-run → byte-identical PNGs).
    d = tempfile.mkdtemp(prefix="caption_burn_")
    paths = []
    for i in range(4):
        p = os.path.join(d, f"{i:06d}.png")
        Image.new("RGB", (240, 426), (20, 20, 20)).save(p)   # 9:16-ish mid-grey frame
        paths.append(p)
    before = [open(p, "rb").read() for p in paths]
    one_line = [{"t0": 0.0, "t1": 0.25, "text": "hello world"}]   # covers frame 0 (t=0) at fps=8
    res = overlay_captions(paths, fps=8, words=[], lines=one_line, position="bottom")
    assert res["frames_captioned"] == 2, res         # t=0.0 and t=0.125 are < 0.25
    after = [open(p, "rb").read() for p in paths]
    assert after[0] != before[0] and after[1] != before[1], "active frames must be painted"
    assert after[2] == before[2] and after[3] == before[3], "out-of-window frames untouched"

    # determinism: burn the same thing again on fresh frames → identical bytes.
    paths2 = []
    for i in range(2):
        p = os.path.join(d, f"b{i:06d}.png")
        Image.new("RGB", (240, 426), (20, 20, 20)).save(p)
        paths2.append(p)
    overlay_captions(paths2, fps=8, words=[], lines=one_line, position="bottom")
    h_a = hashlib.sha256(open(paths[0], "rb").read()).hexdigest()
    h_b = hashlib.sha256(open(paths2[0], "rb").read()).hexdigest()
    assert h_a == h_b, "the burn must be byte-deterministic (re-render is bit-stable)"

    # 4. no words → no paint, no crash (the runtime_blocked degrade path).
    p = os.path.join(d, "e000000.png"); Image.new("RGB", (240, 426), (0, 0, 0)).save(p)
    assert overlay_captions([p], fps=8, words=[]) == {"lines": 0, "frames_captioned": 0}

    print("edit_studio.engine.caption_burn self-check: OK (lines, active window, real burn, determinism)")


if __name__ == "__main__":
    _self_check()
