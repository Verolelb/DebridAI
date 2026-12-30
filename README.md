<p align="center">
  <img src="studio/assets/debridai.png" alt="DebridAI logo" width="128" height="128">
</p>

# DebridAI

**A local chat, coding and voice studio for Windows. Free, open, and unfiltered.** DebridAI runs GGUF large language models (LLMs) directly on your machine with [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`). No account, no cloud, no filter: you pick the model and it answers.

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/Y1S32DARR7)

If DebridAI is useful to you, you can support me on Ko-fi. Thank you!

## Screenshots

Chat, with the model card, Stop all / Unload all, the stop-on-silence controls and the backups in the left panel:

![Chat tab](docs/screens/chat.png)

Code tab: open a folder in the left panel, ask for a change, approve each command:

![Code tab](docs/screens/code.png)

Discussion tab: talk to the model, hear the answers, and keep what it remembers in the Memory panel:

![Discussion tab](docs/screens/discussion.png)

TTS Studio tab: Pocket TTS speech studio:

![TTS Studio tab](docs/screens/tts-studio.png)

## Features

- **Chat** with any GGUF model loaded locally. Pick the model in the **Model** card of the left panel: the old one unloads and the new one loads automatically. The card stays visible whatever the tab.
- **Four tabs**, in this order: **Chat**, **Code**, **Discussion** (voice conversation) and **TTS Studio**.
- **Coding agent**: open a working folder in the left panel. DebridAI can read and change files, and run commands in that folder (each command asks for your approval). The agent cannot repeat the same action twice in one turn (same command, file, page or search): it uses what it already has and ends with its answer as soon as the task is done.
- **Web search** with cited sources: Google, Bing, DuckDuckGo, Yahoo, plus your own custom engines. The 🌐 **Web** button works in both Chat and Code: in Code, the agent can search the web and read pages by itself, with the same sources cited.
- **Attachments**: text, code, PDF, DOCX, and images (with a vision model and its `mmproj` file).
- **Left panel controls**:
  - **Model**: choose the LLM used by Chat, Code and Discussion.
  - **Stop all**: stops everything running at once (model loading, answer, reading, dictation, generation, TTS Studio).
  - **Unload all**: unloads every model (chat, voice, dictation) and frees RAM and VRAM.
  - **Stop on silence**: the dropdown sets how many seconds without speech end the dictation by itself (Off, 1 to 10 s).
  - **Silence threshold**: a slider from -60 to -10 dB (default -34 dB). Below this level, sound counts as silence for the stop-on-silence rule. The value is saved in the settings.
  - **Microphone level meter**: a horizontal bar that stays green below -18 dB, turns orange from -18 to -8 dB and red above -8 dB. It shows the current level in dB and a white mark on the bar shows the silence threshold. It moves while you dictate and during a voice conversation.
  - **Working folder**, **Load / Reload / Unload model**, **Download a model**, and the voice controls.
- **Local dictation** included in the app (Parakeet TDT 0.6B v3, int8, CPU, 25 languages). Settings also offer Canary-Qwen-2.5B (English, GPU). Dictate with the 🎙 button; the `⏎ auto` button sends the message as soon as the dictation is ready.
- **Spoken answers (optional)**: DebridAI reads its answers out loud with **Pocket TTS** (CPU or GPU, about 1.6 GB for 6 language packs; cloning from a reference audio). A mute button stops the reading, and a pronunciation list fixes tech words (React, useEffect, Next.js, kubectl, Postgres…). Markdown and code blocks are not read.
- **Discussion tab (voice conversation)**: talk to the model with your microphone; the turn ends after silence, the model answers, and you hear it with the chosen voice engine. The answer is read once. You can interrupt while it writes or reads: your new words are recorded. If nothing is said for two seconds after an accidental cut, the answer resumes. The microphone threshold follows the background noise, and the sound analysis keeps only the speech band (250–3400 Hz) to ignore rumble and low noise. A clear phrase ends the turn after about 1.3 s of silence (2 s if you pause inside the phrase). You pick the ears (dictation model), the brain (chat model), the voice (Pocket TTS) and the microphone sensitivity. The level meter in the left panel shows your voice. The **Memory** panel on the right keeps durable facts about you (name, work, tastes, projects…) and a short summary of recent voice talks, so the model remembers them from one conversation to the next. It updates by itself after each exchange, and you can add, remove or clear facts. Say « retiens que… » or « oublie que… » (in French) to change it by voice. Everything stays in `studio\data\voice_memory.json`. The conversation itself is saved as a chat: when you come back to the Discussion tab (after closing the app, an update or a new installation), your last voice conversation is shown again and the next voice message continues it. **Clear** starts a new conversation. You can also type your message in the bar at the bottom of the conversation (Enter sends, Shift+Enter adds a line), with or without the microphone. To change one of your messages (spoken or typed), click ✎, edit the text and click **Send again**: the conversation continues from that message and the next answer is read aloud if the voice is on.
- **TTS Studio tab (optional)**: a dedicated speech studio, separate from the chat, with **Pocket TTS** (CPU or GPU, about 1.6 GB for the 6 language packs: English, French, Spanish, German, Italian, Portuguese): a default reference voice is included, and you can clone your own voice from a reference audio. Files go in `models\tts\pocket` and `models\tts\llama-tts`. PersonaPlex and Qwen3-TTS are no longer included.
- **Phone access on Wi-Fi (optional)**: in Settings > Phone (Wi-Fi), turn on "Allow my phone". The page shows the address to open on the phone (for example `http://192.168.1.20:9950`) and a 6-digit access code to type once. The server accepts the phone only on the local network and only with that code.
- **One-click first launch**: pick your language (English, French, Spanish, Chinese), then one guided screen detects your PC and shows three steps: **llama-server** for your graphics card, a **recommended uncensored model** that fits your memory, and (optional) the **voice**. Click **Install everything and chat**: DebridAI applies the recommended profile, installs llama-server, downloads the model and loads it. With the voice, it also adds **Pocket TTS** (a default reference voice is included) and Parakeet dictation. One progress bar shows the percentage, the speed and the time left; after a network cut, **Resume** continues where it stopped. **Without voice** skips the optional step, and **Choose myself** keeps the manual steps.
- **Recommended profile for your PC**: DebridAI reads your GPU, VRAM, RAM and CPU and proposes settings that fit (context size, GPU layers, dictation model, agent steps, Web sources). One click applies them.
- **One-click llama-server install**: DebridAI detects your graphics card and downloads the right llama.cpp build (CUDA, Vulkan or CPU) from GitHub.
- **Hugging Face model downloader**: paste a repository address, pick a `.gguf` variant (and the `mmproj` file for vision), and DebridAI downloads it with a progress bar and a disk space check. Each download goes into its own subfolder of the models folder.
- **Shared model folders**: in Settings > Other model folders, click **+ Add a folder…** and pick a folder that already contains `.gguf` models (LM Studio, Jan, another DebridAI, a shared folder). Its models appear in the model list next to your own. New downloads still go into the main models folder. Remove a folder with **×**.
- **AI role (system prompt)**: in Settings, give your AI a role, tone or personality. Choose *Add to the role* (the built-in rules stay) or *Replace the role* (your text becomes the whole system prompt). Four ready-to-use examples, a Clear button and a Back to default profile button. In Code mode, your text only sets the tone of the final answer.
- **PDF export** of conversations.
- **Interface in 4 languages**: English (default), French, Spanish, and Chinese. Use the language selector in the top bar.
- **Dark interface**, in a native Windows window (WebView2) or in your browser.
- **Built-in update check**: the app tells you when a new version is out and can install it for you.

## Requirements

- **Windows 10 or 11**.
- An **NVIDIA GPU with CUDA** is strongly recommended: it is needed for the GPU dictation model (Canary-Qwen-2.5B), fast llama-server and fast Pocket TTS. AMD, Intel and CPU-only setups work for chat, coding, dictation (Parakeet) and spoken answers (Pocket TTS on the CPU).
- One or more **GGUF** models (censored or uncensored, your choice). DebridAI can download them from Hugging Face for you.
- **`llama-server.exe`** and its DLL files. The app installs them for you on first launch.
- [Python 3.10 or newer](https://www.python.org/downloads/) in your `PATH` — only for the source version (`Start_DebridAI.bat`). The installer and the portable exe do not need Python.

## Installation

### Option 1 — Windows installer (recommended)

1. Download **`DebridAI-Setup-<version>.exe`** from the [Releases page](https://github.com/Verolelb/DebridAI/releases/latest).
2. Run it. The wizard installs DebridAI as `DebridAI.exe` in your user folder (`%LOCALAPPDATA%\Programs\DebridAI`), with no administrator rights. It creates the `models\` and `llama-prism\` folders, Start menu shortcuts and an optional desktop shortcut.
3. Start **DebridAI** from the Start menu.
4. On first launch, follow the guide:
   - choose your language;
   - on the guided screen, click **Install everything and chat**: DebridAI installs llama-server, downloads and loads the recommended uncensored model, and adds the voice (Pocket TTS with a built-in reference voice, plus Parakeet dictation).
   - If you prefer to choose yourself, click **Choose myself**: the welcome guide, the recommended profile, the manual llama-server install and the **Download a model** panel stay available.

### Option 2 — Portable executable

Download **`DebridAI-Portable-<version>.exe`** from the [Releases page](https://github.com/Verolelb/DebridAI/releases/latest) and put it in any folder. On first launch, a panel asks where to store **llama-server (prism)** and your **models**: keep the folders next to the exe or pick other folders with **Browse…**. The choice is saved in `DebridAI-Portable.json` next to the exe. Chats stay in `studio\data\`. No installation, no administrator rights.

### Option 3 — From source

1. **Get the project**:

   ```bat
   git clone https://github.com/Verolelb/DebridAI.git
   cd DebridAI
   ```

2. **Start the app**: double-click **`Start_DebridAI.bat`**.
   The script creates the Python environment (`studio\.venv`), installs the dependencies on first run, starts the server at `http://127.0.0.1:9950`, and opens your browser.

## Models

DebridAI can run **any GGUF model** that your `llama-server` build supports. Put the `.gguf` file in `models\` and select it in the Model card of the left panel, or download it from Hugging Face inside the app.

- **Google Gemma** (Gemma 2, Gemma 3, Gemma 4): yes, as GGUF. For image input, put the matching `mmproj` file next to the model.
- **Qwen**: Qwen 2.5, Qwen 3 and similar models work with `llama-prism\`. Models with the `qwen4exp` architecture (Qwen 4) use a separate binary in `llama-qwen4\`.
- **New architectures (automatic fallback)**: when `llama-prism` does not know a model (unknown architecture, tokenizer or vision file, like Muse Glimmer / Muse Spark), DebridAI downloads or updates the official `llama.cpp` build into `llama-muse\`, retries with it and remembers that architecture in `studio\data\engine_map.json`, so the next loads go straight to the right engine. Put the matching `mmproj` file next to the model for images.
- **Other families**: Llama, Mistral, DeepSeek, Phi, GLM and others, as long as your `llama-server` build supports their architecture.
- **Vision**: if a `*mmproj*.gguf` file sits next to the model, DebridAI passes it automatically.
- **Formats**: GGUF only.
- **Multi-part models**: supported (`...-00001-of-00002.gguf`). The downloader groups the parts for you.
- **External server**: set `DEBRIDAI_LLM_URL` to use an LLM server that is already running instead of starting one.

### Voice and speech models

| Engine | Where | Size | Notes |
| --- | --- | --- | --- |
| Pocket TTS | `models\tts\pocket` + `models\tts\llama-tts` | about 1.6 GB | Only voice engine. CPU or GPU. 6 language packs (en, fr, es, de, it, pt). A default reference voice is included; you can clone your own voice from a reference audio |

Dictation models (Settings and Discussion tab): Parakeet TDT 0.6B v3 (int8, CPU, default) and Canary-Qwen-2.5B (English, GPU).

## Using DebridAI

- **New chat**: `Ctrl + K`.
- **Settings**: the ⚙ button or `Ctrl + ,` (recommended profile, model, context size, GPU layers, search engines, dictation, voice reading: engine, voice, speed, downloads…).
- **Change the LLM**: select it in the **Model** card at the top of the left panel. The old model unloads and the new one loads automatically.
- **Change the tab**: Chat, Code, Discussion or TTS Studio in the top bar.
- **Listen**: in the input bar, the 🔇 / 🔊 button turns voice reading on or off (🔊 = on, 🔇 = off), and the ⏹ button stops the current reading. If the voice model is not downloaded yet, turning it on starts the download. The engine is chosen in the left panel (**Voice model**) or in Settings.
- **Dictate**: click 🎙 and speak. Click again to stop. Turn on **⏎ auto** to send the message as soon as the dictation is transcribed. The dictation stops by itself after the delay set in **Stop on silence**; the **Silence threshold** slider and the level meter sit just below it.
- **Attach a document or an image**: click 📎 and pick your files.
- **Web search**: click 🌐 **Web** before sending.
- **Code mode**: open a working folder in the left panel, tick **Allow commands** for the agent to run commands (each one asks for approval).
- **Discussion**: click **Start conversation**. Speak normally; the silence settings end your turn and send the message. The answer is written and read once. **Stop reading** stops the voice.
- **TTS Studio**: pick an engine, type the text, choose the language and voice (or a reference audio for cloning), set the options and click **Generate**. Each engine shows its own setup buttons (install the engine, download the models) and a progress bar.
- **Stop everything**: the **■ Stop all** button in the left panel stops model loading, answers, reading, dictation, generation and TTS Studio in one click.
- **Unload everything**: the **⏏ Unload all** button right below unloads the chat model, the voice engines and the dictation engines in one click, to free RAM and VRAM.

Chats, settings and logs stay in `studio\data\` on your computer. Nothing leaves your machine, except web search requests when you start them and the model or engine downloads you ask for.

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
| `DEBRIDAI_VRAM_RESERVE` | `0` | VRAM kept free for other programs, in GB (for example `1` or `1.5`); `0` = off |
| `DEBRIDAI_NO_AUTOLOAD` | – | `1` to skip loading a model at startup |
| `DEBRIDAI_NO_BROWSER` | – | `1` to skip opening the browser |
| `DEBRIDAI_REASONING_EFFORT` | `medium` | Reasoning effort (`low`, `medium`, `high`) |
| `DEBRIDAI_QWEN4_NCMOE` | `28` | MoE layers kept on the CPU for Qwen4 models |
| `DEBRIDAI_STT_MODEL` | `small` | Dictation model for the source version (`tiny`, `base`, `small`, `medium`, `large-v3-turbo`, `large-v3`) |
| `DEBRIDAI_STT_LANG` | `fr` | Dictation language (`fr`, `en`, `auto`) |
| `DEBRIDAI_STT_SILENCE` | `2` | Stop dictation after N seconds of silence (`0` = off) |
| `DEBRIDAI_STT_SILENCE_DB` | `-34` | Silence threshold in decibels (-60 to -10) |
| `DEBRIDAI_STT_AUTOSEND` | – | `1` to send the message when dictation ends |

Settings saved from the interface (model, silence delay and threshold, voice engine, language, role…) are stored in `studio\data\` and take precedence over these defaults.

### Backups

Conversations (Chat, Code and Discussion), voice memory, settings and the open folder go to a dated ZIP file in `Documents\DebridAI-Backups`. One automatic backup is made per day (checked at startup and every 30 minutes); the last 10 are kept. In the left sidebar, **Backups**: **Save now** makes one at once, **Folder** opens the backup folder, and **Restore** puts the chats and voice memory of a chosen backup back (settings do not change).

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

When you release a new version, raise `APP_VERSION` in `studio\server.py` and `MyAppVersion` in `installer\DebridAI.iss`.

## Project structure

```text
DebridAI\
  Start_DebridAI.bat          Launcher for the source version (creates the venv, installs, starts)
  Build_DebridAI_EXE.bat      Builds DebridAI-Portable-<version>.exe
  Build_Installer.bat         Builds dist_installer\DebridAI-Setup-<version>.exe
  installer\                  Inno Setup script and pre-install notes (en, fr, es)
  docs\screens\               Screenshots used in this README
  studio\
    server.py                 Local HTTP server, LLM calls, search, agent, downloads, dictation, TTS
    desktop.py                Native Windows window (WebView2)
    ui.html                   Interface (plain HTML/CSS/JS, no framework)
    canary_worker.py          Canary-Qwen dictation worker (GPU)
    DebridAI.spec             PyInstaller recipe
    assets\debridai.ico       Icon (debridai.png: 1024 px logo for the README)
    requirements.txt          Python dependencies
    requirements-stt.txt      Dictation dependencies for the source version
    data\                     Chats, settings, logs (ignored by Git)
  models\                     Your .gguf files and voice models (ignored by Git, README.md tracked)
  llama-prism\                llama-server binary and DLLs (ignored by Git, README.md tracked)
  llama-qwen4\                llama-server binary for Qwen4 models (ignored by Git)
  llama-muse\                 official llama.cpp binary for new architectures (created on demand, ignored by Git)
```

## License

DebridAI is released under the [MIT License](LICENSE).
