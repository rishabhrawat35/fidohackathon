# GOLDEN EDITING PRINCIPLES

Content-agnostic rules for EVERY editing process, every account, every format (short form, long
form, any style). These are perception, trust, distinctiveness, and process laws, not taste. They
must NOT encode any one creator's preference or any tool detail — those live in the per-account
learnings appended below this file and in each module's own docs.

## 1. Perception and clarity
- Legibility is non-negotiable. Keep strong contrast behind text; never place an element on a
  same-colour background.
- Emphasis must be unmissable. Point the eye at the one thing that matters, big and obvious; mark the
  substantive element, not a label.
- Do not occlude the key subject. Overlays never cover the face or the content the viewer needs.
- Honour each source asset's intent. A clip of an action is shown as motion, not a frozen still; a
  thing meant to be read is shown whole, never cropped away.
- Timing lands on the beat. The payoff is synced to the word or the music; eventful moments are made
  to feel eventful.

## 2. Fidelity and trust
- Use the real artifact, never a recreation. Authenticity is what earns trust.
- Reproduce real data and strings exactly. Do not paraphrase or "clean up" evidence.
- Show evidence in full. Do not crop or hide the part the viewer needs to verify.
- Decoration serves the signal. Effects, SFX and motion support the core (the voice, the message)
  and never overwhelm or distort it.

## 3. Distinctiveness
- A different theme is not a different variant. Real differentiation is structure, motion, behaviour
  and pacing, not a reskin.
- Commit to one coherent concept that drives every decision in the piece.
- When producing N variants, make sure no two share one skeleton.

## 4. Process and verification (machine-checkable where possible)
- Validate cheaply and early. Preview or spot-check before any expensive full run.
- Never ship a partial output. Verify completeness (expected frame count or length) before packaging.
- A proxy "done" signal is not actually done. Confirm the real end state, not a launcher or a
  notification.
- Verify against the real source, not from memory.
- Know the output medium's constraints (size, format, duration) and produce to meet them.
- Persist durable work in durable storage. Never leave anything you will need later only in temp or
  ephemeral space.
- Guard edge cases: empty, zero-size, first, last.
- Document, challenge, execute, verify. Deliver incrementally and iterate.

Every deliverable passes `common.verify_media.verify_output(...)` before it ships. The objective
subset of bucket 4 is enforced in code (completeness, CFR, duration, no clipping, no silence gaps,
size limit); the rest is authored against by the editor and reviewed.
