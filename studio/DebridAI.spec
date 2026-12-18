# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller : "DebridAI-Portable-<version>.exe" (fenetre native, fichier unique).

Construit par ..\\Build_DebridAI_EXE.bat. L'exe se place a la racine du
projet (a cote des .gguf) ; il reutilise studio\\data pour les conversations.
L'installateur le renomme en DebridAI.exe dans le dossier d'installation.
"""

import re
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

# Numero de version lu dans server.py (APP_VERSION), pour le nom du fichier.
APP_VERSION = re.search(r'^APP_VERSION = "([^"]+)"',
                        (Path(SPECPATH) / "server.py").read_text(encoding="utf-8"),
                        re.M).group(1)

datas = [("ui.html", "."), ("assets/debridai.ico", "assets"), ("stt_worker.py", "."),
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

# La dictee (faster-whisper) reste reservee a la version .bat : l'embarquer
# ajouterait plusieurs centaines de Mo au .exe.
excludes = [
    "faster_whisper", "ctranslate2", "onnxruntime", "torch", "torchaudio",
    "torchvision", "numpy", "tokenizers", "transformers", "huggingface_hub",
    "av", "scipy", "pandas", "matplotlib", "PyQt5", "PyQt6", "PySide2",
    "PySide6", "gtk", "cefpython3", "IPython", "pytest",
]

a = Analysis(
    ["desktop.py"],
    pathex=[],
    binaries=[],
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
