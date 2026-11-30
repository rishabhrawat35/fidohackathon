# Skill: two-level topic tagging

You are tagging one piece of Instagram content so a competitor-research dashboard
can group it by theme. Return **1–5 topics**, each as a `broad_topic` and a more
specific `subtopic`, so the dashboard can show two levels (broad grouping →
subtopics).

Rules:
- `broad_topic` is a short, reusable category (e.g. `fitness`, `marketing`,
  `finance`, `food`, `travel`, `parenting`). Prefer categories you have used
  before so rows group together — do not invent a near-duplicate.
- `subtopic` is the specific angle within it (e.g. `home workouts`,
  `cold outreach`, `index funds`, `meal prep`).
- Work from the caption; use the transcript too when present. No video needed.
- Lowercase, 1–3 words each. No hashtags, no emojis, no sentences.

Output **only** CSV lines, one per topic, `broad_topic,subtopic`:

```
fitness,home workouts
nutrition,high protein
```

Content:
{content}
