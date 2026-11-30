#!/usr/bin/env bash
# node: competitor_research.ai.acquire-media  (vendored yt-dlp call path, tier 3)
#
# The ONLY ToS-gray step (plan §7, §11). Kept tiny and bounded: logged-out,
# throttled, serial, viral-eligible content only, one-time (cached). The caller
# (acquire_media) enforces the daily cap and the viral gate BEFORE invoking this.
#
# Usage:  ytdlp_fetch.sh PERMALINK OUT_TEMPLATE
#   PERMALINK     the IG page URL (plan §11: yt-dlp input is the permalink, NOT
#                 a media file), e.g. https://www.instagram.com/reel/SHORTCODE/
#   OUT_TEMPLATE  yt-dlp -o template, e.g. /path/<post_id>.%(ext)s
#
# Env: YTDLP_BIN (default ./yt-dlp), SLEEP_REQUESTS (default 3),
#      COOKIES_FILE (optional) — a SECONDARY/throwaway account's cookies ONLY,
#      NEVER the main creator account (plan §11 login caveat). Default is logged-out.
#
# TOOL-INSTALL GATED (plan §9.2): yt-dlp is installed by the USER. Vendor it here:
#   curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp \
#        -o "$(dirname "$0")/yt-dlp" && chmod +x "$(dirname "$0")/yt-dlp"
# This script never runs sudo and never downloads anything during the build.
set -euo pipefail

PERMALINK="${1:?permalink required}"
OUT="${2:?output template required}"

HERE="$(cd "$(dirname "$0")" && pwd)"
YTDLP="${YTDLP_BIN:-$HERE/yt-dlp}"
SLEEP_REQ="${SLEEP_REQUESTS:-3}"

ARGS=(--no-playlist
      --sleep-requests "$SLEEP_REQ"
      --sleep-interval 2 --max-sleep-interval 5   # randomised backoff (plan §11)
      -o "$OUT")

# Logged-out by default. Attach cookies ONLY if a secondary account is configured.
if [ -n "${COOKIES_FILE:-}" ]; then
  ARGS+=(--cookies "$COOKIES_FILE")
fi

"$YTDLP" "${ARGS[@]}" "$PERMALINK"
