# Flat Vector — style grammar

The grammar the composer agent reads before authoring a piece. Read with `render/` (the reference
implementation) to author fresh film code for a specific brief. The mainstream explainer / SaaS
motion-graphics look: solid geometric shapes, a bold colour palette, and elastic overshoot that makes
everything feel alive. One continuous shot where one object carries every transition.

1. **Essence.** A flat world built from vector shapes, told in **one continuous shot** (reference:
   "One Dot" — a single circle becomes a sun, a city, a window, a character, a notification, a logo).
   Elasticity is the soul: every entrance is anticipation → stretch → squash → overshoot → settle. One
   hero moves at a time; the cut is carried by an element (a shape wipe, an object flying out), never
   a crossfade.
2. **Look & materials.** Strictly flat: solid fills, no gradients (or almost none), no strokes or a
   minimal one, clean negative space. Geometric characters rigged from primitives (limbs rotate on
   anchors, head bob, blink). Big colour-block slabs that collide. Tone-on-tone brand shapes may echo
   in the background and bookend the end frame.
3. **Colour.** A bold, saturated 5–6 colour palette, each with a job: e.g. ultramarine `#2B2BFF` field,
   coral `#FF5A4E`, sunflower `#FFC62B`, mint `#2EE6A8`, cream `#FFF6E9`, ink `#151433`. High contrast
   colour-vs-colour; the hero shape takes the hottest hue. Pick a palette per brief and hold it for the
   whole film.
4. **Typography.** Bold geometric / grotesque sans, few sizes, wordmark + one tagline. Type is set as a
   shape: it pops, wipes in or is carried by a moving element, then settles with the same elastic
   overshoot. Confident weight contrast; generous clear space around the logo lockup.
5. **Motion.** Author all motion against `_shared/MOTION.md` (the shared method + QA loop); this section is only this style's material delta. Overshoot easing (≈ `cubic-bezier(.34,1.56,.64,1)`) with the three-phase
   anticipation → burst → rebound; ~10% squash & stretch on travelling objects; **stagger 2–4 frames**
   between siblings; secondary action and follow-through on limbs and flags. One hero at a time;
   elements arriving together land in a rhythm, not a pile. 30fps feel.
6. **Camera.** Pure 2D: a push-in/pull-out and pans that follow the hero (a "continuous shot" through
   scales: dot → sky → city → window → desk). Camera moves ease in and out, and travel is usually
   carried by an element (the zoom happens *into* a shape that becomes the next scene).
7. **Sound.** (Picture-only here — audio excluded from the vendor; upstream audio.py synthesis not vendored.)
8. **Captions & hook (IG).** The **hook** is the opening drop: a bold colour field and one saturated
   shape dropping in with full squash/stretch inside the first ~0.5s (never >0.3s empty). Captions are
   short, bold, high-contrast lines set as shapes (pill / bubble / banner) that pop with the same
   overshoot, one at a time, held ≥ max(1.8s, speech+0.6s), kept inside the §13 safe zone.
9. **Native moves.** The elastic drop-in; staggered city/skyline pop-up; push into one window to a
   rigged character; shape-wipe (a bubble expands to fill frame, content bursts in inside it); icon
   burst (bars grow, check draws, heart pops, coin flips); everything collapsing / flying into the
   logo lockup with an elastic settle and a living-micro-motion hold.
10. **Pitfalls.** Gradients, drop shadows or glows kill the look. Don't move several heroes at once.
    Never use a crossfade as the transition. Elastic only where it earns it — over-bouncing text hurts
    legibility. No thin hairlines (they shimmer). Keep the palette to the chosen 5–6.
11. **Engine.** Hand-authored SVG scene driven by a single module in `render/index.html` (seeded
    mulberry32 `rng`, easing helpers, per-element timeline keyed to `cues.json`); `render/fonts.css`
    loads the faces. Page contract `window.renderAt(t)` (async, 1920×1080, 30fps, ~10s); a pure
    function of `t`, no `Math.random` / wall-clock, no state-triggered CSS transitions.
12. **Variation space.** Palette; the hero shape (dot, square, drop, pill); the world it grows into
    (city, desk, kitchen, dashboard); the character and its action; shape-wipe geometry; the invented
    brand + tagline; tempo; the final lockup.
13. **Vertical notes.** Native 16:9. For 9:16 (see `ports/9x16.md`): one continuous shot reads *better*
    tall — the scale-journey becomes a top-to-bottom drop, the hero falls through the frame. Re-stage
    the city/desk as a column, keep text in the central 84% height clear of IG chrome; a shape-wipe
    covers the whole 1080×1920 canvas. 4:5 trims side margin rather than recomposing.
