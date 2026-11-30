# Vendored whisper models (install-gated — plan §9.2, §14)

Whisper.cpp ggml model files land here. **Default is MULTILINGUAL** so code-mixed
audio (e.g. Hindi + English) transcribes correctly (plan §14 Language) — an
English-only model mis-transcribes it.

| Model file | Size | When |
|------------|------|------|
| `ggml-small.bin` | ~0.5 GB | default (`competitor_research.whisper.model = ggml-small`) |
| `ggml-medium.bin` | ~1.5 GB | better accuracy, slower; set per account in config |

The active model is chosen by config `competitor_research.whisper.model` (name →
`<name>.bin` here) or an explicit `competitor_research.whisper.model_path`.
Nothing is hardcoded; nothing is downloaded during the build.

```sh
# downloaded by the user (plan §9.2); helper ships with whisper.cpp
bash ../tools/whisper.cpp/models/download-ggml.sh small    # -> ggml-small.bin
# or medium for higher accuracy:
bash ../tools/whisper.cpp/models/download-ggml.sh medium   # -> ggml-medium.bin
```
