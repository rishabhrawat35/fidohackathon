# Reel Studio — one self-contained image: the FastAPI app + the reel render engine + its
# full runtime (headless Chromium for rendering, ffmpeg, and whisper.cpp for the voice
# features). It boots and shows the main screen with NO keys; the optional ANTHROPIC_API_KEY
# only upgrades which render code gets authored.
FROM node:20-bookworm-slim

# ---- system runtime: python, headless chromium, ffmpeg, whisper build tools, fonts ----
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-pip \
      chromium ffmpeg \
      git build-essential cmake curl ca-certificates fontconfig \
    && rm -rf /var/lib/apt/lists/*

# ---- whisper.cpp: local, offline speech-to-text for captions + silence trimming ----
# (Explicit build-time install of an open-source tool; nothing is fetched at runtime.)
# GGML_NATIVE=OFF avoids -march=native (which breaks the fp16 NEON path on arm64 GCC and
# would also pin the image to the build host's CPU) — portable across arm64 and x86_64.
RUN git clone --depth=1 https://github.com/ggml-org/whisper.cpp /tmp/whisper.cpp \
    && cmake -S /tmp/whisper.cpp -B /tmp/whisper.cpp/build -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=OFF \
    && cmake --build /tmp/whisper.cpp/build -j --target whisper-cli \
    && install -m 755 /tmp/whisper.cpp/build/bin/whisper-cli /usr/local/bin/whisper-cli \
    && rm -rf /tmp/whisper.cpp

# ---- a small multilingual whisper model (~148MB), downloaded (never committed) ----
RUN mkdir -p /models \
    && curl -fsSL -o /models/ggml-base.bin \
       https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin

# ---- playwright-core: the browser DRIVER (the browser itself is the system chromium above) ----
WORKDIR /opt/pw
RUN npm init -y >/dev/null 2>&1 && npm install playwright-core@1.47.0 --no-audit --no-fund

# ---- python deps ----
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /app/backend/requirements.txt

# ---- app code ----
COPY backend /app/backend
COPY frontend /app/frontend

# ---- engine runtime wiring ----
ENV EDIT_STUDIO_NODE_MODULES=/opt/pw/node_modules \
    PLAYWRIGHT_CHROME=/usr/bin/chromium \
    WHISPER_BIN=/usr/local/bin/whisper-cli \
    WHISPER_MODEL=/models/ggml-base.bin \
    CREATOR_CONFIG=/app/backend/config.json \
    PORT=8000

WORKDIR /app/backend
EXPOSE 8000
CMD ["python3", "app.py"]
