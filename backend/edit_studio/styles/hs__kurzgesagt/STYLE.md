# Kurzgesagt Flat Explainer — style grammar

The grammar the composer agent reads before authoring a piece. Read with
`../_hs_engine/clips/y1_kurzgesagt.js` (the reference grammar) and `render/index.html` (the single-clip
host) to author a fresh `CLIP_SPEC` for a specific brief. The flat-science-explainer look: an abstract
idea drawn as **one concrete glowing object** in an infinitely-zoomable world, the camera travelling
between scales, the environment always gently alive.

1. **Essence.** Turn the abstract into a **thing** (a cell, a gear, a pipe, a city, a drop of water).
   Put it in a dark glowing world with satellite nodes around it. Environment layers (stars, particles)
   drift forever; the subject and its labels change **only on a narration beat**, then settle. A
   zoom/scale transition is the signature move for "what's inside".
2. **Look & materials.** Strictly flat, **no outline**. Shadow is a same-hue block one step darker;
   highlight is a white ellipse or a thin arc (two-tone facing: offset the shape down-right for a shadow
   band, up-left for a thin highlight edge, `v≈10–12px`, `w≈4–5px`). Rounded everything — organic blobs,
   round heads, tube limbs. **Every glowing body carries a radial glow** (the dark field exists to make
   the glow read).
3. **Colour.** One deep base + 2–3 high-saturation accents that contrast (teal vs magenta, orange-yellow
   vs indigo). **Do NOT use a blue→purple gradient field** — the author flags that as the #1 "AI slop"
   tell and `deliver.py` red-lights it. Use a flat `ink` or `navy` base (set `spec.theme`); glowing
   bodies in warm orange-yellow `#F48301 #FACC12` with a `#F9EF93` glow core, accents teal `#32BAEE`
   and magenta `#BE3A95`, white text `#F9FCFB`.
4. **Typography.** Rounded sans label pills on connector lines; title words stagger in (~45ms/char,
   0.5s cubic-out). Keep labels short. Type sits in the `spec.safe` band so caption/CTA chrome never
   covers it.
5. **Motion.** Obeys the shared `../_shared/MOTION.md` laws (seeded determinism, continuous world, no
   slideshow, living background). On top of them Kurzgesagt's feel is **"every frame has something
   moving, but the subject holds between beats"**: pops grow to ~90% in 0.25s and overshoot to ~108% at
   frame 20 then settle (`backOut(~1.1)`); siblings stagger 10–20 frames, limbs 3–4; scale travel uses
   **log-lerp zoom** (`CAM.zlerp`) and pauses + brightens the target 0.3s **before** diving in. Stars
   (~170) twinkle at individual phases; particles drift; foreground leaves sit at `blur(7px)` for depth.
   No uniform slow push to fill a pause — the change lands on the spoken word.
6. **Camera.** ~1/3 of the time zooming (scale travel + reveals, not filler); small pans between nodes
   (~0.7s); the reveal is a fast push (0.28s) or a slam (0.17s); more pull-out than push-in.
7. **Sound.** Picture-only — the upstream koubo (口播) TTS + music pipeline is not vendored.
8. **Captions & hook (IG).** The **hook** is the central concept-object popping in with its glow over
   the dark field in the first ~0.5s. Captions are the grammar's label pills (short, rounded), one beat
   at a time; the clip honours `spec.safe {top,bottom}` so they clear the IG chrome.
9. **Native moves.** Concept-object pop; satellite-node enter + highlight; label-pill grow on a connector;
   log-lerp scale dive ("zoom into the shell"); title word-stagger; the mascot bird/critter popping out
   for a beat; continuous star-twinkle + particle drift + signal pulses along connectors.
10. **Pitfalls.** The look lives or dies on constant micro-motion — a lazy version reads as a cheap PPT.
    A blue/purple gradient field is instant AI-slop (use flat ink/navy). Don't float or breathe the
    subject to fake life; put the change on the narration beat. Don't dive into a scale without first
    pausing + brightening the target. A glowing body without its radial glow looks pasted on. Blink is
    5-frames-closed / 10-open at irregular gaps and **never scales the eye to 0**.
11. **Engine.** The vendored huashu clip runtime, shared once at `../_hs_engine/` (`lib/` motion/camera/
    diagram/typo/chart/ui/collage/media/toon/finish/palettes, seeded `U.rng`; `clips/y1_kurzgesagt.js`
    registers `CLIPS['y1_kurzgesagt'].draw`; `clip.js` drives it from `window.CLIP_SPEC`).
    `render/index.html` sets `<base href="../../_hs_engine/">`, inlines a sample `CLIP_SPEC`
    (`{grammar, duration, fps, theme, data.center, cues:[{at,kind,text|data}]}`), and the adapter maps
    `renderFrame`/`__ready`/`__total` onto `window.renderAt(t)` / `window.READY` / `window.DUR`.
12. **Variation space.** The `data.center` concept-object (shape/colour via `data.center_style`, or a
    real image cropped into it via `data.image`); the theme (ink vs navy); the cue timeline (point /
    enter / highlight / number beats); whether a mascot appears; the number and colour of satellite
    nodes; the scale-travel depth.
13. **Vertical notes.** Native 16:9. For 9:16 (see `ports/9x16.md`): the clip grammar reflows to the
    portrait box (`ctx.box` from `spec.safe`); centre the concept-object on the lower-third line, stack
    satellite nodes vertically, set `spec.safe.top/bottom` for the IG chrome. 4:5 trims rather than
    recomposing.
