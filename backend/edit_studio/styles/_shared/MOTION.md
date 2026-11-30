# Motion & Continuity — the shared motion grammar

The universal bar every style's authored film must meet, and the universal motion law for every style
in this catalogue. A style's `STYLE.md §5` (Motion) layers its own look-specific feel on top of this;
it must not contradict these laws. Read this with the style's grammar before authoring any
`renderAt(t)` / `render(t)` / timeline code.

These are **method, not subject**: they say how motion carries meaning, never what the film is about.
A style folder owns its palette, materials and signature move; this file owns the physics they all
obey. It is a **method, not a catalogue** — it tells the composer how to *derive* believable motion for
anything (a figure, an object, a crowd, a location, a fluid, an abstract or exotic subject) from a small
fixed basis plus a set of universal laws, so it never grows when a new subject appears.

> **One law.** Every moving thing is a set of **controls** (numbers that change over time: positions,
> angles, scales, parameters). Each control's value is
>
>     control(t) = rest + Σ primitive_signal(t)        // additive layers
>
> a **pure, seeded function of `t`** (no `Math.random`, no wall-clock), **sampled on the style's fps
> grid** (characters on twos / 12fps, camera + fx on ones / 24fps unless the style says otherwise),
> then **passed through the material constraint** (§5 of the style's STYLE.md). Author controls and
> their drivers — never the subject by name.

Naming discipline: a rule may name only the **role** a thing plays in the grammar — driver, dependent
control, contact, turning point, mover, surround, constraint, agent, field. It may not name an
object, surface, body part, or genre. Any example is a **set spanning domains**, never a single case.

## How this file is organised — two layers, one grammar
- **Part A — the laws (§0–§7).** The concrete floor every authored film meets, written in the language
  of the promo / motion-graphics render pipeline (a seeked timeline, a moving camera, living type).
  This is what every style's `STYLE.md §5` cites by name (determinism, the continuous world,
  camera-as-unifier, transitions, living type, background, light, the fast heuristics) and must not
  contradict. The section numbers are stable anchors — do not renumber them.
- **Part B — the method.** How to *derive* motion that meets those laws for **any** subject: the
  archetypes, the primitive basis, the parameters-from-scale, the universal principles, the failure
  catalogue (the challenge pass), and the recorded QA loop. Part A says what the film must achieve;
  Part B is how you build it and prove it.
- **The hold guard governs the exceptions.** Part A's "the camera is always moving" and "a truly static
  background is rejected" are the default for promo / motion-graphics styles. A style whose material or
  beat is a **locked frame, static-by-intent, or footage** satisfies the grammar by the hold guard in
  Part B — stillness that is the declared intent is not a failure. The laws and the guard do not
  conflict: the guard names when the "always moving" default is deliberately switched off.

---

# Part A — The laws (§0–§7)

## 0. Determinism is the floor — every frame is a pure function of `t`

Nothing below matters if a re-render drifts. The renderer seeks discrete frames out of order and re-runs
the whole film twice to prove it is bit-stable, so the frame at second `t` must depend on **`t` alone**.

- **No wall-clock, no live loop.** Never `Date.now()`, `performance.now()`, `setInterval`, `setTimeout`,
  or a `requestAnimationFrame` that accumulates. Drive everything off a paused timeline you seek, or off
  closed-form functions of `t`.
- **No `Math.random()` in the render path or at load.** Randomness that is re-rolled each load makes the
  particle field / grain / scatter differ run to run. Use a **seeded rng** (mulberry32 on a fixed seed)
  for any "random" layout, computed once from the seed, never from the clock.
- **Closed-form living detail.** A counter is `base + (t - t0)`; a typed line is
  `str.slice(0, round(lerp(0, n, u(t))))`; a sparkline/spectrum is a sum of sines over `t`; living grain
  is a texture **offset derived from `t`**, not fresh noise. Cheap, organic, reproducible.
- **Expose the seek contract.** The page offers `seek(t) = { timeline.pause(); timeline.time(t); tick();
  render(t); }` (GSAP: `tl.pause(t,false); ticker.tick()`), so the headless driver gets the exact frame
  and never a throttled-rAF frame that lags one step behind. (The engine bridge drives this as
  `window.render(t)` + `window.READY` + optional `window.DUR`; `renderAt(t)` is an accepted alias.)
