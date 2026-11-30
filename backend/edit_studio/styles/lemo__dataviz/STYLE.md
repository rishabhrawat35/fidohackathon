# Dataviz — style grammar

The grammar the composer agent reads before authoring a piece. Read with `render/` (the reference
implementation) to author fresh film code for a specific brief. A chart that tells a story: real
data drawn mark by mark on cream paper by a red-blue pencil, with handwritten notes pinned to numbers.

1. **Essence.** The chart is the film. Every mark is a real number and every movement is a chart
   operation (a mark lands, an axis grows, the scale changes, a series morphs, a note is pinned).
   Data is real and traceable; you change the framing, never the numbers. Pick the chart the data
   asks for (bars/race, scatter, map, waffle, slope, histogram, Sankey, line/stripes). One idea at a
   time: not a dashboard, not a keynote with charts. Three layers make it a story: a human scale
   (handwritten notes), a performer (a physical pencil), and the rhythm of the data.
2. **Look & materials.** Warm cream paper with fixed-seed fibre noise and a faint dot grid in world
   space; dark warm ink for axes and series, pale warm grey for grid and zero line, mono ticks. Data
   dots carry a thin ink ring; a mark lands with a short pop and thin ripple (suppress ripples when
   marks arrive < ~0.1s apart). Handwriting in pencil with per-glyph jitter and graphite grain,
   leaders as wobbly curves ending in an un-closed ring. Only the tip of the red-blue hex pencil
   shows, from the lower right. Plot box fixed in world space; notes pinned in data space.
3. **Colour.** Colour encodes one thing: the value. Diverging data uses a ColorBrewer RdBu-family
   ramp centred on a meaningful reference mean with symmetric span; data without a centre uses one
   sequential ramp. Everything else is ink on cream. Honesty beats drama: pale stays pale, never
   stretch a ramp. Pencil leads carry meaning: blue = memories/human notes, red = records/warnings;
   a change of lead marks a turn. One `accent` may bypass the ramp for a non-data mark.
4. **Typography.** IBM Plex Mono for ticks and kickers, Caveat for handwritten notes, Newsreader
   (serif) for the headline and the figure-caption subtitle. Title sits in world space above the plot
   and fades when the camera is close. Load every face with `document.fonts.load` before rendering.
5. **Motion.** Author all motion against `_shared/MOTION.md` (the shared method + QA loop); this section is only this style's material delta. The rhythm of the data is the rhythm of the film: map marks to a beat grid and
   accelerate by dividing the beat. Pencil acting: lift before each tap, land with shadow meeting
   the tip, tiny rebound; hurry as data densifies, tremble at a peak; it can flinch, hesitate, exit.
   Rescale reads as eased ratchet clicks; a morph is a staggered sweep. No fades to blank or
   dissolves: transitions are chart operations (axis growth, pull-back, rescale, morph).
6. **Camera.** A 2D camera `{x, y, zoom, roll}` over one sheet of paper; the film is one take.
   Vocabulary: extreme close-up on one mark, full view then dive, pull back as axes grow, track the
   pencil (newest mark ~60% of width), pedestal + Dutch creep for escalation, punch-in with shake for
   an outlier, locked-off for a morph, hold then pull back for a verdict, lateral pan over notes.
   Subjects fill >= 1/3 frame height at key moments; pin tick labels to a paper strip when the axis
   scrolls off.
7. **Sound.** Sonification is the music (pitch = value, rhythm = time density), graphite/paper/wood
   foley, true silence before a key mark. (Picture-only here — audio excluded from the vendor.)
8. **Captions & hook (IG).** The subtitle is the **figure caption**: serif, left-aligned with the
   chart, <= 2 lines under a hairline rule with a mono kicker for the range drawn so far, words
   appearing on their timestamps over a paper-colour band; hold >= max(1.8s, speech+0.6s); never over
   a signature operation. The **hook** is the first ~2s: the single most surprising mark or the empty
   plot with a handwritten question, pencil already moving. `?nosub` drops the caption band.
9. **Native moves.** One mark = one fact; axes grow with the story (y arrives when the unit is
   named); pinned annotations carry the arc; breaking the frame (torn edge stays as a scar);
   encoding morph (bars into waffle, map into ranking); scale switch (one value to series to longer
   record, never extrapolated); the empty next cell (dashed slot for the unknown).
10. **Pitfalls.** Select data columns by header name, never index; print every fact the narration
    claims. Notes colliding with later data -> data-space pins and a memory zone. Hold a pierced
    frame >= half a beat. Right-aligned notes are still written left to right. Helpers setting
    `globalAlpha` must multiply the incoming alpha. Steepen the pencil in dense passages.
11. **Engine.** Pure canvas2D. `render/engine.js` is the style (paper, camera, value ramps,
    `pencilStroke`, `inkShape`, `handText`, `dataDot`, `morphMark`, `drawPencil`, `caption`);
    `render/film.js` the timeline composition; `render/timeline.js` times/data wiring (`data/`,
    `lines.json`); `render/_core/lib.js` seeded helpers (`mulberry`, `hash`, `vnoise`). Deterministic:
    frame-by-frame on `t`, fixed seeds, no `Math.random` / wall-clock.
12. **Variation space.** Dataset and chart type; ramp and reference mean; structure (ranked race,
    map that becomes a count, before/after slope); opening (finished chart worked backwards, object
    before axis, question first); ending (one mark close, back to the object, headline revised);
    pencil lead meanings; pacing and silences.
13. **Vertical notes.** Native 16:9. For 9:16 (see `ports/9x16.md`): the plot box becomes a tall
    box with the caption band beneath; prefer charts that read tall (ranked bars, strips, waffles,
    long time series scrolled by the camera); notes pin above/below marks rather than beside. Text
    stays inside 84% height clear of IG chrome. 4:5 trims the memory zone.
