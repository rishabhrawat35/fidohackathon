# Reel Studio

Turn a script into a finished vertical reel. You pick a visual style, paste your script, and the app
edits and renders a short video. It is built to play with voice well: it can read a recording, write
captions in the spoken language, cut out the dead air, and keep the cleanest take of a line.

The app runs on your machine with one command. It needs no API keys to start and to make a reel. If
you add your own Anthropic API key, it also writes brief specific render code for each reel instead of
the built in baseline look.

## Quick start

You need Docker installed. From this folder, run:

```bash
docker compose up
```

The first run builds the image, which includes a headless browser, ffmpeg, and a local speech to text
tool, so it takes a few minutes. When it is ready, open:

```
http://localhost:3000
```

You will see the main screen right away. Pick a style, paste a script, and click Build. Your reel
shows up under Creations at the bottom when it is done.

No keys are required. The app starts and renders a reel with an empty configuration.

## What it does

- Pick one of three built in visual styles for the reel.
- Paste the script you want on screen and in the voice.
- Captions in any language. It reads the voice in your clip, detects the language, and burns word
  timed captions. This runs locally, no key.
- Trim the dead air. It finds silences and long pauses in your clip and cuts them out. This runs
  locally, no key.
- Pick the best take. If you said a line more than once, it keeps the cleanest one.
- Watch each build in the Creations list and play the finished reel in the page.

## Optional: your Anthropic API key

Everything above works with no key. Adding a key unlocks AI authored reels, where the render code is
written for your specific script instead of the shared baseline.

1. Copy the example file:

   ```bash
   cp .env.example .env
   ```

2. Put your key in `.env`:

   ```
   ANTHROPIC_API_KEY=sk-ant-...
   ```

3. Start the app again with `docker compose up`.

If the key is missing or wrong, the app still runs and renders the baseline reel. It never blocks on a
key.

## Environment variables

| Variable | Required | What it does |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | No | Enables AI authored, script specific reels. Without it, the baseline renderer is used. |
| `EDIT_STUDIO_AUTHOR_MODEL` | No | The model used for AI authoring. Defaults to a current Claude model. |
| `PORT` | No | The port the app serves on. Defaults to 8000. |

The app starts with no `.env` file. See `.env.example` for the placeholders.

## How it works

- A FastAPI backend serves both the API and the single page frontend from the same origin.
- The reel is rendered by a headless browser driving a 2D canvas, then encoded to an MP4 with ffmpeg.
- Captions and trimming use a local speech to text model, so the voice features need no network and no
  key.
- AI authoring, when a key is set, is a single call to the Anthropic API that returns the render code
  for the reel.

## Notes

- The first reel on a fresh machine can be slow, because the browser renders the video frame by frame
  on the CPU.
- The styles included are the ones that render fully offline with the bundled tools.
