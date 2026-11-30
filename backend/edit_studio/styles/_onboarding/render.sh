#!/bin/sh
# Picture-only render wrapper (no audio stack). Sets the Chrome + ANGLE env so rendering is one
# command. Renders the SOURCE demo (its /core/ server root), where every style resolves.
#   sh _onboarding/render.sh still <slug> <t> [<t>...]      # review stills
#   sh _onboarding/render.sh clip  <slug> <a> <b>           # a..b @24fps -> stills (for a thumbnail)
#   sh _onboarding/render.sh video <slug> [--fps 24]        # full silent film -> mp4
# Needs LEMO_SRC (from setup.sh). Audio (mux.sh / tts / music) is deliberately never invoked.
set -e
SRC="${LEMO_SRC:?run . _onboarding/setup.sh first}"
export PLAYWRIGHT_CHROME="${PLAYWRIGHT_CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
export LEMO_ANGLE="${LEMO_ANGLE:-metal}"
mode="$1"; slug="$2"; shift 2 || true
demo="styles/$slug/demo"
case "$mode" in
  still) ( cd "$SRC" && node core/render/still.mjs "$demo" "$@" ) ;;
  clip)  a="$1"; b="$2"; ( cd "$SRC" && node core/render/still.mjs "$demo" --range "$a:$b:0.041667" --prefix f_ --out "$SRC/$demo/out/clip" ) ;;
  video) ( cd "$SRC" && node core/render/video.mjs "$demo" "$@" --out "$SRC/$demo/out/picture.mp4" ) ;;
  *) echo "usage: render.sh still|clip|video <slug> ..." >&2; exit 2 ;;
esac
