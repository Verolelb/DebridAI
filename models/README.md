# Models folder

Put your **GGUF** model files in this folder. DebridAI finds every `.gguf` file in `models\` (and in its subfolders) and shows it in the model list.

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
- Models are loaded on demand from the interface. The previous model unloads when you switch.

Nothing in this folder is saved to Git (only this README is tracked).
