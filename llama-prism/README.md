# llama-server folder

DebridAI needs `llama-server.exe` and its DLL files from [llama.cpp](https://github.com/ggml-org/llama.cpp/releases).

1. Download a recent release build for Windows (for NVIDIA cards, take the **CUDA 12/13 x64** build).
2. Unpack it here, so the folder looks like this:

```text
llama-prism\
  llama-server.exe
  *.dll
```

DebridAI looks for `llama-prism\llama-server.exe` next to the app automatically. You can also point to another location with the `DEBRIDAI_LLAMA_BIN` environment variable.

For **Qwen 4** models (`qwen4exp` architecture), create a second folder `llama-qwen4\` next to this one and put a `llama-server.exe` that supports Qwen 4 inside it.

Nothing in this folder is saved to Git (only this README is tracked).