- **Measure the split after the fonts load.** Wait for `document.fonts.ready` before measuring text or
  splitting characters — a pre-font fallback width stages the wrong layout.

If a scrubbed frame differs from the played frame, there is random or accumulation in the render — remove
it before anything else. (Part B states the same floor as the derivation formula `control(t) = rest + Σ
primitive_signal(t)` and as failure #11.)

---

## 1. One continuous world, never a slide stack

The deepest failure mode is the deck: a film that reads as title → body → bullets, one boxed scene
replaced by the next. A promo does not *explain*, it **states** — one beat per shot — and lets motion
carry the feeling. If a shot feels "short on information", that is usually the sign it is finally right.

- **One flowing world, not swapped sections.** Do not cross-fade `autoAlpha` between full-bleed panels;
  that is a slide change whatever eases it. Scenes change because the **camera or the world moves** —
  a push, a whip to another corner, an element carrying the cut — not because one panel lit as another
  dimmed. Build the world wider than the frame (overscan) so the camera has somewhere to go.
- **A hero persists.** Keep one subject alive across the majority of the film (aim > 60% of its length).
  Without something the viewer is carried through, no amount of per-scene polish escapes the deck.
- **One shot = one statement.** A line of ≤ 5 words beats a full sentence. If a claim needs > 6 words,
  split it into two beats or turn it into a visual (an icon, a number, a mockup). Long text is a bug.
- **Attention hierarchy, never inverted.** Within a beat: the line first, then the hero object, then the
  supporting detail. A status chip or badge must never arrive ahead of the line it belongs to.
- **Metadata is not content.** Package names, long URLs, version strings, footnotes — cut them. (A UI
  mockup is the one exception to text density: a product screen reads as an *image*, so it may be full of
  small type — but then it must be faithful to the real app's font, colour and layout.)

---

## 2. The camera is the unifier, and it is always moving

Once one rig moves the whole world, separate beats feel like one film. Without it, a polished deck is
still a deck. But a camera that only breathes a few percent reads as static — breathing is the floor,
not the answer when the film feels dead. (A style whose intent is a locked frame opts out here under the
hold guard, Part B.)

- **Breathing is the base layer (always on).** Drift-zoom the world rig slowly, `sine.inOut`, ±4–5% per
  beat, direction alternating, chained with no jump. The camera never sits perfectly still and never
  snaps. This alone does not read as "zoom in/out" — that needs a real change of shot size.
- **Change the shot size to tell the story.** Move the camera *to the element that is speaking*: close in
  on the new line / the arriving object / the button being clicked (target fills roughly a third to most
  of the frame), then pull back to wide when the composition needs the whole frame. Alternate sizes —
  two same-size shots in a row read flat. The camera **welcomes** the subject (arrives first), it does
  not chase it; new text appears after the move lands, not mid-move.
- **Two tempos.** Shot changes are brisk (`power2.inOut`); holds still get a slow `sine` push so a held
  logo or CTA never freezes. A film may open already in close-up and pull back.
- **Never reveal the world's edge.** A translating whip that uncovers a black gap reads as "turning a
  page". Clamp the camera so overscan always covers the frame.
- **Layer the HUD outside the rig.** Captions, labels and on-screen UI live on a screen layer that does
  not scale or clip with the world; impact shake lives on its own wrapper.

---

## 3. Transitions are choreography and depth — not editor presets

Two cuts always read cheap: the translating whip that bares a black edge ("page turn"), and the sudden
spin/yaw/zoom-with-blur (the language of a video-editor preset, not motion design). The right order:

1. **Breathing camera** (foundation, §2).
2. **Overlapping element choreography** — the old beat's elements leave fast (`power2.in`, directional
   blur) *while* the new beat's elements are already entering. The **time overlap** is what makes the
   change feel alive — not a camera effect.
3. **Object wipe** — a meaningful object *with thickness or depth* (an extruded logo, a glass card, a 3D
   tile, a brand shape) sweeps near the lens and covers the frame exactly at the cut; the scene changes
   behind it. A giant flat colour slab sweeping across is the failure this replaces — never a flat plane.
4. **Motivated zoom** — a push-through as a transition is rationed to ≈ ±1 per film and only with a
   reason (diving into a mockup screen, through a hole in the logo). A camera that merely closes on a UI
   area being used is demo language, not a shock cut, and is not counted against that ration.

Pick at least two kinds of transition per film, at least one with depth (3D/perspective), and use a wipe
at most twice. One transition repeated at every cut is a PPT template — just an expensive one. Any
startle effect (sudden zoom+spin+blur at every cut) is a red flag.

**In/out rhythm is asymmetric.** Enter slow and firm (0.7–1.3 s, `power4.out`); exit quick
(0.35–0.55 s, `power2.in`). Symmetric timing feels mechanical.

---

## 4. Living type — motion is the sentence too

Type is set as a shape that performs, then settles. Choose the motion to *match the meaning* of the line,
never at random: a zoom-in is emphasis; a pan along is gradual reveal; a pull-back is a reveal; a small
bounce is playful. Vary size, direction and position between consecutive lines — the same letter-stagger
on every centred all-caps title reads rigid.

- Default to sentence case with weight for emphasis (a highlighted keyword, word-by-word timing, size,
  a pause, or an object beside the word), not WORD-WALL ALL-CAPS centred every time.
- No automatic full stops. Punctuate only when it changes meaning (`?` for a real question); a trailing
  period on a two-word phrase reads like a template.
- A highlight (underline / pill / mark) is optional and decided per film — one shape, not on every line,
  and any ornament comes from the brand's own shapes.
- Set the initial `opacity:0` of split characters, marks and punctuation **in CSS**, not only on their
  wrapper — otherwise they flash full-on for a frame before the entrance tween starts.

---

## 5. The background is never still, and never louder than the subject

"Movement every second" does not mean "an object flies across every second" — that reading collapses
every film into bars-of-light streaking sideways. Choose **one** background-motion language per film
(two only if the background changes between segments), and make it different from the last film:

a textured surface + breathing camera + one slow shift (tint / light / grain); a large gradient drifting
or rotating slowly; floating blurred colour blobs; living paper grain **offset from `t`**; a single light
sweep per segment; a big geometric/brand shape rotating over 20–40 s in two parallax layers; particles
rising slowly (not horizontal); a grid breathing in scale/opacity; a giant ghost word drifting behind;
a themed photo with Ken Burns + two-layer parallax; alternating palette colour-fields snapped on a beat.
Horizontal streak/lane/rush is **only** for a speed/flow theme. A truly static background is rejected
(except where a style's declared intent is a locked, flat field — hold guard, Part B).

- **The background surface is rich, not flat.** The "dark ≤ 25% / light ≥ 80% under the text" rule is a
  *text-pocket* rule, not a command to make the whole field one flat colour. Give it ≥ 2 layers from the
  surface menu (horizon glow, duotone diagonal, mesh blobs, spotlight + tint, layered sky, texture + tint,
  grainy gradient) — all drawn from the palette.
- **The background submits to the text.** Put a darker (or lighter) pocket under type, keep background
  particles in the dark side of the palette and dim (opacity ≤ ~0.35 behind text), cap bright elements,
  and keep bloom **on objects only** (threshold ≥ 0.5 — a low threshold blooms the whole frame white).
- **Change the background only on a visible trigger.** A segment's mood or topic turns (problem → solution,
  claim → product, content → CTA), a colourful brand wants a colour rhythm, or an on-screen action
  changes it (a toggle, an object covering the lens, an icon filling the frame). The change happens
  *behind a cut / wipe / leak* where the frame is momentarily covered — never an unmotivated cross-fade.

---

## 6. Light, glow and blur — restraint reads as expensive

- **Glow belongs to objects, not titles.** A glow on every heading drains contrast and looks cheap. Keep
  titles clean white with a thin readability drop-shadow (`text-shadow: 0 4px 28px rgba(0,0,0,.5)`), and
  save glow for product objects, tiles, mockups, ornaments. The more realistic an element (an app-store
  row, a real button), the more wrong any glow on it is.
- **Light leak, not light streak.** A transition leak is a soft ball of light bleeding from the edge
  (large radial, heavy blur, `screen` blend, top layer, alternating sides), covering 40–60% of the frame
  at the cut — never a thin line sweeping across, never 100%.
- **Directional motion blur** on fast exits (a directional `feGaussianBlur` with a widened filter region,
  x/y −70%, width/height 240%, so the blur tail is not clipped to a box).

---

## 7. Fast heuristics — screenshot one frame and ask

- Could this frame be a corporate slide unchanged? → it fails; rebuild it.
- Do my eyes know where to look within 0.2 s? → if not, remove elements.
- Hide all the text: is the background still interesting but not noisy? → both must be yes.
- Is something moving because of the **camera**, not only because an element animates itself? → must be
  yes at every transition. (A locked-frame style answers this at the subject/material level instead —
  hold guard.)

---

# Part B — The method: deriving motion that meets the laws

## The three layers (so this file stays small in cases while rich in laws)
1. **This file** — always loaded. The laws (Part A), plus the archetypes, the primitive basis, the
   universal principles, the derivation procedure, the failure catalogue, the QA loop. It grows only in
   **universal laws**, never in named phenomena, so its context cost stays flat per phenomenon.
2. **`_shared/motion/recipes/<name>.md`** — loaded **only when a brief needs it**. Worked instances
   (a specific locomotion, a specific field turn, a specific optical rig). A phenomenon you can derive
   from the basis + laws needs **no** recipe; write one only when the derivation is non-obvious and
   reusable. Recipes may be as rich and detailed as the subject demands.
3. **The style's `STYLE.md` §5 Motion / §10 Pitfalls** — the **material delta** only: what this
   material does to the method (what it may deform, what it may not, what it anchors to). Never a copy
   of this file.

## Derivation procedure — do this for every shot
1. **List the movers.** Everything whose numbers change, the camera included.
2. **Classify each into an archetype** (table below). Most subjects combine several.
3. **Build its control rig** — the few numbers that actually move. Fewer, truer controls beat many.
4. **Pick primitives** per control from the archetype recipe.
5. **Set parameters from physical scale** (table below) — mass, size, medium, stiffness, energy.
6. **Layer secondary motion** — every primary move drives dependent controls that **lag and damp**
   behind it (the secondary-motion operator). Where the rig has no dependent control, add or couple
   one; where the material forbids trailing, omit it.
7. **Constrain by material** — apply the style's §5 rule last (what deforms, what only rotates or
   translates, what it stays in contact with).
