# llama-server folder

DebridAI needs `llama-server.exe` and its DLL files.

## For Bonsai 2.5 27B (PQ2_0 / PTQ1_0 + MTP): the PrismML fork

This project was built and tested with the **PrismML fork of llama.cpp**, a special fork made for Ternary Bonsai 2.5. It adds the `PQ2_0` / `PTQ1_0` packings and the built-in MTP draft head (speculative decoding).

- **Fork repository**: https://github.com/PrismML-Eng/llama.cpp
- **All prebuilt binaries (releases)**: https://github.com/PrismML-Eng/llama.cpp/releases
- **Release used for this build** (`llama-server` 0.7.0-dev, build 12128, commit `d7b289683`): https://github.com/PrismML-Eng/llama.cpp/releases/tag/prism-b12128-d7b2896
  Download the Windows x64 build (CUDA version for NVIDIA cards, e.g. `llama-prism-b12128-d7b2896-bin-win-cuda-13.3-x64.zip`) and unpack it here.

Newer fork releases exist too (for example `prism-b12232-f702476`). The `Q2_0` files also run on upstream llama.cpp from build `b11556` or newer, but `PQ2_0`, `PTQ1_0` and MTP drafting need the PrismML fork.

## Where to put the files

Unpack the build here, so the folder looks like this:

```text
llama-prism\
  llama-server.exe
  *.dll
```

DebridAI looks for `llama-prism\llama-server.exe` next to the app automatically. You can also point to another location with the `DEBRIDAI_LLAMA_BIN` environment variable.

For **Qwen 4** models (`qwen4exp` architecture), create a second folder `llama-qwen4\` next to this one and put a `llama-server.exe` that supports Qwen 4 inside it.

Models this fork does not know yet (for example `muse-glimmer` / `muse-spark` architectures) are started with the official `llama.cpp` build: DebridAI downloads or updates it into a third folder, `llama-muse\`, the first time you load such a model. You can also put that build there yourself.

Nothing in this folder is saved to Git (only this README is tracked).
