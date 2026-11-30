#!/bin/sh
# One-time setup for vendoring styles from lemo-opuscar. Idempotent: re-running is cheap.
# Does the jobs that are per-repo/per-machine, NOT per-style:
#   1. shallow-clone (or update) the source into a scratch cache OUTSIDE this repo
#   2. npm install --ignore-scripts   (deps = playwright-core + three; scripts off = no external code run)
#   3. resolve a headless Chrome      (reuse the system Google Chrome via PLAYWRIGHT_CHROME)
# Prints the env to export before rendering. Never commits the clone or node_modules.
#
#   . _onboarding/setup.sh            # run + export into the current shell (note the leading dot)
#   LEMO_SRC=/path sh _onboarding/setup.sh   # custom clone location
set -e

SRC="${LEMO_SRC:-${TMPDIR:-/tmp}/lemo-opuscar}"
REPO_URL="https://github.com/lemomo-ai/lemo-opuscar"

if [ -d "$SRC/.git" ]; then
  git -C "$SRC" fetch --depth 1 origin >/dev/null 2>&1 || true
else
  echo "cloning $REPO_URL (shallow) -> $SRC"
  git clone --depth 1 "$REPO_URL" "$SRC"
fi
SHA="$(git -C "$SRC" rev-parse HEAD)"

# deps: playwright-core + three only. --ignore-scripts keeps us from executing the package's
# install hooks (the auto classifier blocks a plain `npm install` as external code).
( cd "$SRC" && npm install --no-audit --no-fund --ignore-scripts >/dev/null )

# browser: prefer the system Google Chrome (no download). Falls back to a note if absent.
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if [ -x "$CHROME" ]; then
  PLAYWRIGHT_CHROME="$CHROME"
else
  echo "note: system Chrome not found; install the matched browser with" >&2
  echo "  ( cd \"$SRC\" && node node_modules/playwright-core/cli.js install chromium-headless-shell )" >&2
fi

# ANGLE backend: Metal on macOS (fast WebGL); swiftshader on a virtualised/CI GPU (slow but renders).
case "$(uname -s)" in Darwin) LEMO_ANGLE="${LEMO_ANGLE:-metal}" ;; *) LEMO_ANGLE="${LEMO_ANGLE:-default}" ;; esac

export LEMO_SRC="$SRC" PLAYWRIGHT_CHROME LEMO_ANGLE
echo "LEMO_SRC=$SRC"
echo "LEMO_SHA=$SHA"
echo "PLAYWRIGHT_CHROME=$PLAYWRIGHT_CHROME"
echo "LEMO_ANGLE=$LEMO_ANGLE"
echo "ready. vendor a style:  python3 _onboarding/vendor.py vendor --src \"$SRC\" --slug <slug> --render"
