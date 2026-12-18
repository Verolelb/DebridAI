<p align="center">
  <img src="studio/assets/debridai.png" alt="DebridAI logo" width="128" height="128">
</p>

# DebridAI

**A local chat and coding agent. Free, open, and unfiltered.** DebridAI runs GGUF large language models (LLMs) directly on your machine with [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`). No account, no cloud, no filter: you pick the model and it answers.

[![Buy me a coffee](https://img.shields.io/badge/Buy%20me%20a%20coffee-PayPal-FFC439?logo=paypal&logoColor=white)](https://paypal.me/NicolasDEROUSSEAUX)

If DebridAI is useful to you, you can buy me a coffee. Thank you!

## Features

- **Chat** with any GGUF model loaded locally. You can change the model from the interface; the old one unloads and the new one loads.
- **Coding agent**: open a working folder. DebridAI can read and change files, and run commands in that folder.
- **Web search** with cited sources (Google, Bing, DuckDuckGo, Yahoo, plus custom engines).
- **Attachments**: text, code, PDF, DOCX, and images (with a vision model and its `mmproj` file).
- **Local dictation** (optional, faster-whisper on the CPU) and browser text-to-speech.
- **PDF export** of conversations.
- **Multilingual interface**: English (default), French, Spanish, and Chinese. Use the language selector in the top bar. The choice is saved in the browser.
- **Dark interface** in the browser, or in a native Windows window with the executable.

## Supported models

DebridAI can run **any GGUF model** that your `llama-server` build supports. Put the `.gguf` file in `models\` and select it in the interface.

- **Google Gemma (Gemma 2, Gemma 3, Gemma 4)**: yes, as GGUF. Google publishes QAT GGUF builds of Gemma 4 (`google/gemma-4-*-it-qat-q4_0-gguf`), and `ggml-org` / Unsloth publish other GGUF builds. Use a recent `llama-server` build. For image input, put the matching `mmproj` file next to the model. Gemma 4 audio and video input is not supported by the interface (images only).
- **Qwen**: Qwen 2.5, Qwen 3, and similar models use `llama-prism\`. Models with the `qwen4exp` architecture (Qwen 4) use a separate binary in `llama-qwen4\`, with CPU expert offload (`DEBRIDAI_QWEN4_NCMOE`).
- **Other families**: Llama, Mistral, DeepSeek, Phi, GLM, and others, as long as your llama.cpp build supports their architecture.
- **Vision**: if a `*mmproj*.gguf` file sits next to the model, DebridAI passes it automatically.
- **Formats**: GGUF only. `.safetensors`, GPTQ, and other formats must be converted to GGUF first.
- **If a new model is not recognised**: update the `llama-server.exe` files in `llama-prism\` (and `llama-qwen4\` for Qwen 4).
- **External server**: set `DEBRIDAI_LLM_URL` to use an LLM server that is already running instead of starting one.

## Requirements

- Windows 10/11 (the interface also works in a browser on other systems).
- [Python 3.10 or newer](https://www.python.org/downloads/) in your `PATH` — only for the source (`Start_DebridAI.bat`) version and dictation. The Windows installer does not need Python.
- An NVIDIA GPU is strongly recommended (CUDA builds of `llama-server` work well). Without a GPU, use a small model.
- One or more **GGUF** models (censored or uncensored, your choice).
- The **`llama-server.exe`** binary and its DLL files, from a recent [llama.cpp release](https://github.com/ggml-org/llama.cpp/releases).

## Installation

### Option 1 — Windows installer (recommended)

1. Download **`DebridAI-Setup-1.0.10.exe`** from the [Releases page](https://github.com/Verolelb/DebridAI/releases/latest).
2. Run it. The wizard installs DebridAI in your user folder (`%LOCALAPPDATA%\Programs\DebridAI`), with no administrator rights needed. It creates the `models\` folder, the `llama-prism\` folder, Start menu shortcuts (DebridAI, Models folder, llama-server folder) and an optional desktop shortcut.
3. Put your **`.gguf` models** in the `models\` folder (Start menu → *DebridAI - Models folder*). A `README.md` in that folder explains which files go there. For vision, add the matching `*mmproj*.gguf` next to the model.
4. Add **`llama-server.exe`** and its DLL files in the `llama-prism\` folder. In the app, click **Install llama-server** under *Folders*: it detects your graphics card, asks you to confirm, then downloads the right build from GitHub (PrismML fork of llama.cpp) and extracts it into `llama-prism\`. You can also do it by hand (Start menu → *DebridAI - llama-server folder*) with a build from [llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases).
5. Start **DebridAI** from the Start menu, then pick your model in the interface.

The installed version uses the native window (`DebridAI.exe`) and does not include dictation. Uninstall it from Windows Settings → Apps.

A **portable** executable is also on the Releases page: **`DebridAI-Portable-1.0.10.exe`** (the version number in the name is the app version). Put it in any folder and run it: on first launch it creates `models\` and `llama-prism\` folders with the same README guides next to the exe, and it keeps its chats in `studio\data\`. No installation, no administrator rights.

### Option 2 — From source (browser version, with dictation)

1. **Get the project**:

   ```bat
   git clone https://github.com/Verolelb/DebridAI.git
   cd DebridAI
   ```

2. **Add `llama.cpp`**: unpack a recent llama.cpp build (CUDA build for NVIDIA) into `llama-prism\`, like this:

   ```text
   DebridAI\
     llama-prism\
       llama-server.exe
       *.dll
   ```

3. **Add your model**: put your `.gguf` file in the `models\` folder (or at the root). For vision, also put the matching `mmproj` file next to it. Multi-part models (`...-00001-of-00002.gguf`) are supported.

4. **Start the app**: double-click **`Start_DebridAI.bat`**.
   The script creates the Python environment (`studio\.venv`), installs the dependencies on first run, starts the server at `http://127.0.0.1:9950`, and opens your browser. The model loads in 30 to 60 seconds, depending on your GPU.

   To build the native window version:

   ```bat
   Build_DebridAI_EXE.bat
   ```

   It creates **`DebridAI-Portable-<version>.exe`** at the project root (version read from `APP_VERSION` in `studio\server.py`). To build the installer yourself (needs [Inno Setup 6](https://jrsoftware.org/isinfo.php)):

   ```bat
   Build_Installer.bat
   ```

   It creates `dist_installer\DebridAI-Setup-<version>.exe`. The executable has no dictation (that feature stays in the `.bat` version).

## Usage

- **New chat**: `Ctrl + K`.
- **Settings**: the ⚙ button or `Ctrl + ,` (model, context size, GPU layers, search engines, dictation).
- **Code mode**: open a working folder in the left panel. DebridAI can read, write, and run commands in that folder.
- **Change the model**: select it in the interface. The old model unloads and the new one loads automatically.

Chats, settings, and logs are stored in `studio\data\`. Nothing leaves your machine, except web search requests when you start them.

## Configuration (environment variables)

| Variable | Default | Purpose |
| --- | --- | --- |
| `DEBRIDAI_PORT` | `9950` | Interface port |
| `DEBRIDAI_LLM_PORT` | `9951` | Port of the `llama-server` started by the app |
| `DEBRIDAI_LLM_URL` | – | Connect to an LLM server that is already running instead of starting one |
| `DEBRIDAI_LLAMA_BIN` | auto | Path to the `llama-server` folder or binary |
| `DEBRIDAI_MODELS_DIR` | – | Extra model folder(s), separated by `;` on Windows |
| `DEBRIDAI_CTX` | `32768` | Context size (tokens) |
| `DEBRIDAI_NGL` | `99` | Number of GPU layers |
| `DEBRIDAI_NO_AUTOLOAD` | – | `1` to skip loading a model at startup |
| `DEBRIDAI_NO_BROWSER` | – | `1` to skip opening the browser |
| `DEBRIDAI_REASONING_EFFORT` | `medium` | Reasoning effort (`low`, `medium`, `high`) |
| `DEBRIDAI_QWEN4_NCMOE` | `28` | MoE layers kept on the CPU for Qwen4 models |
| `DEBRIDAI_STT_MODEL` | `small` | Dictation model (`tiny`, `base`, `small`, `medium`, `large-v3`) |
| `DEBRIDAI_STT_LANG` | `fr` | Dictation language (`fr`, `en`, `auto`) |
| `DEBRIDAI_STT_SILENCE` | `2` | Stop dictation after N seconds of silence (`0` = off) |
| `DEBRIDAI_STT_AUTOSEND` | – | `1` to send the message when dictation ends |

## Project structure

```text
DebridAI\
  Start_DebridAI.bat          Launcher (creates the venv, installs, starts)
  Build_DebridAI_EXE.bat      Builds DebridAI-Portable-<version>.exe
  Build_Installer.bat         Builds dist_installer\DebridAI-Setup-<version>.exe
  installer\                  Inno Setup script and pre-install notes (en, fr, es)
  studio\
    server.py                 Local HTTP server, LLM calls, search, agent, dictation
    desktop.py                Native Windows window (WebView2)
    stt_worker.py             Dictation worker (faster-whisper, separate process)
    ui.html                   Interface (plain HTML/CSS/JS, no framework)
    DebridAI.spec             PyInstaller recipe
    assets\debridai.ico       Icon (debridai.png: 1024 px logo for the README)
    requirements.txt          Python dependencies
    requirements-stt.txt      Dictation dependencies (optional)
    data\                     Chats, settings, logs (ignored by Git)
  models\                     Your .gguf files (ignored by Git, README.md tracked)
    README.md                 Where to put models, vision files, Qwen 4 notes
  llama-prism\                llama-server binary and DLLs (ignored by Git, README.md tracked)
    README.md                 Where to download llama-server and how to place it
```

## License

DebridAI is released under the [MIT License](LICENSE).

## Notes for GitHub

- `.gitignore` excludes models (`*.gguf`), binaries (`*.exe`, `llama-prism\`, `llama-qwen4\`), the Python environment, and your personal data (`studio\data\`).
- Check that no chat or key (for example Reddit credentials in `studio\data\settings.json`) is committed.
- The `LICENSE` file (MIT) is at the project root.
- For a new release, update `APP_VERSION` in `studio\server.py` and `MyAppVersion` in `installer\DebridAI.iss`, rebuild, then publish a GitHub release with a tag like `v1.0.1`. The app checks the latest release at startup and offers the update button when the tag is newer.