8. **Shape the timing** — anticipation before a move, overshoot + settle after, ease never linear;
   cluster the spacing (slow-in/out); quantize character controls to the on-twos grid; stage so one
   action leads and the rest are staggered.
9. **QA loop** (below) — render, **assess the motion**, walk the failure catalogue, fix, re-render.

**Hold guard.** A mover that legitimately holds — a locked-frame or static-by-intent style, a
camera meant to be still, a subject the beat wants motionless — is **not** a failure. Do not
manufacture motion, camera moves, or dependent flapping where stillness is the intent. The failure
modes below (and Part A's "always moving" defaults) apply only where the material or the beat implies
life or movement.

## Archetypes — the variability engine (any subject maps here)
| Archetype | Is anything that… | Control rig | Primitive recipe |
|---|---|---|---|
| **Rigid body** | holds its shape | position, orientation | ballistic arc · spring settle · impulse+reaction · drag |
| **Articulated** | is jointed | per-joint angles + root | phase-offset cycle · eased key-poses · secondary on dependents |
| **Soft / deformable** | bends or flows | sampled points along a body | wave propagation + phase-lag · coherent noise · volume-preserving deform |
| **Aggregate / field** | is *many* | N agents, each a mini-rig | agent rules (flocking / radial impulse / attract-repel) · per-agent primitive · de-sync |
| **Ambient / environment** | is the world or the lens | global low-frequency drivers | shared noise *field* feeding every element · camera rig (lead-ease-settle + handheld noise) |

A location "moves" by moving the **camera** (its own rig) and by driving its contents. Exotic or
abstract subjects are an ordinary archetype with **exotic parameters** (no field → set g=0; no
inertia → damping high, mass≈0; many-segmented → articulated with many soft segments). Nothing is
special-cased.

## Primitive basis — the finite vocabulary (≤10; everything composes from these)
Each is one seeded function of `t` with one main knob. Compose by summing.
1. **Ballistic / field arc** — a body under a constant field moves on a **parabola** in that field's axis: `x = x0 + v0·t − ½g·t²`. Speed is **linear in t, zero at the turning point, maximal at the extremes**, so the motion naturally **dwells near the turning point** (a physical dwell, not a hold). The two halves are **symmetric only when start and end states are equal**; a difference in end state, drag, or an applied force is what breaks the symmetry — never impose asymmetry without one of those. Knob: `g`, `v0`. *(a thrown mass, a falling object, a launched light pulse)*
2. **Damped spring / settle** — `x = tgt + A·e^(−ζωt)·cos(ωt)`. Reaches with 1–2 overshoots. Knob: stiffness `ω`, damping `ζ`. *(an impact, a snap, a recoil, a jiggle)*
3. **Oscillator** — `A·sin(2πf·t + φ)`. Knob: `A, f, φ`. *(a breath, a sway, a hover, a beat, a pendulum)*
4. **Coherent noise** — seeded value/Perlin, **smooth** not per-frame white. Knob: amplitude + frequency band + octaves. *(a gust, a tremor, a flicker, a surface, a handheld drift)*
5. **Easing / shaping** — ease-in/out/inout, hold, **step-quantize** (on-twos). Shapes *when* a change lands; anticipation = a short reverse-ease before the main move. Knob: curve + duration.
6. **Drag / terminal** — `v ← v − k·v·dt` → approaches terminal speed. Knob: `k` (medium). *(a feather, a body in water, air resistance, a trailing lag)*
7. **Wave propagation / phase-lag** — the same signal travels a chain of segments with a per-segment delay. Knob: wave speed, segment offset. *(a whip, a flag, a spine, a swimmer, a wave through a crowd)*
8. **Phase-offset cycle** — N controls run one cycle at offset phases. Knob: period, duty, per-limb phase, contact pattern. *(a gait, insect legs, wings, rowing, a ripple)*
9. **Agent / field rules** — each of N bodies driven by local rules: flocking (separation/alignment/cohesion), radial impulse, attract-repel. Knob: neighbour weights, radius. *(a crowd, a flock, an explosion, a swarm, a particle field)*
10. **Impulse / state event** — a discrete event injects energy or switches state, then a spring/arc carries the response. Knob: time, magnitude. *(a hit, a cut, a trigger, a flash)*

Plus two operators used everywhere:
- **Secondary-motion** — a dependent control is a **delayed, damped copy of its driver**,
  `coupled(t) = damp · driver(t − τ)` — **stateless, a pure function of `t`; never integrate
  frame-to-frame state**. Where the rig has no dependent control to carry overlap, add one or couple
  an existing one; where the material forbids trailing, omit it.
- **Constraint** — clamp to the material (what may deform, rotate-only, length-preserving,
  volume-preserving) and to the world (do not interpenetrate geometry a mover should contact, nor
  detach from a contact it should hold).

## Parameters from physical scale — so the numbers aren't vibes
| Physical fact | Drives | Rule of thumb |
|---|---|---|
| **Mass** | accel, settle, effort | heavy = slow to start/stop, long low-frequency settle, visible resistance; light = snappy |
| **Size** | frequency | big = slow (`f ∝ 1/√size`); small = fast |
| **Medium** | drag `k` | vacuum→0, thin→small, thick→large (slow, no sharp stops), viscous→huge |
| **Stiffness** | damping `ζ` | stiff = few tight overshoots; floppy = many loose ones; a rigid material = `ζ`→critical, no bend |
| **Energy of the event** | amplitude | a tap vs a blast scales A, not the shape |

Give every mover a real-world anchor before picking numbers. Exotic worlds just move the anchors.

## Universal principles — the laws every mover obeys (breadth, not cases)
Each is a universal law; worked instances live in recipes. Hold the bar: every line is (i) true across
all five archetypes, (ii) free of any named case, (iii) non-redundant.

**Timing & spacing.**
- **Spacing is the signal, not the keys.** The distance between successive samples *is* speed;
  evenly-spaced samples read mechanical, clustered spacing (slow-in / slow-out) reads alive. Vary
  spacing through every eased move.
- **Moving hold.** A pose that must persist still drifts and settles continuously — a positive rule,
  not merely the absence of a dead hold.
- **Overlap & follow-through are timing offsets** between coupled controls: parts start and stop at
  **staggered** times. Simultaneous start/stop of everything is the core stiffness tell.
- **Pose-to-pose vs straight-ahead** are two authoring modes: pose-to-pose for planned, legible
  beats; straight-ahead for unpredictable, flowing motion. Choose per shot.

**Weight, force & balance.**
- **A mass keeps its support** — its center of mass stays over a contact, or the body must visibly
  **catch itself**. Loss of balance that is never caught reads as weightless.
- **Every action has a reaction** — a push pushes back, a thrown mass shifts the thrower, an impulse
  leaves recoil and an aftermath. Conserve it.
- **Weight is shown by resistance and settle time**, not speed alone — readable effort before a heavy
  move, a longer settle after.

**Staging & composition.**
- **One idea per beat.** The primary action must read in **silhouette/contour before detail**; stage
  and light so the beat is legible in one glance. (A silhouette exists in flat and dimensional styles
  alike.)
- **Lead the eye** — stagger so exactly one action is primary at a time; attention is a budget.
- **Composition holds under camera motion** — a moving frame still deliberately places **every**
  relevant actor across the whole move, not only the hero; a secondary mover must not be cropped,
  stranded, or left ambiguous as the frame travels.
- **Screen-direction continuity** — a mover that exits one side enters the next shot from the
  consistent side; motion direction is conserved across a cut unless a change is shown.

**Optical / viewpoint logic.**
- **One consistent implied viewpoint** governs the frame; parallax rate scales with depth. (A flat
  style satisfies this trivially with no parallax — it is not contradicted by it.)
- **Emphasis follows the beat's subject** — the point of attention is placed and held on what the beat
  is about. (Expressed as attention; the *means*, e.g. focus falloff, is a §5/production choice.)

**Lighting & value logic.**
- **Light has a consistent direction and the scene's values agree with it over time** — highlights and
  shadows move coherently, a light event has a consistent falloff, values do not pop frame to frame.
  A flat style expresses this as consistent flat **value design**; a dimensional style as coherent
  cast light. This is the neutral home for anchoring a subject against its surround: as value/light
  separation, chosen per the material, not as a mandated shadow.

**Continuity & conservation.**
- **State is conserved across cuts** — position, pose, props, scale, light, and orientation of
  attention persist unless a change is shown.
- **Material conservation** — volume, length and mass behave per the material under any deformation;
  the constraint operator is a conservation **law**, not a cosmetic clamp.

## Failure catalogue — the challenge pass (archetype-agnostic; they bite every subject alike)
Author so none of these is true. This is the checklist the QA loop runs.
1. **Linear / constant speed** — a raw `lerp` on a move that should feel forced → ease or accelerate; cluster the spacing.
2. **Fake / symmetric field arc** — a `sin`/`lerp` path, or symmetry imposed without a reason (the two halves differ only with a changed end state, drag, or applied force) → a constant-field parabola: speed zero at the turning point, growing to the extremes.
3. **No anticipation / follow-through / overshoot** — a move with nothing around it → anticipate, then settle; dependents lag.
4. **White noise** — jitter re-randomised per sample flickers → coherent seeded noise.
5. **Everything moves at once** — no staging, no lead → one action reads; stagger the rest by phase.
6. **No secondary motion** — rigid, lifeless dependents → couple a dependent control to each primary; add one if the rig lacks it.
7. **Un-quantized stepping** — smooth sampling kills an intended stepped cadence → quantize to the style's grid.
8. **Transitions hiding animation** — a fade/dissolve laid over an under-animated beat → cut cleanly, or use the style's own declared signature transition; never paper over missing motion.
9. **Dead hold** — a value frozen where the material implies continued life → it still breathes, drifts, settles. **Not** a failure: a physical dwell at a turning point (#2), or a deliberate hold under the hold guard.
10. **Scale-blind parameters** — unlike masses behaving identically → tie knobs to mass/size/medium.
11. **Broken determinism** — `Math.random` / wall-clock → pure function of `t` + fixed seed (§0).
12. **Material violated** — a deformation the material forbids, or a stretch it cannot → apply the §5 constraint.
13. **Forgotten camera** — the camera snaps or sits dead where it should be a mover → lead, ease, settle; express handheld amplitude as a **fraction of frame dimension, not pixels** (scale-invariant). (A camera meant to be locked is not a failure — hold guard. Framing/cutting vocabulary is a brief/story-layer concern: see `recipes/camera-editorial.md`.)
14. **Uniform aggregate** — N agents in lockstep → de-sync phase, scale, speed, start per agent.
15. **Effect without cause or consequence** — force with no reaction or aftermath → an impulse has recoil, debris, and a settle.
16. **Subject unanchored or illegible** — an element does not resolve as itself, is occluded **by its surround or by its own parts** at the beat that carries meaning, or is indistinguishable from its neighbours/ground → keep the meaning-bearing action unoccluded (route a limb or trailing dependent clear of the subject's own silhouette and read-point, not across it); give every element a stable identity and separation (by value/light per §5; a style whose material is intentionally contactless or flat satisfies this its own way, not by a mandated shadow).
17. **Floaty weightlessness** — infinite ease, no reaction at a contact → give the move a ground reaction and a finite settle.
18. **Twinning / dead symmetry** — paired controls mirror exactly → offset their phase/timing.
19. **Even spacing** — samples equidistant through an eased move → cluster toward the slow ends.
20. **Orientation pops / axis flips** — a rotation jumps or gimbals → interpolate the shortest coherent arc.
21. **Contact slip** — a contact that should hold drifts → pin it for its duration.
22. **Broken screen-direction** — a mover reverses side across a cut with no reason → keep direction continuous.
23. **Light / value popping** — direction or values jump between samples → move light coherently.
24. **Moving-hold-gone-dead** — a persisting pose that stops drifting entirely → keep a live idle under it.
25. **Actor lost to camera motion** — a relevant mover is cropped, stranded, or made ambiguous as the frame moves → compose every actor for the moving frame across the whole move, or give it its own shot.

## QA loop — REQUIRED and RECORDED (this is the change that actually raises quality)
Stills prove the *look*; they are weak on motion. So:
1. Author → render a **clip** (or a dense frame-strip at the step fps) of each action.
2. **Assess the motion** across the frame sequence. Walk the failure catalogue against what you see,
   and run §7's fast heuristics on a representative frame.
3. Fix the worst offenders. Re-render. Repeat **at least once**.
4. **Record the pass** in `manifest.qa.motion_review` (date + what you checked + verdict). A style is
   not `verified` until this is recorded. Do not sign off from a single still.

## Recipe index — on-demand, pull the one a brief needs
These are loaded only when relevant; they do not enter the always-on context otherwise.
- `recipes/launch-and-settle.md` — launch → field-arc → settle, for any rigid or articulated mover.
- `recipes/secondary-and-overlap.md` — coupled delayed-damped dependents, pseudo-trails, follow-through offsets.
- `recipes/weight-timing-spacing.md` — spacing charts, ease families, weight/balance, moving holds.
- `recipes/staging-depth.md` — spatial legibility, occlusion order, value/light anchoring, parallax, scale-by-distance (flat styles opt out of dimensional cues).
- `recipes/camera-editorial.md` — framing vocabulary, coverage, push/pull, cut-on-action, screen direction (narrative pieces only; locked-frame/footage styles keep the lock).

## Extending this grammar
A new phenomenon is almost always a **composition of the basis + the universal laws** — derive it,
don't add it here. Worth-saving, non-obvious derivations become a file under
`_shared/motion/recipes/`, loaded on demand. The core may grow in **universal laws** (that is the
intended enrichment) but **never in named phenomena or cases** — that discipline is what keeps this
file O(1) in phenomena while coverage stays O(∞).

---

*Sources folded into these laws: the method-first motion & continuity grammar (the edit-studio motion
standard) provides Part B and the One-law floor; the concrete §0–§7 promo-motion laws of Part A
generalise the anti-slideshow design laws and tested technique recipes shipped with
`bangtutorial/bang-motion` (`references/anti-ppt.md`, `references/techniques.md`, MIT). Named subjects,
example rundowns and language-specific copy from those docs are intentionally left out — a style's own
`STYLE.md` owns the look; this file owns the motion.*
