# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller : "DebridAI-Portable-<version>.exe" (fenetre native, fichier unique).

Construit par ..\\Build_DebridAI_EXE.bat. L'exe se place a la racine du
projet (a cote des .gguf) ; il reutilise studio\\data pour les conversations.
L'installateur le renomme en DebridAI.exe dans le dossier d'installation.
"""

import re
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files

# Numero de version lu dans server.py (APP_VERSION), pour le nom du fichier.
APP_VERSION = re.search(r'^APP_VERSION = "([^"]+)"',
                        (Path(SPECPATH) / "server.py").read_text(encoding="utf-8"),
                        re.M).group(1)

datas = [("ui.html", "."), ("assets/debridai.ico", "assets"),
         ("qwen_tts_worker.py", "."),
         ("moss_worker.py", "."),
         ("se_worker.py", "."),
         ("mt_worker.py", "."),
         ("plex_worker.py", "."),
         ("canary_worker.py", "."),
         ("nano_worker.py", "."),
         ("diar_worker.py", "."),
         ("../models/README.md", "templates/models"),
         ("../llama-prism/README.md", "templates/llama-prism")]
datas += collect_data_files("webview")
datas += collect_data_files("pythonnet")
datas += collect_data_files("clr_loader")

hiddenimports = [
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
    "clr",
    "pythonnet",
    "clr_loader",
]

# Dictee vocale embarquee (sherpa-onnx + Parakeet TDT 0.6B v3 int8, CPU) : elle
# marche des le premier lancement. Le modele Parakeet lui-meme est telecharge
# depuis Hugging Face au premier usage.
binaries = []
for _pkg in ("sherpa_onnx", "av"):
    _datas, _bins, _hidden = collect_all(_pkg)
    datas += _datas
    binaries += _bins
    hiddenimports += _hidden
hiddenimports += ["sherpa_onnx", "av", "numpy"]

# Lecture vocale embarquee (Kokoro 82M via kokoro-onnx, espeak-ng fourni par
# espeakng-loader). Le modele de voix lui-meme est telecharge dans models\tts.
for _pkg in ("kokoro_onnx", "phonemizer", "espeakng_loader"):
    _datas, _bins, _hidden = collect_all(_pkg)
    datas += _datas
    binaries += _bins
    hiddenimports += _hidden
hiddenimports += ["kokoro_onnx", "phonemizer", "phonemizer.backend.espeak.wrapper",
                  "espeakng_loader", "dlinfo", "joblib", "cloudpickle"]

excludes = [
    "torch", "torchaudio", "torchvision", "transformers",
    "scipy", "pandas", "matplotlib", "PyQt5", "PyQt6", "PySide2",
    "PySide6", "gtk", "cefpython3", "IPython", "pytest",
]

a = Analysis(
    ["desktop.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=f"DebridAI-Portable-{APP_VERSION}",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon="assets/debridai.ico",
)
