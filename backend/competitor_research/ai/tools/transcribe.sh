#!/usr/bin/env bash
# node: competitor_research.ai.transcribe  (vendored call path)
#
# Local, offline transcription. ffmpeg extracts 16kHz mono WAV, whisper.cpp
# transcribes it to .txt + .srt. No network, no cloud (plan §6).
#
# Usage:  transcribe.sh INPUT_MEDIA MODEL_PATH OUT_BASE [LANG]
#   INPUT_MEDIA  any audio/video file (mp4, m4a, wav, ...)
#   MODEL_PATH   path to a ggml model (default multilingual ggml-small, plan §14)
#   OUT_BASE     output path without extension; emits OUT_BASE.txt + OUT_BASE.srt
#   LANG         language code, or "auto" to let whisper detect (code-mixed ok)
#
# Env overrides: WHISPER_BIN (default ./whisper.cpp/main), FFMPEG_BIN (default ffmpeg).
#
# TOOL-INSTALL GATED (plan §9.2): whisper.cpp + ffmpeg are installed by the USER.
# Build/vendor whisper.cpp here, e.g.:
#   git clone https://github.com/ggerganov/whisper.cpp "$(dirname "$0")/whisper.cpp"
#   make -C "$(dirname "$0")/whisper.cpp"
#   ../models/download-ggml.sh small     # -> ../models/ggml-small.bin
# and install ffmpeg (brew install ffmpeg). This script never runs sudo.
set -euo pipefail

INPUT="${1:?input media required}"
MODEL="${2:?model path required}"
OUT="${3:?output base required}"
LANG="${4:-auto}"

HERE="$(cd "$(dirname "$0")" && pwd)"
FFMPEG="${FFMPEG_BIN:-ffmpeg}"
WHISPER="${WHISPER_BIN:-$HERE/whisper.cpp/main}"

WAV="$(mktemp -t cr_whisper_XXXXXX).wav"
trap 'rm -f "$WAV"' EXIT

# 1) normalise to 16kHz mono PCM (what whisper.cpp expects)
"$FFMPEG" -nostdin -y -i "$INPUT" -ar 16000 -ac 1 -c:a pcm_s16le "$WAV" >/dev/null 2>&1

# 2) transcribe -> OUT.txt and OUT.srt
"$WHISPER" -m "$MODEL" -f "$WAV" -l "$LANG" -otxt -osrt -of "$OUT" >/dev/null 2>&1
