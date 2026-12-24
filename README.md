<p align="center">
  <img src="studio/assets/debridai.png" alt="DebridAI logo" width="128" height="128">
</p>

# DebridAI

**A local chat and coding agent for Windows. Free, open, and unfiltered.** DebridAI runs GGUF large language models (LLMs) directly on your machine with [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`). No account, no cloud, no filter: you pick the model and it answers.

[![Buy me a coffee](https://img.shields.io/badge/Buy%20me%20a%20coffee-PayPal-FFC439?logo=paypal&logoColor=white)](https://paypal.me/NicolasDEROUSSEAUX)

If DebridAI is useful to you, you can buy me a coffee. Thank you!

## Features

- **Chat** with any GGUF model loaded locally. Change the model from the interface at any time: the old one unloads and the new one loads.
- **Coding agent**: open a working folder. DebridAI can read and change files, and run commands in that folder (each command asks for your approval). The agent cannot repeat the same action twice in one turn (same command, file, page or search): it uses what it already has and ends with its answer as soon as the task is done. The line under "The agent picks the next action" is its intention, not its answer.
- **Web search** with cited sources: Google, Bing, DuckDuckGo, Yahoo, plus your own custom engines. The 🌐 **Web** button works in both modes: in Chat, DebridAI searches before answering; in Code, the agent can search the web and read pages by itself (for example to find the official page and the right command to install a tool), with the same sources cited. Every command still asks for your approval.
- **Attachments**: text, code, PDF, DOCX, and images (with a vision model and its `mmproj` file).
- **Local dictation** with faster-whisper, included in the app. Dictate your message with the microphone button; the `auto` button sends it as soon as the dictation is ready.
- **Spoken answers (optional)**: DebridAI can read its final answers out loud with Kokoro 82M, a small voice model that runs on your CPU (no graphics card needed). Voices in English, French, Spanish and Chinese, automatic voice that follows the interface language, adjustable speed, a mute button while reading, and a pronunciation list for tech words (React, useEffect, Next.js, kubectl, Postgres…). The voice is a separate download (≈ 354 MB) saved in `models\tts\kokoro`. Markdown and code blocks are not read.
- **TTS Studio tab (optional)**: a dedicated speech studio, built like the MOSS-TTS tab, with three engines: ZONOS3-Mini (NVIDIA GPU, about 2.1 GB; 27 built-in voices and voice cloning from a reference audio; speed, target loudness, temperature and seed), MagpieTTS 357M (NVIDIA GPU, about 1.3 GB, downloaded automatically on first use; 5 voices, 10 languages, sample rate option, no voice cloning) and Pocket TTS (CPU or GPU, about 1.6 GB for the 6 language packs; voice cloning from a reference audio is required). Files go in `models\tts\zonos3`, `models\tts\magpie`, `models\tts\pocket` and `models\tts\llama-tts`.
- **Left panel controls**: a *Stop all* button stops everything running at once (model loading, answer, reading, dictation, generation), and a silence slider sets the delay after which dictation stops by itself.
- **Phone access on Wi-Fi (optional)**: in Settings > Phone (Wi-Fi), turn on "Allow my phone". The page shows the address to open on the phone (for example `http://192.168.1.20:9950`) and a 6-digit access code to type once. The server accepts the phone only on the local network and only with that code; turn it off when you are done. If Windows Firewall asks, allow DebridAI on private networks.
- **Guided first launch**: a welcome guide (dictation, `auto` send, documents and images, `Web` search), a recommended profile for your PC, llama-server installation in one click, a language chooser (English, French, Spanish, Chinese) that applies right away, a "Download your first model" panel with the two suggested uncensored models, and a "Read answers out loud?" choice that checks your PC (RAM and CPU cores) before offering the voice download.
- **Recommended profile for your PC**: DebridAI reads your GPU, VRAM, RAM and CPU and proposes settings that fit (context size, GPU layers, Whisper model, agent steps, Web sources). One click applies them. You can redetect and reapply them in Settings.
- **One-click llama-server install**: DebridAI detects your graphics card and downloads the right llama.cpp build (CUDA, Vulkan or CPU) from GitHub.
- **Hugging Face model downloader**: paste a repository address, pick a `.gguf` variant (and the `mmproj` file for vision), and DebridAI downloads it with a progress bar and a disk space check. Each download goes into its own subfolder of the models folder (for example `models\Ternary-Bonsai-2.5-27B-Uncensored-Heretic\`), with its `mmproj` file, so several models never mix. For a first download, DebridAI suggests two uncensored models (Ternary-Bonsai 2.5 27B and Qwen4 35B-A3B) and pre-selects the file size that fits your VRAM and RAM.
- **AI role (system prompt)**: in Settings, give your AI a role, tone or personality. Choose *Add to the role* (your text replaces the default role, the built-in rules stay) or *Replace the role* (your text becomes the whole system prompt). Four ready-to-use examples, a Clear button and a Back to default profile button. In Code mode, your text only sets the tone of the final answer.
- **PDF export** of conversations.
- **Interface in 4 languages**: English (default), French, Spanish, and Chinese. Use the language selector in the top bar.
- **Dark interface**, in a native Windows window (WebView2) or in your browser.
- **Built-in update check**: the app tells you when a new version is out and can install it for you.

## Requirements

- **Windows 10 or 11**.
- An **NVIDIA GPU with CUDA** is strongly recommended. AMD, Intel and CPU-only setups work too: the app installs the matching `llama-server` build.
- One or more **GGUF** models (censored or uncensored, your choice). DebridAI can download them from Hugging Face for you.
- **`llama-server.exe`** and its DLL files. The app installs them for you on first launch, or you can add a build from [llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases).
- [Python 3.10 or newer](https://www.python.org/downloads/) in your `PATH` — only for the source version (`Start_DebridAI.bat`). The installer and the portable exe do not need Python.

## Installation

### Option 1 — Windows installer (recommended)

1. Download **`DebridAI-Setup-<version>.exe`** from the [Releases page](https://github.com/Verolelb/DebridAI/releases/latest).
2. Run it. The wizard installs DebridAI as `DebridAI.exe` in your user folder (`%LOCALAPPDATA%\Programs\DebridAI`), with no administrator rights. It creates the `models\` and `llama-prism\` folders, Start menu shortcuts (DebridAI, Models folder, llama-server folder) and an optional desktop shortcut.
3. Start **DebridAI** from the Start menu.
4. On first launch, follow the guide:
   - the **welcome guide** presents the main buttons;
   - the **recommended profile** adapts the settings to your PC;
   - if `llama-server.exe` is missing, click **Install now**: DebridAI detects your card and downloads the right build into `llama-prism\`;
   - in the **Model** card, click **Download a model**, paste a Hugging Face repository address (with `.gguf` files and, for vision, an `mmproj` file), pick a variant, then click **Load**.

### Option 2 — Portable executable

Download **`DebridAI-Portable-<version>.exe`** from the [Releases page](https://github.com/Verolelb/DebridAI/releases/latest) and put it in any folder. On first launch, a panel asks where to store **llama-server (prism)** and your **models**: keep the folders next to the exe or pick other folders with **Browse…**. The choice is saved in `DebridAI-Portable.json` next to the exe. Chats stay in `studio\data\`. No installation, no administrator rights.

### Option 3 — From source

1. **Get the project**:

   ```bat
   git clone https://github.com/Verolelb/DebridAI.git
   cd DebridAI
   ```

2. **Start the app**: double-click **`Start_DebridAI.bat`**.
   The script creates the Python environment (`studio\.venv`), installs the dependencies on first run, starts the server at `http://127.0.0.1:9950`, and opens your browser. Then install `llama-server` and a model from the app as above.

## Models

DebridAI can run **any GGUF model** that your `llama-server` build supports. Put the `.gguf` file in `models\` and select it in the interface, or download it from Hugging Face inside the app.

- **Google Gemma** (Gemma 2, Gemma 3, Gemma 4): yes, as GGUF. Google publishes QAT GGUF builds of Gemma 4 (`google/gemma-4-*-it-qat-q4_0-gguf`), and `ggml-org` / Unsloth publish other GGUF builds. Use a recent `llama-server` build. For image input, put the matching `mmproj` file next to the model. Gemma 4 audio and video input is not supported by the interface (images only).
- **Qwen**: Qwen 2.5, Qwen 3 and similar models work with `llama-prism\`. Models with the `qwen4exp` architecture (Qwen 4) use a separate binary in `llama-qwen4\`, with CPU expert offload.
- **Other families**: Llama, Mistral, DeepSeek, Phi, GLM and others, as long as your `llama-server` build supports their architecture.
- **Vision**: if a `*mmproj*.gguf` file sits next to the model, DebridAI passes it automatically. With the Hugging Face downloader, the `mmproj` file is offered automatically.
- **Formats**: GGUF only. `.safetensors`, GPTQ and other formats must be converted to GGUF first.
- **Multi-part models**: supported (`...-00001-of-00002.gguf`). The downloader groups the parts for you.
- **External server**: set `DEBRIDAI_LLM_URL` to use an LLM server that is already running instead of starting one.

## Using DebridAI

- **New chat**: `Ctrl + K`.
- **Settings**: the ⚙ button or `Ctrl + ,` (recommended profile, model, context size, GPU layers, search engines, dictation, voice reading: on/off, voice, speed, download and sample…).
- **Listen**: in the input bar, the 🔇 / 🔊 button turns voice reading on or off right in the chat (🔊 = on, 🔇 = off), and the ⏹ button next to it stops the current reading. If the voice is not downloaded yet, turning it on starts the download.
- **Dictate**: click 🎙 and speak. Click again to stop. Turn on **⏎ auto** to send the message as soon as the dictation is transcribed.
- **Attach a document or an image**: click 📎 and pick your files.
- **Web search**: click 🌐 **Web** before sending. DebridAI searches the internet and cites its sources in the answer.
- **Code mode**: open a working folder in the left panel. DebridAI reads, writes and runs commands in that folder, with your approval.
- **Change the model**: select it in the Model card. The old model unloads and the new one loads automatically.

Chats, settings and logs stay in `studio\data\` on your computer. Nothing leaves your machine, except web search requests when you start them and the model or llama-server downloads you ask for.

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
| `DEBRIDAI_STT_MODEL` | `small` | Dictation model (`tiny`, `base`, `small`, `medium`, `large-v3-turbo`, `large-v3`) |
| `DEBRIDAI_STT_LANG` | `fr` | Dictation language (`fr`, `en`, `auto`) |
| `DEBRIDAI_STT_SILENCE` | `2` | Stop dictation after N seconds of silence (`0` = off) |
| `DEBRIDAI_STT_AUTOSEND` | – | `1` to send the message when dictation ends |

## Build from source

With the Python environment ready (`Start_DebridAI.bat` creates it):

```bat
Build_DebridAI_EXE.bat
```

Builds `DebridAI-Portable-<version>.exe` at the project root with PyInstaller (native window, dictation included).

```bat
Build_Installer.bat
```

Builds `dist_installer\DebridAI-Setup-<version>.exe` with [Inno Setup 6](https://jrsoftware.org/isinfo.php).

## Project structure

```text
DebridAI\
  Start_DebridAI.bat          Launcher for the source version (creates the venv, installs, starts)
  Build_DebridAI_EXE.bat      Builds DebridAI-Portable-<version>.exe
  Build_Installer.bat         Builds dist_installer\DebridAI-Setup-<version>.exe
  installer\                  Inno Setup script and pre-install notes (en, fr, es)
  studio\
    server.py                 Local HTTP server, LLM calls, search, agent, downloads, dictation
    desktop.py                Native Windows window (WebView2)
    stt_worker.py             Dictation worker for the source version (faster-whisper)
    ui.html                   Interface (plain HTML/CSS/JS, no framework)
    DebridAI.spec             PyInstaller recipe
    assets\debridai.ico       Icon (debridai.png: 1024 px logo for the README)
    requirements.txt          Python dependencies
    requirements-stt.txt      Dictation dependencies for the source version
    data\                     Chats, settings, logs (ignored by Git)
  models\                     Your .gguf files (ignored by Git, README.md tracked)
  llama-prism\                llama-server binary and DLLs (ignored by Git, README.md tracked)
```

## License

DebridAI is released under the [MIT License](LICENSE).
