# Models folder

Put your **GGUF** model files in this folder. DebridAI finds every `.gguf` file in `models\` (and in its subfolders) and shows it in the model list.

## Bonsai 2.5 27B (the model this project was made for)

The build in this project uses **Ternary Bonsai 2.5 27B Uncensored Heretic** (PrismML's ternary model, uncensored Heretic version). Both files are on Hugging Face:

- **Repository**: https://huggingface.co/OS-Software/Ternary-Bonsai-2.5-27B-Uncensored-Heretic-GGUF
- **Chat model** (about 7.0 GB, `PQ2_0` packing with MTP draft head):
  https://huggingface.co/OS-Software/Ternary-Bonsai-2.5-27B-Uncensored-Heretic-GGUF/blob/main/Ternary-Bonsai-2.5-27B-Uncensored-Heretic-PQ2_0-mtp.gguf
- **Vision projector** (about 600 MB, needed for images):
  https://huggingface.co/OS-Software/Ternary-Bonsai-2.5-27B-Uncensored-Heretic-GGUF/blob/main/Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf

Put both files directly in `models\`:

```text
models\
  Ternary-Bonsai-2.5-27B-Uncensored-Heretic-PQ2_0-mtp.gguf
  Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf
```

This `PQ2_0-mtp` file needs the **PrismML fork of llama.cpp** in `llama-prism\` (see the README in that folder for the direct links). The `Q2_0` variants of the same repository also run on upstream llama.cpp (`b11556` or newer). The official, non-Heretic model is here: https://huggingface.co/prism-ml/Ternary-Bonsai-2.5-27B-GGUF

## Other models

DebridAI runs any GGUF model supported by your `llama-server` build (Gemma 2/3/4, Qwen 2.5/3, Llama, Mistral, DeepSeek, Phi, GLM...).

Example:

```text
models\
  gemma-4-12B-it-Q4_K_M.gguf          <- chat model
  gemma-4-12B-mmproj-F16.gguf         <- optional vision projector (same prefix or *mmproj*)
  qwen4\
    Qwen4-...gguf                     <- multi-part models are supported
```

Rules:

- **Format**: `.gguf` only. Convert other formats first, or download a GGUF build.
- **Vision (images)**: put the matching `*mmproj*.gguf` file next to the model. It is picked up automatically.
- **Multi-part models** (`...-000001-of-000002.gguf`): keep all parts in the same folder.
- **Draft head (MTP)**: if the file name contains `-mtp`, DebridAI enables speculative decoding.
- **Qwen 4** (`qwen4exp` architecture): also install the dedicated `llama-server.exe` in `llama-qwen4\` (next to this folder).
- **New architectures** (for example `muse-glimmer` / `muse-spark`): no manual step. If `llama-prism` does not recognise a model, DebridAI downloads or updates the official `llama.cpp` build into `llama-muse\` the first time you load it, then remembers the architecture.
- Models are loaded on demand from the interface. The previous model unloads when you switch.

Nothing in this folder is saved to Git (only this README is tracked).
