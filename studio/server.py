#!/usr/bin/env python3
"""DebridAI - application locale (chat + code) avec modeles GGUF locaux.

Un seul fichier serveur, sans framework : bibliotheque standard + requests/ddgs.
L'application lance elle-meme llama-server sur le modele choisi et le remplace
quand on change de modele dans l'interface.
"""

from __future__ import annotations

import array
import atexit
import base64
import gc
import html as htmllib
import importlib.util
import io
import itertools
import json
import math
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unicodedata
import urllib.parse as up
import urllib.request as urlreq
import wave
import webbrowser
import zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def _project_root(start):
    """Dossier qui contient les .gguf (l'exe peut etre range dans studio\\)."""
    for folder in [start, *list(start.parents)[:3]]:
        if any(folder.glob("*.gguf")):
            return folder
    return start


if FROZEN:
    # DebridAI-Portable.exe : les modeles restent a cote de l'exe, les donnees
    # (conversations, reglages) dans studio\data comme avec le .bat.
    EXE_DIR = Path(sys.executable).resolve().parent
    ROOT = _project_root(EXE_DIR)
    APP_DIR = ROOT / "studio" if (ROOT / "studio").is_dir() else EXE_DIR
else:
    APP_DIR = Path(__file__).resolve().parent
    ROOT = APP_DIR.parent

# Version portable (DebridAI-Portable-<version>.exe) : au premier lancement,
# l'utilisateur choisit ou installer llama-server (prism) et les modeles.
# Le choix est garde dans DebridAI-Portable.json, a cote de l'exe.
EXE_DIR = Path(sys.executable).resolve().parent if FROZEN else APP_DIR
PORTABLE = FROZEN and "portable" in Path(sys.executable).stem.lower()
PORTABLE_CONFIG_FILE = (Path(sys.executable).resolve().parent / "DebridAI-Portable.json") if PORTABLE else None


def _read_portable_config():
    if not PORTABLE:
        return {}
    try:
        data = json.loads(PORTABLE_CONFIG_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_PORTABLE_CFG = _read_portable_config()
PORTABLE_CONFIGURED = bool(not PORTABLE or (_PORTABLE_CFG.get("prism_dir") and _PORTABLE_CFG.get("models_dir")))
DATA = APP_DIR / "data"
CHATS_DIR = DATA / "chats"
EXPORTS_DIR = DATA / "exports"
SETTINGS_FILE = DATA / "settings.json"
UI_FILE = (BUNDLE_DIR / "ui.html") if FROZEN else (APP_DIR / "ui.html")
LLAMA_LOG = DATA / "llama.log"
STUDIO_LOG = DATA / "studio.log"

VERSION = "2026-12-07.14"
APP_VERSION = "1.0.67"
UPDATE_REPO = "Verolelb/DebridAI"
UPDATE_API = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
UPDATE_PAGE = f"https://github.com/{UPDATE_REPO}/releases/latest"
UPDATE_TTL_OK = 300
UPDATE_TTL_ERR = 60
DONATE_URL = "https://paypal.me/NicolasDEROUSSEAUX"
# llama-server (fork PrismML de llama.cpp) : paquets Windows telechargeables
# depuis l'interface pour installer llama-prism\ sans manipulation manuelle.
LLAMA_REPO = "PrismML-Eng/llama.cpp"
LLAMA_TAG = "prism-b12128-d7b2896"
LLAMA_DL = f"https://github.com/{LLAMA_REPO}/releases/download/{LLAMA_TAG}"
LLAMA_BUILD = "llama-prism-b12128-d7b2896"
LLAMA_PACKAGES = {
    "cuda": {
        "label": "NVIDIA CUDA 12.4",
        "file": f"{LLAMA_BUILD}-bin-win-cuda-12.4-x64.zip",
        "size": 355011546,
        "cudart": "cudart-llama-bin-win-cuda-12.4-x64.zip",
        "cudart_size": 391443627,
    },
    "vulkan": {
        "label": "Vulkan (AMD / Intel)",
        "file": f"{LLAMA_BUILD}-bin-win-vulkan-x64.zip",
        "size": 28692091,
    },
    "cpu": {
        "label": "CPU",
        "file": f"{LLAMA_BUILD}-bin-win-cpu-x64.zip",
        "size": 21387846,
    },
}
PORT = int(os.environ.get("DEBRIDAI_PORT", "9950"))
# Le serveur ecoute sur toutes les interfaces ; seuls le PC (127.0.0.1) et, si
# l'utilisateur l'active, les appareils du Wi-Fi avec le code d'acces entrent.
BIND_HOST = os.environ.get("DEBRIDAI_BIND", "0.0.0.0")
_LAN_FILE = DATA / "lan.json"
_LAN_LOCK = threading.Lock()
_LAN = {"enabled": False, "key": ""}


def _lan_load():
    data = {}
    try:
        data = json.loads(_LAN_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    key = str(data.get("key") or "").strip()
    if not (key.isdigit() and len(key) == 6):
        key = ""
    _LAN.update({"enabled": bool(data.get("enabled")), "key": key})


def _lan_save():
    try:
        _LAN_FILE.parent.mkdir(parents=True, exist_ok=True)
        _LAN_FILE.write_text(json.dumps(dict(_LAN), indent=2), encoding="utf-8")
    except Exception as exc:
        log("acces Wi-Fi : sauvegarde impossible " + repr(exc))


def lan_new_key():
    return f"{secrets.randbelow(1000000):06d}"


def lan_private_ips():
    """Adresses IPv4 du PC dans le reseau local (Wi-Fi / Ethernet)."""
    def keep(ip):
        if not ip or ip.startswith(("127.", "169.254.", "0.")):
            return False
        if ip.startswith("172."):
            try:
                return 16 <= int(ip.split(".")[1]) <= 31
            except (ValueError, IndexError):
                return False
        return ip.startswith(("10.", "192.168."))

    ips = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
        finally:
            sock.close()
        if keep(ip):
            ips.append(ip)
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            if keep(ip) and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def lan_snapshot(local=True):
    with _LAN_LOCK:
        data = dict(_LAN)
    return {
        "enabled": data["enabled"],
        "key": data["key"] if (local and data["enabled"]) else "",
        "port": PORT,
        "urls": [f"http://{ip}:{PORT}" for ip in lan_private_ips()] if data["enabled"] else [],
    }


def lan_update(enabled=None, regenerate=False):
    with _LAN_LOCK:
        if enabled is not None:
            _LAN["enabled"] = bool(enabled)
        if _LAN["enabled"] and (not _LAN["key"] or regenerate):
            _LAN["key"] = lan_new_key()
        _lan_save()
    return lan_snapshot(True)


_lan_load()


LLM_PORT = int(os.environ.get("DEBRIDAI_LLM_PORT", "9951"))
# Serveur deja lance (ex. Start_Bonsai_25_27B_Heretic.bat) : on s'y connecte au
# lieu d'en demarrer un autre (utile si la carte graphique est deja occupee).
EXTERNAL_LLM = os.environ.get("DEBRIDAI_LLM_URL") or None
LLM_URL = (EXTERNAL_LLM or f"http://127.0.0.1:{LLM_PORT}").rstrip("/")
NGL = os.environ.get("DEBRIDAI_NGL", "99")

# Build llama.cpp livre avec l'application (dossier autonome). L'ancien
# emplacement a la racine du disque reste accepte s'il existe encore.
BUNDLED_BIN = Path(_PORTABLE_CFG.get("prism_dir") or (ROOT / "llama-prism"))
DEFAULT_BIN = Path(r"C:\llama-prism-b12128-d7b2896-bin-win-cuda-13.3-x64")
# Second binaire, dedie aux modeles Qwen4 (arch qwen4exp : table PLE + MoE).
QWEN4_BIN = ROOT / "llama-qwen4"
SERVER_BAT = ROOT / "Start_Bonsai_25_27B_Heretic.bat"
OPEN_BROWSER = os.environ.get("DEBRIDAI_NO_BROWSER") != "1"
NO_AUTOLOAD = os.environ.get("DEBRIDAI_NO_AUTOLOAD") == "1"
# Passe a True pendant la fermeture : une nouvelle instance ne doit pas s'y connecter.
CLOSING = False

CTX = int(os.environ.get("DEBRIDAI_CTX", "32768"))
MAX_STEPS = 12
MAX_TOOL_CHARS = 2000
MAX_FILE_BYTES = 400_000
MAX_WRITE_CHARS = 60_000
RUN_TIMEOUT = 120
PAGE_CHARS = 6000
MAX_SOURCES = 8

# Dictee : Parakeet TDT 0.6B v3 int8 (sherpa-onnx, CPU, 25 langues) par defaut,
# ou Canary-Qwen-2.5B (CrispASR CUDA, GPU, anglais seulement).
STT_ENGINE = "parakeet-tdt-0.6b-v3-int8"
CANARY_ENGINE = "canary-qwen-2.5b"
DIAR_ENGINE = "moss-transcribe-diarize"
STT_MODEL = STT_ENGINE
STT_REPO = "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
STT_FILES = [("encoder.int8.onnx", 653312901), ("decoder.int8.onnx", 11845274),
             ("joiner.int8.onnx", 6355277), ("tokens.txt", 93939)]
CANARY_REPO = "cstr/canary-qwen-2.5b-GGUF"
CANARY_FILE = "canary-qwen-2.5b-q8_0.gguf"
CANARY_SIZE = 4376615264
STT_LANG = os.environ.get("DEBRIDAI_STT_LANG", "fr")
# Role de l'IA defini par l'utilisateur (prompt systeme). Vide = comportement par defaut.
# Mode "add" : remplace la phrase de role, garde les regles internes.
# Mode "replace" : le texte utilisateur devient tout le message systeme.
SYSTEM_PROMPT = ""
SYSTEM_PROMPT_MODE = "add"
# Arret automatique de la dictee apres N secondes sans parole (0 = desactive).
STT_SILENCE = float(os.environ.get("DEBRIDAI_STT_SILENCE", "2"))
# Envoyer le message automatiquement des que la dictee est transcrite.
STT_AUTOSEND = os.environ.get("DEBRIDAI_STT_AUTOSEND") == "1"
# Lecture vocale des reponses (Kokoro 82M, CPU).
TTS_ENABLED = os.environ.get("DEBRIDAI_TTS_ENABLED") == "1"
TTS_VOICE = os.environ.get("DEBRIDAI_TTS_VOICE", "auto")
TTS_SPEED = float(os.environ.get("DEBRIDAI_TTS_SPEED", "1.0"))
# Moteur de lecture vocale : "kokoro" (CPU), "qwen3" (voix naturelle, GPU NVIDIA)
# ou "magpie" (MagpieTTS Multilingual 357M via NeMo-Speech.cpp, GPU NVIDIA).
TTS_ENGINE = os.environ.get("DEBRIDAI_TTS_ENGINE", "kokoro")
MAGPIE_VOICES = {"aria": "Aria", "jason": "Jason", "john": "John", "leo": "Leo", "sofia": "Sofia"}
# Le GGUF v2607 publie contient l'ancienne table de noms v2602 (John=0, Sofia=1, Aria=2, ...)
# alors que les voix sont dans l'ordre v2607. On envoie donc l'index numerique du checkpoint
# (lu dans son speakers.json) et non le nom, sinon Aria et Sofia sortent avec des voix d'hommes.
MAGPIE_SPEAKER_IDS = {"aria": 0, "jason": 1, "john": 2, "leo": 3, "sofia": 4}
MAGPIE_VOICE = os.environ.get("DEBRIDAI_MAGPIE_VOICE", "auto")
# MOSS-TTS-Nano (onglet Voix) : voix integree et audio de reference pour le clonage.
NANO_VOICE = "Ava"
NANO_REF = ""
NANO_REF_NAME = ""
# Pocket TTS et ZONOS3-Mini (llama.cpp, clonage de voix) : audio de reference et voix.
POCKET_REF = ""
POCKET_REF_NAME = ""
ZONOS_REF = ""
ZONOS_REF_NAME = ""
ZONOS_VOICE = "auto"
MAGPIE_PORT = 9974
QWEN_SIZE = os.environ.get("DEBRIDAI_QWEN_SIZE", "0.6b")
# Voix Qwen3-TTS : "auto" (une voix selon la langue) ou un identifiant de QWEN_VOICE_NAMES.
QWEN_VOICE = os.environ.get("DEBRIDAI_QWEN_VOICE", "auto")
STT_PROMPT = ("Discussion avec un assistant. Mots frequents : DebridAI, llama, modele, "
              "dossier, fichier, dossier de travail, Python, Windows.")
AUDIO_SUFFIX = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/wav": ".wav",
                "audio/x-wav": ".wav", "audio/mp4": ".m4a", "audio/mpeg": ".mp3",
                "audio/flac": ".flac"}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}

ENGINES = {"google": "Google", "bing": "Bing", "duckduckgo": "DuckDuckGo", "yahoo": "Yahoo"}
DEFAULT_ENGINES = ["google", "bing"]
# Moteurs ajoutes par l'utilisateur : {"id": ..., "name": ..., "url" | "backend": ...}.
CUSTOM_ENGINES = []
CUSTOM_MAP = {}
# Backends interroges seulement quand les moteurs choisis ne rendent rien.
FALLBACK_BACKENDS = ("yahoo", "mullvad_google", "mullvad_brave")
EXTRA_LABELS = {"mullvad_google": "Google (Mullvad)", "mullvad_brave": "Brave (Mullvad)"}


def engine_label(engine):
    spec = CUSTOM_MAP.get(engine)
    if spec:
        return spec["name"]
    return ENGINES.get(engine) or EXTRA_LABELS.get(engine) or engine


def engine_choices():
    rows = [{"id": key, "label": label} for key, label in ENGINES.items()]
    rows += [{"id": spec["id"], "label": spec["name"]} for spec in CUSTOM_ENGINES]
    return rows
# Budget de la reponse finale : le raisonnement compte dedans, il faut de la marge.
MAX_ANSWER_TOKENS = 6000
MIN_PAGE_CHARS = 400
MONTHS_FR = ("janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
             "septembre", "octobre", "novembre", "decembre")


def today_fr():
    now = time.localtime()
    return f"{now.tm_mday} {MONTHS_FR[now.tm_mon - 1]} {now.tm_year}"
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".idea",
             "$RECYCLE.BIN", "System Volume Information"}

for folder in (DATA, CHATS_DIR, EXPORTS_DIR):
    folder.mkdir(parents=True, exist_ok=True)


def open_folder(folder):
    """Ouvre un dossier dans l'explorateur de fichiers du systeme."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(folder))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


_UPDATE_LOCK = threading.Lock()
_UPDATE_CACHE = {"at": 0.0, "data": None}


def _version_tuple(text):
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(n) for n in nums[:4]) or (0,)


def check_update(force=False):
    """Verifie la derniere release GitHub. Rapide (timeout court) et mis en
    cache : aucune exception ne remonte, l'interface reste silencieuse."""
    with _UPDATE_LOCK:
        cached = _UPDATE_CACHE["data"]
        age = time.time() - _UPDATE_CACHE["at"]
        if cached and not force:
            if age < (UPDATE_TTL_OK if cached.get("ok") else UPDATE_TTL_ERR):
                return cached
    data = {"ok": False, "current": APP_VERSION, "latest": "",
            "available": False, "url": UPDATE_PAGE, "error": "", "assets": []}
    try:
        resp = requests.get(UPDATE_API, timeout=(2, 4), headers={
            "User-Agent": f"DebridAI/{APP_VERSION}",
            "Accept": "application/vnd.github+json"})
        if resp.status_code == 200:
            rel = resp.json() or {}
            tag = str(rel.get("tag_name") or "").strip()
            url = str(rel.get("html_url") or UPDATE_PAGE)
            if not url.startswith(f"https://github.com/{UPDATE_REPO}/"):
                url = UPDATE_PAGE
            assets = []
            for item in rel.get("assets") or []:
                name = str(item.get("name") or "")
                dl_url = str(item.get("browser_download_url") or "")
                if name and dl_url.startswith(f"https://github.com/{UPDATE_REPO}/"):
                    try:
                        size = int(item.get("size") or 0)
                    except (TypeError, ValueError):
                        size = 0
                    assets.append({"name": name, "url": dl_url, "size": size})
            data["assets"] = assets
            if tag:
                data.update({
                    "ok": True, "latest": tag.lstrip("vV"),
                    "available": _version_tuple(tag) > _version_tuple(APP_VERSION),
                    "url": url})
            else:
                data["error"] = "release sans tag"
        else:
            data["error"] = f"HTTP {resp.status_code}"
    except Exception as exc:
        data["error"] = str(exc) or exc.__class__.__name__
    with _UPDATE_LOCK:
        _UPDATE_CACHE["at"] = time.time()
        _UPDATE_CACHE["data"] = data
    return data


_UPDATE_JOB_LOCK = threading.Lock()
_UPDATE_JOB = {
    "running": False, "stage": "idle", "error": "", "version": "",
    "file": "", "done_bytes": 0, "total_bytes": 0, "started": 0.0,
}


def update_job_snapshot():
    with _UPDATE_JOB_LOCK:
        return dict(_UPDATE_JOB)


def clean_child_env():
    """Environnement sans les variables du lanceur PyInstaller (_MEI*, _PYI*).
    Sans ca, l'installateur lance depuis l'application et la nouvelle version
    qu'il demarre heritent de l'ancien dossier _MEI deja supprime : erreur
    'Failed to load Python DLL ... python311.dll'."""
    env = dict(os.environ)
    for key in list(env):
        upper = key.upper()
        if upper.startswith("_MEI") or upper.startswith("_PYI"):
            env.pop(key, None)
    # Variable publique PyInstaller : force un nouveau processus racine, donc
    # une nouvelle extraction _MEI pour l'application relancee par l'installeur.
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def external_python_env():
    """Environnement pour lancer un Python externe (venv ou runtime Qwen) depuis l'exe.
    Retire aussi le PATH et les variables du lanceur PyInstaller : sinon le Python
    externe (3.12) charge python311.dll du dossier _MEI et echoue avec
    'ImportError: Module use of python311.dll conflicts with this version of Python'."""
    env = clean_child_env()
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
        env.pop(key, None)
    drop = set()
    if getattr(sys, "frozen", False):
        drop.add(os.path.normcase(os.path.abspath(BUNDLE_DIR)))
    for key, value in os.environ.items():
        if key.upper().startswith("_MEI") and value and os.path.isdir(value):
            drop.add(os.path.normcase(os.path.abspath(value)))
    path_key = next((k for k in env if k.upper() == "PATH"), "PATH")
    parts = []
    for entry in (env.get(path_key) or "").split(os.pathsep):
        clean = entry.strip('"')
        if not clean:
            continue
        norm = os.path.normcase(os.path.abspath(clean))
        if any(norm == d or norm.startswith(d + os.sep) for d in drop):
            continue
        parts.append(entry)
    env[path_key] = os.pathsep.join(parts)
    return env


# Fermeture propre de la fenetre (posee par desktop.py) : permet au lanceur
# PyInstaller de supprimer son dossier _MEI au lieu de quitter en force.
EXIT_HOOK = None


def find_update_asset(info):
    """Installateur Windows de la derniere release (DebridAI-Setup-<version>.exe)."""
    latest = str(info.get("latest") or "")
    assets = info.get("assets") or []
    want = f"DebridAI-Setup-{latest}.exe"
    for item in assets:
        if item.get("name") == want:
            return item
    for item in assets:
        if str(item.get("name") or "").startswith("DebridAI-Setup-"):
            return item
    return None


def start_update_install():
    """Prepare la mise a jour automatique : telecharge l'installateur de la
    derniere release, le lance, puis quitte l'application pour qu'il puisse
    remplacer DebridAI.exe. Renvoie (etat, message d'erreur)."""
    info = check_update(force=True)
    if not info.get("ok"):
        return None, "verification impossible : " + (info.get("error") or "reseau")
    if not info.get("available"):
        return None, "aucune mise a jour disponible"
    asset = find_update_asset(info)
    if not asset:
        return None, "installateur introuvable dans la release"
    with _UPDATE_JOB_LOCK:
        if _UPDATE_JOB["running"]:
            return None, "mise a jour deja en cours"
        _UPDATE_JOB.update({
            "running": True, "stage": "download", "error": "",
            "version": info.get("latest") or "", "file": asset["name"],
            "done_bytes": 0, "total_bytes": int(asset.get("size") or 0),
            "started": time.time(),
        })
    threading.Thread(target=_update_worker, args=(asset,), daemon=True,
                     name="update-install").start()
    return update_job_snapshot(), ""


def _update_worker(asset):
    target = Path(tempfile.gettempdir()) / asset["name"]
    try:
        log("mise a jour : telechargement de " + asset["name"])
        with requests.get(asset["url"], stream=True, timeout=(10, 60), headers={
                "User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length") or asset.get("size") or 0)
            if total:
                with _UPDATE_JOB_LOCK:
                    _UPDATE_JOB["total_bytes"] = total
            with open(target, "wb") as handle:
                for chunk in resp.iter_content(262144):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    with _UPDATE_JOB_LOCK:
                        _UPDATE_JOB["done_bytes"] += len(chunk)
        if not target.is_file() or target.stat().st_size < 1_000_000:
            raise RuntimeError("fichier telecharge invalide")
        with _UPDATE_JOB_LOCK:
            _UPDATE_JOB["stage"] = "launch"
        log("mise a jour : lancement de l'installateur")
        try:
            stop_llm()
        except Exception:
            pass
        if os.name == "nt":
            subprocess.Popen([str(target)], env=clean_child_env(), close_fds=True)
        else:
            subprocess.Popen([str(target)], env=clean_child_env())
        with _UPDATE_JOB_LOCK:
            _UPDATE_JOB.update({"running": False, "stage": "launched"})

        def quit_app():
            # L'installateur ferme DebridAI.exe lui-meme ; on quitte juste apres
            # pour liberer le dossier et laisser la place a la nouvelle version.
            time.sleep(2.5)
            try:
                stop_llm()
            except Exception:
                pass
            hook = globals().get("EXIT_HOOK")
            if hook is not None:
                try:
                    hook()
                    return
                except Exception:
                    pass
            os._exit(0)

        threading.Thread(target=quit_app, daemon=True, name="update-quit").start()
        log("mise a jour : l'application va se fermer pour installer la nouvelle version")
    except Exception as exc:
        with _UPDATE_JOB_LOCK:
            _UPDATE_JOB.update({"running": False, "stage": "error",
                                "error": str(exc) or exc.__class__.__name__})
        log("mise a jour : echec " + repr(exc))
        try:
            target.unlink()
        except OSError:
            pass


class _LlamaCancelled(Exception):
    pass


_LLAMA_LOCK = threading.Lock()
_LLAMA_CANCEL = threading.Event()
_LLAMA_STATE = {
    "running": False, "stage": "idle", "package": "", "file": "", "error": "",
    "done_bytes": 0, "total_bytes": 0, "started": 0.0,
}
_GPU_CACHE = {"data": None}


def llama_installed():
    return (BUNDLED_BIN / "llama-server.exe").is_file()


def llama_snapshot():
    with _LLAMA_LOCK:
        data = dict(_LLAMA_STATE)
    data["installed"] = llama_installed()
    return data


def llama_catalog():
    return {
        "installed": llama_installed(),
        "release": LLAMA_TAG,
        "repo": LLAMA_REPO,
        "folder": str(BUNDLED_BIN),
        "packages": [
            {"key": key, "label": info["label"], "file": info["file"],
             "size": info["size"], "cudart_size": info.get("cudart_size", 0)}
            for key, info in LLAMA_PACKAGES.items()
        ],
        "progress": llama_snapshot(),
    }


def detect_gpu():
    """Carte graphique du PC (nom + constructeur) pour proposer le bon paquet."""
    if _GPU_CACHE["data"] is not None:
        return _GPU_CACHE["data"]
    names = []
    if os.name == "nt":
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name) -join \"`n\""],
                capture_output=True, text=True, timeout=10, creationflags=flags)
            names = [line.strip() for line in (out.stdout or "").splitlines() if line.strip()]
        except Exception as exc:
            log("detection carte graphique impossible : " + repr(exc))
    # Les ecrans virtuels (bureau a distance, etc.) ne disent rien de la carte.
    skip = ("virtual", "basic display", "remote", "indirect display", "parsec", "spacedesk")
    real = [name for name in names if not any(word in name.lower() for word in skip)]
    if real:
        names = real
    joined = " ".join(names).upper()
    if "NVIDIA" in joined or "GEFORCE" in joined or "QUADRO" in joined or "RTX" in joined:
        vendor = "nvidia"
    elif "AMD" in joined or "RADEON" in joined:
        vendor = "amd"
    elif "INTEL" in joined:
        vendor = "intel"
    else:
        vendor = ""
    recommended = {"nvidia": "cuda", "amd": "vulkan", "intel": "vulkan"}.get(vendor, "cpu")
    data = {"names": names, "vendor": vendor, "recommended": recommended}
    _GPU_CACHE["data"] = data
    return data


def _llama_extract(archive, dest):
    """Extrait un zip a plat dans dest (les builds Windows n'ont pas de sous-dossier)."""
    dest = Path(dest).resolve()
    with zipfile.ZipFile(archive) as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            name = Path(member.filename.replace("\\", "/")).name
            if not name or name in (".", ".."):
                continue
            target = dest / name
            with zf.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)


def start_llama_install(package):
    """Lance le telechargement + extraction de llama-server en arriere-plan.
    Renvoie l'etat de depart, ou None si le paquet est inconnu."""
    package = str(package or "").strip().lower()
    info = LLAMA_PACKAGES.get(package)
    if not info:
        return None
    with _LLAMA_LOCK:
        if _LLAMA_STATE["running"]:
            return None
        need_cudart = bool(info.get("cudart")) and not any(BUNDLED_BIN.glob("cudart64_*.dll"))
        total = info["size"] + (info.get("cudart_size", 0) if need_cudart else 0)
        _LLAMA_CANCEL.clear()
        _LLAMA_STATE.update({
            "running": True, "stage": "download", "package": package,
            "file": info["file"], "error": "", "done_bytes": 0,
            "total_bytes": total, "started": time.time(),
        })
    threading.Thread(target=_llama_worker, args=(package, need_cudart),
                     daemon=True, name="llama-install").start()
    return llama_snapshot()


def _llama_worker(package, need_cudart):
    info = LLAMA_PACKAGES[package]
    tmpdir = Path(tempfile.mkdtemp(prefix="debridai-llama-"))
    try:
        BUNDLED_BIN.mkdir(parents=True, exist_ok=True)
        names = [info["file"]] + ([info["cudart"]] if need_cudart else [])
        archives = []
        for name in names:
            url = f"{LLAMA_DL}/{name}"
            target = tmpdir / name
            log("llama-server : telechargement de " + name)
            with _LLAMA_LOCK:
                _LLAMA_STATE["file"] = name
            with requests.get(url, stream=True, timeout=(10, 60), headers={
                    "User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(target, "wb") as handle:
                    for chunk in resp.iter_content(262144):
                        if _LLAMA_CANCEL.is_set():
                            raise _LlamaCancelled()
                        if not chunk:
                            continue
                        handle.write(chunk)
                        with _LLAMA_LOCK:
                            _LLAMA_STATE["done_bytes"] += len(chunk)
            archives.append(target)
        with _LLAMA_LOCK:
            _LLAMA_STATE["stage"] = "extract"
        for archive in archives:
            _llama_extract(archive, BUNDLED_BIN)
            try:
                archive.unlink()
            except OSError:
                pass
        with _LLAMA_LOCK:
            _LLAMA_STATE["stage"] = "verify"
        if not llama_installed():
            raise RuntimeError("llama-server.exe absent apres extraction")
        with _LLAMA_LOCK:
            _LLAMA_STATE.update({"running": False, "stage": "done"})
        log("llama-server installe dans " + str(BUNDLED_BIN))
    except _LlamaCancelled:
        with _LLAMA_LOCK:
            _LLAMA_STATE.update({"running": False, "stage": "cancelled"})
        log("llama-server : installation annulee")
    except Exception as exc:
        with _LLAMA_LOCK:
            _LLAMA_STATE.update({"running": False, "stage": "error",
                                 "error": str(exc) or exc.__class__.__name__})
        log("llama-server : echec " + repr(exc))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------- #
# Telechargement de modeles GGUF depuis Hugging Face
# --------------------------------------------------------------------------- #

MODELS_DIR = Path(_PORTABLE_CFG.get("models_dir") or (ROOT / "models"))
HF_TREE_API = "https://huggingface.co/api/models/{repo}/tree/main?recursive=true"
HF_RESOLVE = "https://huggingface.co/{repo}/resolve/main/{path}"
HF_REPO_URL = re.compile(
    r"^(?:https?://)?(?:www\.)?huggingface\.co/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:[/?#].*)?$", re.I)
HF_SPLIT = re.compile(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$", re.I)

_HF_REPOS = {}
_HF_REPOS_LOCK = threading.Lock()
_HF_LOCK = threading.Lock()
_HF_CANCEL = threading.Event()
_HF_STATE = {
    "running": False, "stage": "idle", "error": "", "repo": "", "current": "",
    "done_bytes": 0, "total_bytes": 0, "files": [], "started": 0.0,
}


class _HfCancelled(Exception):
    pass


def parse_hf_repo(text):
    """Accepte une adresse de depot Hugging Face (ou juste auteur/nom)."""
    text = str(text or "").strip()
    if re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", text):
        return text
    match = HF_REPO_URL.match(text)
    if not match:
        return None
    owner, name = match.group(1), match.group(2)
    if owner.lower() in ("datasets", "spaces", "models", "docs", "blog") or name.lower() in (
            "tree", "resolve", "blob", "models"):
        return None
    return f"{owner}/{name}"


def _hf_groups(items):
    """Regroupe les fichiers .gguf par variante (parties -00001-of-0000N)."""
    groups = {}
    for item in items:
        name = item["name"]
        split = HF_SPLIT.match(name)
        key = split.group(1) + ".gguf" if split else name
        order = int(split.group(2)) if split else 0
        group = groups.setdefault(key, {"name": key, "parts": [], "size": 0, "split": False})
        group["parts"].append((order, item))
        group["size"] += item["size"]
        if split:
            group["split"] = True
    result = []
    for group in groups.values():
        group["parts"] = [item for _, item in sorted(group["parts"], key=lambda pair: pair[0])]
        group["size"] = int(group["size"])
        result.append(group)
    result.sort(key=lambda g: g["size"])
    return result


def inspect_hf_repo(text):
    """Liste les .gguf d'un depot Hugging Face (API publique, sans compte).
    Renvoie (donnees, message d'erreur)."""
    repo = parse_hf_repo(text)
    if not repo:
        return None, "adresse Hugging Face invalide (ex. https://huggingface.co/auteur/modele-GGUF)"
    url = HF_TREE_API.format(repo=repo)
    try:
        resp = requests.get(url, timeout=(6, 20), headers={
            "User-Agent": f"DebridAI/{APP_VERSION}", "Accept": "application/json"})
    except Exception as exc:
        return None, "pas de reponse de Hugging Face : " + (str(exc) or exc.__class__.__name__)
    if resp.status_code in (401, 403):
        return None, "depot protege (401) : accepte la licence sur huggingface.co puis reessaie"
    if resp.status_code == 404:
        return None, "depot introuvable (404)"
    if resp.status_code != 200:
        return None, f"HTTP {resp.status_code}"
    try:
        tree = resp.json()
    except Exception:
        return None, "reponse Hugging Face illisible"
    if not isinstance(tree, list):
        return None, "depot vide ou reponse inattendue"
    items = []
    for entry in tree:
        if not isinstance(entry, dict) or entry.get("type") != "file":
            continue
        path = str(entry.get("path") or "").strip()
        if not path.lower().endswith(".gguf"):
            continue
        lfs = entry.get("lfs") if isinstance(entry.get("lfs"), dict) else {}
        try:
            size = int(lfs.get("size") or entry.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        items.append({"path": path, "name": path.rsplit("/", 1)[-1], "size": size})
    # Les fichiers a la racine du depot passent avant les sous-dossiers
    # (lora/, v1/, v2/... : anciennes versions ou adaptateurs, pas des modeles
    # complets). Sans fichier a la racine, on prend tout.
    root_items = [i for i in items if "/" not in i["path"]]
    model_items = [i for i in items if "mmproj" not in i["name"].lower()]
    models = _hf_groups([i for i in model_items if "/" not in i["path"]] or model_items)
    mm_items = [i for i in items if "mmproj" in i["name"].lower()]
    mmproj = _hf_groups([i for i in mm_items if "/" not in i["path"]] or mm_items)
    if not models:
        return None, "aucun fichier .gguf dans ce depot"
    data = {"repo": repo, "models": models, "mmproj": mmproj}
    with _HF_REPOS_LOCK:
        _HF_REPOS[repo.lower()] = data
    return data, ""


def hf_catalog(data):
    """Version publique (sans les URL) du resultat de inspect_hf_repo."""
    def view(group):
        return {"name": group["name"], "size": group["size"],
                "size_h": human_size(group["size"]), "split": group["split"],
                "parts": [part["name"] for part in group["parts"]]}
    return {"repo": data["repo"], "models": [view(g) for g in data["models"]],
            "mmproj": [view(g) for g in data["mmproj"]]}


# Modeles conseilles pour un premier telechargement (depots publics OS-Software).
SUGGESTED_REPOS = [
    {"id": "bonsai", "repo": "OS-Software/Ternary-Bonsai-2.5-27B-Uncensored-Heretic-GGUF"},
    {"id": "qwen4", "repo": "OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF"},
]


def hf_recommend(data, hardware=None):
    """Choisit la variante .gguf qui tient le mieux sur le PC (VRAM et RAM).
    Modele dense : tout sur la carte (poids + ~2 Go pour le contexte).
    Modele MoE (ex. A3B) : experts sur le CPU, la carte ne garde qu'une part."""
    models = data.get("models") or []
    if not models:
        return None
    hw = hardware or detect_hardware()
    vram = float(hw.get("vram_gb") or 0)
    ram = float(hw.get("ram_gb") or 0)
    repo = (data.get("repo") or "").lower()
    is_moe = "a3b" in repo or "qwen4" in repo or "moe" in repo
    gb = 1024 ** 3
    # Les fichiers "mtp" (multi-token prediction) sont experimentaux : on prefere
    # les variantes normales quand il y en a.
    plain = [m for m in models if "mtp" not in m["name"].lower()]
    candidates = plain or models

    def fits(model):
        size = model["size"] / gb
        if not size:
            return False
        if is_moe:
            if vram <= 0:
                return size * 1.10 + 4.0 <= ram
            return size * 0.40 + 2.0 <= vram and size * 1.10 + 4.0 <= ram
        if vram > 0:
            return size + 2.0 <= vram
        return size + 2.0 <= ram * 0.6

    fitting = [m for m in candidates if fits(m)]
    if fitting:
        pick = max(fitting, key=lambda m: m["size"])
        return {"model": pick["name"], "size": pick["size"], "fits": True, "moe": is_moe}
    pick = min(candidates, key=lambda m: m["size"])
    return {"model": pick["name"], "size": pick["size"], "fits": False, "moe": is_moe}


def suggested_models():
    """Depots conseilles + variante adaptee au PC de l'utilisateur."""
    hardware = detect_hardware()
    items = []
    for spec in SUGGESTED_REPOS:
        data, error = inspect_hf_repo(spec["repo"])
        if error or not data:
            continue
        view = hf_catalog(data)
        rec = hf_recommend(data, hardware)
        pick = next((m for m in view["models"] if rec and m["name"] == rec["model"]), None)
        items.append({"id": spec["id"], "repo": spec["repo"],
                      "url": f"https://huggingface.co/{spec['repo']}",
                      "mmproj": bool(view["mmproj"]), "recommend": rec,
                      "size": pick["size"] if pick else 0,
                      "size_h": pick["size_h"] if pick else "",
                      "variants": len(view["models"])})
    return {"hardware": hardware, "items": items}


def hf_snapshot():
    with _HF_LOCK:
        data = dict(_HF_STATE)
        data["files"] = [dict(item) for item in _HF_STATE["files"]]
    return data


def hf_model_folder(repo):
    """Nom du sous-dossier de models\ pour un depot : un modele par dossier,
    avec son mmproj, pour que deux modeles ne melangent jamais leurs fichiers."""
    name = str(repo or "").strip().rstrip("/").split("/")[-1]
    name = re.sub(r"-GGUF$", "", name, flags=re.I)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return (name[:80].rstrip(" .") or "model")


def start_hf_download(repo_text, model_id, mmproj_id=""):
    """Telecharge une variante GGUF (+ son mmproj si fourni) dans
    models\<depot>\ (un sous-dossier par modele).
    Renvoie (etat, message d'erreur)."""
    data, error = inspect_hf_repo(repo_text)
    if error:
        return None, error
    repo = data["repo"]
    model = next((g for g in data["models"] if g["name"] == model_id), None)
    if model is None:
        return None, "variante de modele introuvable dans ce depot"
    parts = list(model["parts"])
    if mmproj_id:
        mm = next((g for g in data["mmproj"] if g["name"] == mmproj_id), None)
        if mm is None:
            return None, "fichier mmproj introuvable dans ce depot"
        parts += list(mm["parts"])
    folder = hf_model_folder(repo)
    dest = MODELS_DIR / folder
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return None, "dossier models inaccessible : " + str(exc)
    total = int(sum(part["size"] for part in parts))
    try:
        free = shutil.disk_usage(str(MODELS_DIR)).free
    except OSError:
        free = None
    if free is not None and total and free < total * 1.03 + 200 * 1024 * 1024:
        return None, (f"espace disque insuffisant : il faut {human_size(int(total * 1.03))}, "
                      f"libre {human_size(free)}")
    with _HF_LOCK:
        if _HF_STATE["running"]:
            return None, "un telechargement est deja en cours"
        _HF_CANCEL.clear()
        files = [{"path": part["path"], "name": part["name"], "size": part["size"],
                  "state": "wait"} for part in parts]
        _HF_STATE.update({"running": True, "stage": "download", "error": "", "repo": repo,
                          "current": "", "folder": folder, "done_bytes": 0,
                          "total_bytes": total, "files": files, "started": time.time()})
    threading.Thread(target=_hf_worker, args=(repo, folder, list(files)), daemon=True,
                     name="hf-download").start()
    return hf_snapshot(), ""


def _hf_worker(repo, folder, files):
    dest = MODELS_DIR / folder
    try:
        dest.mkdir(parents=True, exist_ok=True)
        for index, item in enumerate(files):
            name = Path(item["path"]).name
            target = dest / name
            with _HF_LOCK:
                _HF_STATE["current"] = name
                _HF_STATE["files"][index]["state"] = "download"
            if target.is_file() and item["size"] and target.stat().st_size == item["size"]:
                with _HF_LOCK:
                    _HF_STATE["files"][index]["state"] = "done"
                    _HF_STATE["done_bytes"] += item["size"]
                continue
            part = target.with_name(target.name + ".part")
            url = HF_RESOLVE.format(repo=repo, path=up.quote(item["path"]))
            log("modele : telechargement de " + name)
            try:
                with requests.get(url, stream=True, timeout=(15, 90), headers={
                        "User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                    if resp.status_code in (401, 403):
                        raise RuntimeError("depot protege (401) : accepte la licence sur huggingface.co")
                    resp.raise_for_status()
                    with open(part, "wb") as handle:
                        for chunk in resp.iter_content(1024 * 1024):
                            if _HF_CANCEL.is_set():
                                raise _HfCancelled()
                            if not chunk:
                                continue
                            handle.write(chunk)
                            with _HF_LOCK:
                                _HF_STATE["done_bytes"] += len(chunk)
                size = part.stat().st_size
                if item["size"] and size != item["size"]:
                    raise RuntimeError(f"taille differente ({human_size(size)} au lieu de "
                                       f"{human_size(item['size'])})")
                part.replace(target)
            except Exception:
                try:
                    part.unlink()
                except OSError:
                    pass
                raise
            with _HF_LOCK:
                _HF_STATE["files"][index]["state"] = "done"
                if not item["size"]:
                    _HF_STATE["done_bytes"] += target.stat().st_size if target.is_file() else 0
        with _HF_LOCK:
            _HF_STATE.update({"running": False, "stage": "done", "current": ""})
        log("modele : telechargement termine (" + repo + ")")
    except _HfCancelled:
        for item in files:
            try:
                (dest / (Path(item["path"]).name + ".part")).unlink()
            except OSError:
                pass
        with _HF_LOCK:
            _HF_STATE.update({"running": False, "stage": "cancelled", "current": ""})
        log("modele : telechargement annule")
    except Exception as exc:
        with _HF_LOCK:
            _HF_STATE.update({"running": False, "stage": "error", "current": "",
                              "error": str(exc) or exc.__class__.__name__})
        log("modele : echec " + repr(exc))


def ensure_portable_folders():
    """Version portable/exe : cree models\ et llama-prism\ avec leur README
    (les memes dossiers et guides que l'installateur). En portable, attend que
    l'utilisateur ait choisi ses dossiers au premier lancement."""
    if not FROZEN:
        return
    if PORTABLE and not PORTABLE_CONFIGURED:
        return
    for name, folder in (("models", MODELS_DIR), ("llama-prism", BUNDLED_BIN)):
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        source = BUNDLE_DIR / "templates" / name / "README.md"
        try:
            if source.is_file():
                (folder / "README.md").write_text(
                    source.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError:
            pass


def portable_payload():
    return {"portable": PORTABLE, "configured": PORTABLE_CONFIGURED,
            "prism_dir": str(BUNDLED_BIN), "models_dir": str(MODELS_DIR),
            "default_prism": str(ROOT / "llama-prism"),
            "default_models": str(ROOT / "models"),
            "exe_dir": str(EXE_DIR) if FROZEN else str(ROOT)}


def set_portable_dirs(prism_dir, models_dir):
    """Enregistre les dossiers choisis pour la version portable et les applique."""
    global BUNDLED_BIN, MODELS_DIR, PORTABLE_CONFIGURED, _PORTABLE_CFG
    if not PORTABLE:
        return {"ok": False, "error": "reserve a la version portable"}
    raw_prism = str(prism_dir or "").strip().strip('"').strip("'")
    raw_models = str(models_dir or "").strip().strip('"').strip("'")
    if not raw_prism or not raw_models:
        return {"ok": False, "error": "choisis les deux dossiers"}
    try:
        prism = Path(os.path.expandvars(raw_prism)).expanduser().resolve()
        models = Path(os.path.expandvars(raw_models)).expanduser().resolve()
    except OSError as exc:
        return {"ok": False, "error": f"chemin invalide : {exc}"}
    if prism == models:
        return {"ok": False, "error": "choisis deux dossiers differents"}
    try:
        prism.mkdir(parents=True, exist_ok=True)
        models.mkdir(parents=True, exist_ok=True)
        PORTABLE_CONFIG_FILE.write_text(json.dumps(
            {"prism_dir": str(prism), "models_dir": str(models)}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": f"ecriture impossible : {exc}"}
    BUNDLED_BIN = prism
    MODELS_DIR = models
    _PORTABLE_CFG = {"prism_dir": str(prism), "models_dir": str(models)}
    PORTABLE_CONFIGURED = True
    _GGUF_CACHE.clear()
    ensure_portable_folders()
    log("version portable : prism dans " + str(prism) + ", modeles dans " + str(models))
    return {"ok": True, **portable_payload()}


def browse_folder(start="", title=""):
    """Ouvre le selecteur de dossier Windows (PowerShell) ; renvoie le chemin ou ""."""
    if os.name != "nt":
        return ""
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$owner = New-Object System.Windows.Forms.Form; $owner.TopMost = $true;"
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
        "if ($env:DEBRIDAI_PICK_START) { $d.SelectedPath = $env:DEBRIDAI_PICK_START };"
        "if ($env:DEBRIDAI_PICK_TITLE) { $d.Description = $env:DEBRIDAI_PICK_TITLE };"
        "if ($d.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }")
    env = dict(os.environ)
    env["DEBRIDAI_PICK_START"] = str(start or "")
    env["DEBRIDAI_PICK_TITLE"] = str(title or "")
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script],
                             capture_output=True, text=True, timeout=600, env=env,
                             creationflags=flags)
        lines = [line.strip() for line in (out.stdout or "").splitlines() if line.strip()]
        return lines[-1] if lines else ""
    except Exception as exc:
        log("selecteur de dossier impossible : " + repr(exc))
        return ""

# Journal en memoire pour le terminal de l'interface (3 000 dernieres lignes).
LOG_LINES = deque(maxlen=3000)
LOG_LOCK = threading.Lock()
LOG_SEQ = itertools.count(1)


def log(message):
    stamp = time.strftime("%H:%M:%S")
    line = f"[{stamp}] {message}"
    try:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
    except Exception:
        pass
    try:
        with LOG_LOCK:
            LOG_LINES.append({"seq": next(LOG_SEQ), "time": stamp, "text": str(message)})
    except Exception:
        pass
    # Le .exe n'a pas de console : on garde une trace dans studio\data\studio.log.
    try:
        if STUDIO_LOG.exists() and STUDIO_LOG.stat().st_size > 1_500_000:
            STUDIO_LOG.write_text("", encoding="utf-8")
        with STUDIO_LOG.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# Reglages et conversations
# --------------------------------------------------------------------------- #

_settings_lock = threading.Lock()


def read_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_settings(patch):
    with _settings_lock:
        data = read_settings()
        data.update(patch)
        SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        return data


# Reglages modifiables depuis l'interface (settings.json), avec leurs valeurs
# par defaut (variables d'environnement comprises).
SETTING_DEFAULTS = {
    "ctx": int(os.environ.get("DEBRIDAI_CTX", "32768")),
    "ngl": int(os.environ.get("DEBRIDAI_NGL", "99")),
    "autoload": os.environ.get("DEBRIDAI_NO_AUTOLOAD") != "1",
    "engines": list(DEFAULT_ENGINES),
    "max_sources": 8,
    "page_chars": 6000,
    "max_steps": 12,
    "run_timeout": 120,
    "stt_model": STT_MODEL,
    "stt_lang": STT_LANG,
    "stt_silence": STT_SILENCE,
    "stt_autosend": STT_AUTOSEND,
    "tts_enabled": TTS_ENABLED,
    "tts_engine": TTS_ENGINE,
    "qwen_size": QWEN_SIZE,
    "qwen_voice": QWEN_VOICE,
    "magpie_voice": MAGPIE_VOICE,
    "nano_voice": NANO_VOICE,
    "nano_ref": NANO_REF,
    "nano_ref_name": NANO_REF_NAME,
    "pocket_ref": POCKET_REF,
    "pocket_ref_name": POCKET_REF_NAME,
    "zonos_ref": ZONOS_REF,
    "zonos_ref_name": ZONOS_REF_NAME,
    "zonos_voice": ZONOS_VOICE,
    "tts_voice": TTS_VOICE,
    "tts_speed": TTS_SPEED,
    "system_prompt": "",
    "system_prompt_mode": "add",
    "qwen4_ncmoe": int(os.environ.get("DEBRIDAI_QWEN4_NCMOE", "28")),
    "reasoning_effort": os.environ.get("DEBRIDAI_REASONING_EFFORT", "medium"),
    "custom_engines": [],
    "reddit_client_id": "",
    "reddit_secret": "",
    "reddit_user": "",
    "reddit_password": "",
}
CTX_CHOICES = [8192, 16384, 32768, 49152, 65536, 98304, 131072]
STT_CHOICES = [STT_ENGINE, CANARY_ENGINE, DIAR_ENGINE]
STT_LANG_CHOICES = ["fr", "en", "auto"]


def current_settings():
    values = dict(SETTING_DEFAULTS)
    stored = read_settings()
    for key in SETTING_DEFAULTS:
        if key in stored:
            values[key] = stored[key]
    if values.get("stt_model") not in STT_CHOICES:
        values["stt_model"] = STT_ENGINE
    return values


def _clamp_int(value, minimum, maximum):
    return max(minimum, min(maximum, int(float(value))))


def clean_settings(patch):
    """Valide un patch de reglages ; renvoie (valeurs, erreur)."""
    values = current_settings()
    clean = {}
    try:
        if "ctx" in patch:
            wanted = _clamp_int(patch["ctx"], 4096, 131072)
            clean["ctx"] = min(CTX_CHOICES, key=lambda choice: abs(choice - wanted))
        if "ngl" in patch:
            clean["ngl"] = _clamp_int(patch["ngl"], 0, 999)
        if "autoload" in patch:
            clean["autoload"] = bool(patch["autoload"])
        if "max_sources" in patch:
            clean["max_sources"] = _clamp_int(patch["max_sources"], 1, 12)
        if "page_chars" in patch:
            clean["page_chars"] = _clamp_int(patch["page_chars"], 1000, 20000)
        if "max_steps" in patch:
            clean["max_steps"] = _clamp_int(patch["max_steps"], 1, 30)
        if "run_timeout" in patch:
            clean["run_timeout"] = _clamp_int(patch["run_timeout"], 5, 900)
        if "qwen4_ncmoe" in patch:
            clean["qwen4_ncmoe"] = _clamp_int(patch["qwen4_ncmoe"], 0, 200)
    except (TypeError, ValueError):
        return None, "Valeur numerique invalide."
    if "stt_model" in patch:
        model = str(patch["stt_model"]).strip()
        clean["stt_model"] = model if model in STT_CHOICES else STT_ENGINE
    if "stt_lang" in patch:
        lang = str(patch["stt_lang"]).strip().lower()
        if lang not in STT_LANG_CHOICES:
            return None, "Langue de dictee inconnue."
        clean["stt_lang"] = lang
    if "stt_silence" in patch:
        try:
            seconds = round(float(patch["stt_silence"]) * 2) / 2
        except (TypeError, ValueError):
            return None, "Seuil de silence invalide."
        clean["stt_silence"] = max(0.0, min(10.0, seconds))
    if "stt_autosend" in patch:
        clean["stt_autosend"] = bool(patch["stt_autosend"])
    if "tts_enabled" in patch:
        clean["tts_enabled"] = bool(patch["tts_enabled"])
    if "tts_engine" in patch:
        engine = str(patch["tts_engine"] or "kokoro").strip().lower()
        if engine not in ("kokoro", "qwen3", "magpie", "pocket", "zonos3"):
            return None, "Moteur de voix inconnu."
        clean["tts_engine"] = engine
    if "qwen_size" in patch:
        size = str(patch["qwen_size"] or "0.6b").strip().lower()
        if size not in ("0.6b", "1.7b"):
            return None, "Taille Qwen3-TTS inconnue."
        clean["qwen_size"] = size
    if "qwen_voice" in patch:
        qv = str(patch["qwen_voice"] or "auto").strip().lower()
        if qv != "auto" and qv not in QWEN_VOICE_NAMES:
            return None, "Voix Qwen inconnue."
        clean["qwen_voice"] = qv
    if "tts_voice" in patch:
        voice = str(patch["tts_voice"] or "auto").strip()
        if voice != "auto" and voice not in TTS_VOICES:
            return None, "Voix inconnue."
        clean["tts_voice"] = voice
    if "magpie_voice" in patch:
        mv = str(patch["magpie_voice"] or "auto").strip().lower()
        if mv != "auto" and mv not in MAGPIE_VOICES:
            return None, "Voix Magpie inconnue."
        clean["magpie_voice"] = mv
    if "nano_voice" in patch:
        clean["nano_voice"] = str(patch["nano_voice"] or "Ava").strip()[:40] or "Ava"
    if "nano_ref" in patch:
        clean["nano_ref"] = str(patch["nano_ref"] or "").strip()[:120]
    if "nano_ref_name" in patch:
        clean["nano_ref_name"] = str(patch["nano_ref_name"] or "").strip()[:120]
    for key in ("pocket_ref", "pocket_ref_name", "zonos_ref", "zonos_ref_name"):
        if key in patch:
            clean[key] = str(patch[key] or "").strip()[:120]
    if "zonos_voice" in patch:
        zv = str(patch["zonos_voice"] or "auto").strip()
        if zv != "auto" and zv not in ("Savannah_en-American_F_1", "Ananya_hi_F_1", "Arjun_hi_M_1",
                                       "Chaitanya_te_M_1", "Cillian_en-Irish_M_1", "Gaspard_fr_M_1",
                                       "Ginevra_it_F_1", "Haoran_zh-energetic_M_1", "Imogen_en-British_F_1",
                                       "Jett_en-energetic_M_1", "Leonor_pt_F_1", "Liesel_de_F_1",
                                       "Lorenzo_it_M_1", "Meilin_zh-energetic_F_1", "Minjun_ko_M_1",
                                       "Morgana_en-witch_F_1", "Rodrigo_es_M_1", "Rupert_en-British_M_1",
                                       "Sakura_en-anime_F_1", "Seoyeon_ko_F_1", "Sravya_te_F_1",
                                       "Thaddeus_en-announcervoice_M_1", "Thiago_pt_M_1", "Willow_en-asrm_F_1",
                                       "Wolfgang_de_M_1", "Wyatt_en-American_M_1", "Ximena_es_F_1"):
            return None, "Voix ZONOS3 inconnue."
        clean["zonos_voice"] = zv
    if "tts_speed" in patch:
        try:
            speed = float(patch["tts_speed"])
        except (TypeError, ValueError):
            return None, "Vitesse de lecture invalide."
        clean["tts_speed"] = round(max(0.7, min(1.5, speed)), 2)
    for key in ("reddit_client_id", "reddit_secret", "reddit_user", "reddit_password"):
        if key in patch:
            clean[key] = str(patch[key] or "").strip()[:200]
    if "reasoning_effort" in patch:
        effort = str(patch["reasoning_effort"]).strip().lower()
        if effort not in ("low", "medium", "high"):
            return None, "Effort de raisonnement inconnu."
        clean["reasoning_effort"] = effort
    if "system_prompt" in patch:
        clean["system_prompt"] = str(patch["system_prompt"] or "").strip()[:6000]
    if "system_prompt_mode" in patch:
        prompt_mode = str(patch["system_prompt_mode"] or "add").strip().lower()
        if prompt_mode not in ("add", "replace"):
            return None, "Mode de prompt systeme inconnu."
        clean["system_prompt_mode"] = prompt_mode
    if "custom_engines" in patch:
        raw = patch["custom_engines"] if isinstance(patch["custom_engines"], list) else []
        specs, seen = [], set(ENGINES)
        for item in raw[:8]:
            if not isinstance(item, dict):
                return None, "Moteur personnalise invalide."
            name = clean_text(item.get("name"), 40)
            target = str(item.get("target") or item.get("url") or item.get("backend") or "").strip()
            if not name:
                continue
            ident = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "moteur"
            base, counter = ident, 2
            while ident in seen:
                ident = f"{base}{counter}"
                counter += 1
            seen.add(ident)
            if target.startswith(("http://", "https://")):
                if "{query}" not in target:
                    return None, f"Moteur « {name} » : l'URL doit contenir {{query}}."
                specs.append({"id": ident, "name": name, "url": target})
            elif re.fullmatch(r"[a-z0-9-]{2,24}", target.lower()):
                specs.append({"id": ident, "name": name, "backend": target.lower()})
            else:
                return None, (f"Moteur « {name} » : mets une URL contenant {{query}} "
                              "ou un backend DuckDuckGo (brave, mojeek, yandex…).")
        clean["custom_engines"] = specs
    allowed = set(ENGINES) | {spec["id"] for spec in
                              clean.get("custom_engines", values.get("custom_engines") or [])}
    if "engines" in patch:
        raw = patch["engines"] if isinstance(patch["engines"], list) else []
        engines = [engine for engine in raw if engine in allowed]
        if not engines:
            return None, "Choisis au moins un moteur de recherche."
        clean["engines"] = engines
    if "custom_engines" in clean:
        # Un moteur qu'on vient d'ajouter est actif tout de suite ; un moteur retire
        # disparait de la liste des moteurs interroges.
        previous = {spec["id"] for spec in (values.get("custom_engines") or [])}
        engines = [engine for engine in (clean.get("engines") or values["engines"])
                   if engine in allowed]
        for spec in clean["custom_engines"]:
            if spec["id"] not in previous and spec["id"] not in engines:
                engines.append(spec["id"])
        clean["engines"] = engines
    if "model" in patch:
        name = str(patch["model"])
        if name and not any(model["name"] == name for model in find_models()):
            return None, "Modele introuvable."
        if name:
            clean["model"] = name
    values.update(clean)
    return values, None


def apply_settings(values=None):
    """Reporte les reglages sur les variables utilisees a l'execution."""
    global CTX, NGL, QWEN4_NCMOE, MAX_SOURCES, PAGE_CHARS, MAX_STEPS, RUN_TIMEOUT
    global REASONING_EFFORT, CUSTOM_ENGINES, CUSTOM_MAP
    global REDDIT_CLIENT_ID, REDDIT_SECRET, REDDIT_USER, REDDIT_PASSWORD
    global STT_MODEL, STT_LANG, STT_SILENCE, STT_AUTOSEND, DEFAULT_ENGINES
    global TTS_ENABLED, TTS_VOICE, TTS_SPEED, TTS_ENGINE, QWEN_SIZE, QWEN_VOICE, MAGPIE_VOICE
    global NANO_VOICE, NANO_REF, NANO_REF_NAME
    global POCKET_REF, POCKET_REF_NAME, ZONOS_REF, ZONOS_REF_NAME, ZONOS_VOICE
    global SYSTEM_PROMPT, SYSTEM_PROMPT_MODE
    values = values or current_settings()
    CTX = int(values["ctx"])
    NGL = str(int(values["ngl"]))
    QWEN4_NCMOE = int(values["qwen4_ncmoe"])
    REASONING_EFFORT = str(values["reasoning_effort"])
    CUSTOM_ENGINES = [dict(spec) for spec in (values.get("custom_engines") or [])]
    CUSTOM_MAP = {spec["id"]: spec for spec in CUSTOM_ENGINES}
    REDDIT_CLIENT_ID = str(values.get("reddit_client_id") or "")
    REDDIT_SECRET = str(values.get("reddit_secret") or "")
    REDDIT_USER = str(values.get("reddit_user") or "")
    REDDIT_PASSWORD = str(values.get("reddit_password") or "")
    MAX_SOURCES = int(values["max_sources"])
    PAGE_CHARS = int(values["page_chars"])
    MAX_STEPS = int(values["max_steps"])
    RUN_TIMEOUT = int(values["run_timeout"])
    stt_prev = STT_MODEL
    STT_MODEL = values["stt_model"] if values.get("stt_model") in STT_CHOICES else STT_ENGINE
    if stt_prev == CANARY_ENGINE and STT_MODEL != CANARY_ENGINE and globals().get("canary_worker_stop"):
        # Retour a Parakeet : on libere la memoire graphique de Canary-Qwen.
        canary_worker_stop()
    if stt_prev == DIAR_ENGINE and STT_MODEL != DIAR_ENGINE and globals().get("diar_worker_stop"):
        # Retour a un autre moteur : on libere la memoire graphique de la dictee MOSS.
        diar_worker_stop()
    STT_LANG = values["stt_lang"]
    STT_SILENCE = float(values["stt_silence"])
    STT_AUTOSEND = bool(values["stt_autosend"])
    TTS_ENABLED = bool(values.get("tts_enabled"))
    voice = str(values.get("tts_voice") or "auto")
    known_voices = globals().get("TTS_VOICES") or {}
    TTS_VOICE = voice if voice == "auto" or voice in known_voices else "auto"
    TTS_SPEED = round(max(0.7, min(1.5, float(values.get("tts_speed") or 1.0))), 2)
    prev_engine = TTS_ENGINE
    engine = str(values.get("tts_engine") or "kokoro")
    TTS_ENGINE = engine if engine in ("kokoro", "qwen3", "magpie", "pocket", "zonos3") else "kokoro"
    if prev_engine == "qwen3" and TTS_ENGINE != "qwen3" and globals().get("qwen_worker_stop"):
        # Retour a Kokoro : on libere la memoire graphique du moteur Qwen.
        qwen_worker_stop()
        qw = globals().get("_QWEN")
        if qw is not None:
            qw["manual_off"] = True
            qw["starting"] = False
    if prev_engine == "magpie" and TTS_ENGINE != "magpie" and globals().get("magpie_worker_stop"):
        # On quitte MagpieTTS : on libere sa memoire graphique.
        magpie_worker_stop()
    if prev_engine in ("pocket", "zonos3") and prev_engine != TTS_ENGINE and globals().get("ttsllama_stop"):
        # On quitte Pocket TTS ou ZONOS3-Mini : on libere sa memoire graphique.
        ttsllama_stop(prev_engine)
    if TTS_ENGINE == "pocket" and globals().get("ttsllama_stop"):
        ttsllama_stop("zonos3")
    if TTS_ENGINE == "zonos3" and globals().get("ttsllama_stop"):
        ttsllama_stop("pocket")
    mv = str(values.get("magpie_voice") or "auto").strip().lower()
    MAGPIE_VOICE = mv if mv == "auto" or mv in MAGPIE_VOICES else "auto"
    NANO_VOICE = str(values.get("nano_voice") or "Ava").strip()[:40] or "Ava"
    NANO_REF = str(values.get("nano_ref") or "").strip()[:120]
    NANO_REF_NAME = str(values.get("nano_ref_name") or "").strip()[:120]
    POCKET_REF = str(values.get("pocket_ref") or "").strip()[:120]
    POCKET_REF_NAME = str(values.get("pocket_ref_name") or "").strip()[:120]
    ZONOS_REF = str(values.get("zonos_ref") or "").strip()[:120]
    ZONOS_REF_NAME = str(values.get("zonos_ref_name") or "").strip()[:120]
    ZONOS_VOICE = str(values.get("zonos_voice") or "auto").strip() or "auto"
    size = str(values.get("qwen_size") or "0.6b")
    if size not in ("0.6b", "1.7b"):
        size = "0.6b"
    if size != QWEN_SIZE and globals().get("qwen_worker_stop"):
        qwen_worker_stop()
    QWEN_SIZE = size
    qv = str(values.get("qwen_voice") or "auto").strip().lower()
    QWEN_VOICE = qv if qv in (globals().get("QWEN_VOICE_NAMES") or {}) else "auto"
    SYSTEM_PROMPT = str(values.get("system_prompt") or "").strip()
    SYSTEM_PROMPT_MODE = "replace" if values.get("system_prompt_mode") == "replace" else "add"
    DEFAULT_ENGINES = list(values["engines"])
    return values


# --------------------------------------------------------------------------- #
# Profil conseille selon la VRAM et la RAM
# --------------------------------------------------------------------------- #

PROFILE_FILE = DATA / "profile.json"
_HW_CACHE = {"data": None}

PROFILE_TIERS = [
    {"id": "confort", "min_vram": 24, "min_ram": 32,
     "params": {"ctx": 65536, "ngl": 99, "stt_model": STT_ENGINE,
                "max_steps": 16, "max_sources": 10, "page_chars": 8000,
                "run_timeout": 180}},
    {"id": "equilibre", "min_vram": 12, "min_ram": 16,
     "params": {"ctx": 32768, "ngl": 99, "stt_model": STT_ENGINE,
                "max_steps": 12, "max_sources": 8, "page_chars": 6000,
                "run_timeout": 120}},
    {"id": "moyen", "min_vram": 6, "min_ram": 16,
     "params": {"ctx": 16384, "ngl": 99, "stt_model": STT_ENGINE,
                "max_steps": 10, "max_sources": 6, "page_chars": 4500,
                "run_timeout": 120}},
    {"id": "leger", "min_vram": 3, "min_ram": 0,
     "params": {"ctx": 8192, "ngl": 99, "stt_model": STT_ENGINE,
                "max_steps": 8, "max_sources": 4, "page_chars": 3000,
                "run_timeout": 120}},
]
PROFILE_CPU_TIER = {"id": "cpu", "min_vram": 0, "min_ram": 0,
                    "params": {"ctx": 8192, "ngl": 0, "stt_model": STT_ENGINE,
                               "max_steps": 6, "max_sources": 4, "page_chars": 3000,
                               "run_timeout": 180}}
PROFILE_KEYS = ["ctx", "ngl", "stt_model", "max_steps", "max_sources",
                "page_chars", "run_timeout"]


def _ram_gb():
    """RAM totale du PC, en Go (GlobalMemoryStatusEx, sans sous-processus)."""
    if os.name != "nt":
        return 0.0
    try:
        import ctypes

        class _MemStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        status = _MemStatus()
        status.dwLength = ctypes.sizeof(_MemStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return round(status.ullTotalPhys / (1024 ** 3), 1)
    except Exception as exc:
        log("detection RAM impossible : " + repr(exc))
    return 0.0


def _vram_gb(adapter_names):
    """VRAM de la carte dediee, en Go (registre Windows : qwMemorySize).
    AdapterRAM de Win32_VideoController est plafonne a 4 Go : on lit le registre."""
    if os.name != "nt":
        return 0.0
    skip = ("virtual", "basic display", "remote", "indirect display", "parsec", "spacedesk")
    try:
        import winreg
        base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        best = 0
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            index = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, sub) as key:
                        try:
                            size = int(winreg.QueryValueEx(key, "HardwareInformation.qwMemorySize")[0])
                        except OSError:
                            continue
                        try:
                            desc = str(winreg.QueryValueEx(key, "DriverDesc")[0]).lower()
                        except OSError:
                            desc = ""
                        # Cartes integrees Intel et ecrans virtuels : pas de vraie VRAM dediee.
                        if any(word in desc for word in skip):
                            continue
                        if "intel" in desc and ("graphics" in desc or "uhd" in desc or "iris" in desc):
                            continue
                        if size > best:
                            best = size
                except OSError:
                    continue
        return round(best / (1024 ** 3), 1) if best else 0.0
    except Exception as exc:
        log("detection VRAM impossible : " + repr(exc))
    return 0.0


def _cpu_name():
    if os.name != "nt":
        return ""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name)"],
            capture_output=True, text=True, timeout=10, creationflags=flags)
        return (out.stdout or "").strip().splitlines()[0].strip() if out.stdout else ""
    except Exception:
        return ""


def detect_hardware():
    """GPU, VRAM, RAM et CPU du PC (resultat garde en memoire)."""
    if _HW_CACHE["data"] is not None:
        return _HW_CACHE["data"]
    gpu = detect_gpu()
    names = gpu.get("names") or []
    vendor = gpu.get("vendor") or ""
    vram = _vram_gb(names)
    if vendor == "intel":
        vram = 0.0
    data = {"gpu": names[0] if names else "", "vendor": vendor, "vram_gb": vram,
            "ram_gb": _ram_gb(), "cpu": _cpu_name()}
    _HW_CACHE["data"] = data
    return data


def profile_for(hardware):
    vram = float(hardware.get("vram_gb") or 0)
    ram = float(hardware.get("ram_gb") or 0)
    if vram <= 0:
        tier = PROFILE_CPU_TIER
    else:
        tier = next((t for t in PROFILE_TIERS
                     if vram >= t["min_vram"] and ram >= t["min_ram"]), PROFILE_TIERS[-1])
    return {"id": tier["id"], "params": dict(tier["params"])}


def profile_done():
    try:
        return bool(json.loads(PROFILE_FILE.read_text(encoding="utf-8")).get("done"))
    except Exception:
        return False


def _profile_mark_done(tier_id, applied):
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        PROFILE_FILE.write_text(json.dumps(
            {"done": True, "tier": tier_id, "applied": bool(applied),
             "time": int(time.time())}, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:
        log("ecriture profile.json impossible : " + repr(exc))


def profile_payload():
    hardware = detect_hardware()
    tier = profile_for(hardware)
    values = current_settings()
    return {"hardware": hardware, "tier": tier["id"], "params": tier["params"],
            "current": {key: values[key] for key in PROFILE_KEYS},
            "done": profile_done()}


def profile_apply(apply=True):
    """Applique le profil conseille (ou marque seulement l'etape comme vue)."""
    payload = profile_payload()
    if not apply:
        _profile_mark_done(payload["tier"], False)
        payload["done"] = True
        return {"ok": True, **payload}
    before = current_settings()
    values, error = clean_settings(dict(payload["params"]))
    if error:
        return {"ok": False, "error": error}
    write_settings(values)
    apply_settings(values)
    _profile_mark_done(payload["tier"], True)
    payload = profile_payload()
    restart = before["ctx"] != values["ctx"] or before["ngl"] != values["ngl"]
    return {"ok": True, "values": values, "restart_model": restart,
            "reload_stt": before["stt_model"] != values["stt_model"], **payload}


def should_autoload():
    return not NO_AUTOLOAD and bool(current_settings().get("autoload", True))


apply_settings()


def chat_file(chat_id):
    safe = re.sub(r"[^0-9A-Za-z_-]", "", str(chat_id or ""))[:60]
    return CHATS_DIR / f"{safe}.json"


def load_chat(chat_id):
    path = chat_file(chat_id)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_chat(conv):
    conv["updated"] = time.time()
    chat_file(conv["id"]).write_text(json.dumps(conv, ensure_ascii=False, indent=1),
                                     encoding="utf-8")


def new_chat_id():
    return time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(2).hex()


def list_chats():
    rows = []
    for path in CHATS_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        messages = data.get("messages") or []
        if not messages:
            continue
        rows.append({"id": data.get("id") or path.stem,
                     "title": data.get("title") or "Conversation",
                     "mode": data.get("mode") or "chat",
                     "updated": data.get("updated") or 0,
                     "count": len(messages)})
    rows.sort(key=lambda r: r["updated"], reverse=True)
    return rows[:80]


# --------------------------------------------------------------------------- #
# Export PDF d'une conversation
# --------------------------------------------------------------------------- #

PDF_FONTS = {}


def pdf_fonts():
    """Polices Windows (accents, guillemets) ; repli Helvetica/Courier."""
    if PDF_FONTS:
        return PDF_FONTS
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    PDF_FONTS.update({"body": "Helvetica", "bold": "Helvetica-Bold", "mono": "Courier"})
    fonts_dir = Path(os.environ.get("WINDIR") or r"C:\Windows") / "Fonts"
    wanted = [("SegoeUI", "segoeui.ttf", "body"), ("SegoeUI-Bold", "segoeuib.ttf", "bold"),
              ("Consolas", "consola.ttf", "mono")]
    full = True
    for name, filename, slot in wanted:
        candidate = fonts_dir / filename
        if not candidate.exists():
            full = False
            continue
        try:
            pdfmetrics.registerFont(TTFont(name, str(candidate)))
            PDF_FONTS[slot] = name
        except Exception:
            full = False
    if full:
        addMapping("SegoeUI", 0, 0, "SegoeUI")
        addMapping("SegoeUI", 1, 0, "SegoeUI-Bold")
        addMapping("SegoeUI", 0, 1, "SegoeUI")
        addMapping("SegoeUI", 1, 1, "SegoeUI-Bold")
    return PDF_FONTS


def pdf_styles():
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle

    fonts = pdf_fonts()
    dark = colors.HexColor("#14181a")
    grey = colors.HexColor("#5d6668")
    return {
        "h1": ParagraphStyle("h1", fontName=fonts["bold"], fontSize=17, leading=21,
                             spaceAfter=4, textColor=dark),
        "h2": ParagraphStyle("h2", fontName=fonts["bold"], fontSize=12.5, leading=16,
                             spaceBefore=8, spaceAfter=4, textColor=dark),
        "h3": ParagraphStyle("h3", fontName=fonts["bold"], fontSize=10.6, leading=14,
                             spaceBefore=6, spaceAfter=3, textColor=dark),
        "p": ParagraphStyle("p", fontName=fonts["body"], fontSize=9.8, leading=14.2,
                            spaceAfter=4.5, textColor=dark),
        "li": ParagraphStyle("li", fontName=fonts["body"], fontSize=9.8, leading=14,
                             leftIndent=14, bulletIndent=4, bulletFontName=fonts["body"],
                             spaceAfter=2, textColor=dark),
        "quote": ParagraphStyle("quote", fontName=fonts["body"], fontSize=9.6, leading=13.8,
                                leftIndent=12, textColor=grey),
        "code": ParagraphStyle("code", fontName=fonts["mono"], fontSize=8.2, leading=10.8,
                               backColor=colors.HexColor("#f2f4f3"), borderPadding=5,
                               spaceBefore=2, spaceAfter=6,
                               borderColor=colors.HexColor("#dde3e0"), borderWidth=0.4),
        "who": ParagraphStyle("who", fontName=fonts["bold"], fontSize=8.4, leading=11,
                              textColor=colors.HexColor("#2f6f4f"), spaceBefore=10,
                              spaceAfter=3),
        "meta": ParagraphStyle("meta", fontName=fonts["body"], fontSize=8.6, leading=11.5,
                               textColor=grey),
        "src": ParagraphStyle("src", fontName=fonts["body"], fontSize=8.2, leading=11,
                              leftIndent=10, spaceAfter=1, textColor=grey, wordWrap="CJK"),
        "cell": ParagraphStyle("cell", fontName=fonts["body"], fontSize=8.4, leading=11,
                               textColor=dark),
    }


def md_inline(text):
    """Markdown en ligne -> mini-HTML reportlab (code, gras, italique, liens)."""
    from xml.sax.saxutils import escape

    fonts = pdf_fonts()
    out = escape(str(text or ""))
    out = re.sub(r"`([^`]+)`",
                 lambda m: '<font face="%s" size="8.6">%s</font>' % (fonts["mono"], m.group(1)),
                 out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<i>\1</i>", out)
    out = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
                 r'<link href="\2" color="#2f6f4f">\1</link>', out)
    return out


def md_story(text):
    """Markdown simple -> flowables (titres, listes, code, citations, tableaux)."""
    from reportlab.lib import colors
    from reportlab.platypus import HRFlowable, Paragraph, Spacer, Table, TableStyle, XPreformatted
    from xml.sax.saxutils import escape

    st = pdf_styles()
    story, table_rows, fence, quote = [], [], None, []

    def flush_table():
        if not table_rows:
            return
        if len(table_rows) >= 2:
            width = max(len(row) for row in table_rows)
            data = [[Paragraph(md_inline(cell), st["cell"])
                     for cell in (row + [""] * (width - len(row)))] for row in table_rows]
            grid = Table(data, hAlign="LEFT")
            grid.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d5dbd8")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2ef")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]))
            story.append(grid)
            story.append(Spacer(1, 6))
        else:
            for row in table_rows:
                story.append(Paragraph(md_inline(" | ".join(row)), st["p"]))
        del table_rows[:]

    def flush_quote():
        if not quote:
            return
        body = "<br/>".join(md_inline(line) for line in quote)
        story.append(Paragraph(body, st["quote"]))
        story.append(Spacer(1, 4))
        del quote[:]

    for line in str(text or "").replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if fence:
            if stripped.startswith("```"):
                story.append(XPreformatted(escape("\n".join(fence)), st["code"]))
                del fence[:]
                fence = None
            else:
                fence.append(line.rstrip())
            continue
        if stripped.startswith("```"):
            flush_table()
            flush_quote()
            fence = []
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            flush_quote()
            row = [cell.strip() for cell in stripped.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", cell or "-") for cell in row):
                table_rows.append(row)
            continue
        flush_table()
        if stripped.startswith(">"):
            quote.append(stripped.lstrip(">").strip())
            continue
        flush_quote()
        if not stripped:
            story.append(Spacer(1, 2))
            continue
        match = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if match:
            style = st["h2"] if len(match.group(1)) <= 2 else st["h3"]
            story.append(Paragraph(md_inline(match.group(2)), style))
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            story.append(Spacer(1, 3))
            story.append(HRFlowable(width="100%", color=colors.HexColor("#e2e7e4"),
                                    thickness=0.6))
            story.append(Spacer(1, 5))
            continue
        match = re.match(r"^\s*[-*+]\s+(.*)$", line)
        if match:
            story.append(Paragraph(md_inline(match.group(1)), st["li"], bulletText="•"))
            continue
        match = re.match(r"^\s*(\d+)[.)]\s+(.*)$", line)
        if match:
            story.append(Paragraph(md_inline(match.group(2)), st["li"],
                                   bulletText=match.group(1) + "."))
            continue
        story.append(Paragraph(md_inline(stripped), st["p"]))

    if fence:
        story.append(XPreformatted(escape("\n".join(fence)), st["code"]))
    flush_quote()
    flush_table()
    return story


def pdf_safe_name(title):
    cleaned = re.sub(r"[^0-9A-Za-zÀ-ÿ _'-]", "", str(title or "")).strip()
    return (cleaned or "conversation")[:60]


def conversation_pdf(conv):
    """Ecrit la conversation dans studio\\data\\exports et renvoie le chemin."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer
    from xml.sax.saxutils import escape

    st = pdf_styles()
    fonts = pdf_fonts()
    title = clean_text(conv.get("title") or "Conversation", 90)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    target = EXPORTS_DIR / f"{pdf_safe_name(title)} {time.strftime('%Y-%m-%d %Hh%M')}.pdf"

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont(fonts["body"], 7.6)
        canvas.setFillColor(colors.HexColor("#8b9496"))
        canvas.drawString(20 * mm, 9 * mm, "DebridAI")
        canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, f"page {document.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(target), pagesize=A4, title=title, author="DebridAI",
                            leftMargin=20 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=18 * mm)
    label = str(conv.get("model") or conv.get("label") or "")
    subtitle = "DebridAI" + (" · " + label if label else "") + " · " + today_fr()
    story = [Paragraph(escape(title), st["h1"]), Paragraph(escape(subtitle), st["meta"]),
             Spacer(1, 5),
             HRFlowable(width="100%", color=colors.HexColor("#d8dedb"), thickness=0.8),
             Spacer(1, 8)]

    for message in conv.get("messages") or []:
        content = str(message.get("content") or "")
        if message.get("role") == "user":
            story.append(Paragraph("Vous", st["who"]))
            body = "<br/>".join(md_inline(line) for line in content.split("\n"))
            story.append(Paragraph(body or "(vide)", st["p"]))
            files = [f.get("name") for f in message.get("attachments") or [] if f.get("name")]
            if files:
                story.append(Paragraph("Pièces jointes : " + escape(", ".join(files)), st["meta"]))
            continue
        story.append(Paragraph(escape("DebridAI" + (" · " + label if label else "")), st["who"]))
        story.extend(md_story(content))
        sources = message.get("sources") or []
        if sources:
            story.append(Spacer(1, 3))
            for source in sources:
                url = str(source.get("url") or "")
                tag = "[%s] " % source.get("id") if source.get("id") else ""
                # URL complete visible : le domaine seul ne permet pas de retrouver l'article.
                story.append(Paragraph(
                    escape(tag) + '<link href="%s" color="#2f6f4f">%s</link>'
                    % (escape(url, {'"': "&quot;"}), escape(url)), st["src"]))

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return target


def export_chat_pdf(chat_id):
    conv = load_chat(chat_id)
    if not conv or not conv.get("messages"):
        raise ValueError("conversation introuvable")
    target = conversation_pdf(conv)
    log("export pdf : " + str(target))
    opener = getattr(os, "startfile", None)
    if opener:
        try:
            opener(str(target))
        except Exception:
            pass
    return target


# --------------------------------------------------------------------------- #
# Modeles GGUF
# --------------------------------------------------------------------------- #

def parse_bat_bin():
    """BIN_DIR declare dans le .bat du serveur (lecture seule)."""
    try:
        text = SERVER_BAT.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(r'set\s+"?BIN_DIR=([^"\r\n]+)"?', text, re.I)
    return Path(match.group(1).strip()) if match else None


_BIN_CACHE = {"time": 0.0, "path": None, "root": "", "has": False}


def find_llama_bin():
    env = os.environ.get("DEBRIDAI_LLAMA_BIN")
    if env and Path(env).exists():
        return Path(env)
    candidates = [BUNDLED_BIN / "llama-server.exe", DEFAULT_BIN / "llama-server.exe"]
    bat_bin = parse_bat_bin()
    if bat_bin:
        candidates.append(bat_bin / "llama-server.exe")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    # Recensement recursif de ROOT (tres lent avec les dossiers models) :
    # on ne le fait qu'en dernier recours et on garde le resultat 2 minutes.
    now = time.time()
    if _BIN_CACHE["has"] and _BIN_CACHE["root"] == str(ROOT) and now - _BIN_CACHE["time"] < 120:
        cached = _BIN_CACHE["path"]
        return Path(cached) if cached and Path(cached).is_file() else None
    found = None
    for path in ROOT.glob("**/llama-server.exe"):
        if QWEN4_BIN in path.parents:
            continue
        if path.is_file():
            found = path
            break
    _BIN_CACHE.update({"time": now, "path": str(found) if found else None,
                       "root": str(ROOT), "has": True})
    return found


_GGUF_CACHE = {}
_GGUF_FIXED = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}


def _gguf_str(handle):
    import struct
    raw = handle.read(8)
    if len(raw) < 8:
        return None
    length = struct.unpack("<Q", raw)[0]
    if length > 1_000_000:
        return None
    return handle.read(length).decode("utf-8", "replace")


def _gguf_skip(handle, vtype):
    """Saute une valeur GGUF sans la materialiser (types, tableaux)."""
    import struct
    size = _GGUF_FIXED.get(vtype)
    if size:
        handle.seek(size, 1)
        return True
    if vtype == 8:
        raw = handle.read(8)
        if len(raw) < 8:
            return False
        handle.seek(struct.unpack("<Q", raw)[0], 1)
        return True
    if vtype == 9:
        raw = handle.read(12)
        if len(raw) < 12:
            return False
        elem = struct.unpack("<I", raw[:4])[0]
        count = struct.unpack("<Q", raw[4:])[0]
        fixed = _GGUF_FIXED.get(elem)
        if fixed:
            handle.seek(fixed * count, 1)
            return True
        for _ in range(count):
            if elem == 8:
                raw = handle.read(8)
                if len(raw) < 8:
                    return False
                handle.seek(struct.unpack("<Q", raw)[0], 1)
            elif not _gguf_skip(handle, elem):
                return False
        return True
    return False


def gguf_arch(path):
    """Architecture declaree dans l'en-tete GGUF, sans charger le modele."""
    import struct
    path = Path(path)
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_size, int(stat.st_mtime))
    if key in _GGUF_CACHE:
        return _GGUF_CACHE[key]
    arch = None
    try:
        with open(path, "rb") as handle:
            if handle.read(4) != b"GGUF":
                raise ValueError("pas un GGUF")
            struct.unpack("<I", handle.read(4))[0]
            handle.read(16)  # nombre de tenseurs + nombre de paires cle/valeur
            for _ in range(64):
                name = _gguf_str(handle)
                if not name:
                    break
                vtype = struct.unpack("<I", handle.read(4))[0]
                if name == "general.architecture":
                    arch = _gguf_str(handle) if vtype == 8 else None
                    break
                if not _gguf_skip(handle, vtype):
                    break
    except (OSError, ValueError, struct.error):
        arch = None
    _GGUF_CACHE[key] = arch
    return arch


def server_binary(model):
    """Binaire adapte au modele : llama-qwen4 pour qwen4exp, sinon llama-prism."""
    if model and (model.get("arch") or "") == "qwen4exp":
        candidate = QWEN4_BIN / "llama-server.exe"
        if candidate.is_file():
            return candidate
    return find_llama_bin()


def human_size(size):
    value = float(size)
    for unit in ("o", "Ko", "Mo", "Go"):
        if value < 1024 or unit == "Go":
            return f"{value:.0f} {unit}" if unit == "o" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} Go"


# GGUF en plusieurs fichiers : "...-00001-of-00002.gguf".
SPLIT_PART = re.compile(r"-(\d{5})-of-(\d{5})$", re.I)


def model_label(stem):
    label = re.sub(r"^Ternary-", "", stem)
    label = re.sub(r"^Bonsai-[\d.]+-\d+B-", "", label)
    return label or stem


def find_models():
    """Modeles de chat : tous les .gguf sauf les projecteurs mmproj (vision)."""
    folders = [ROOT, MODELS_DIR]
    extra = os.environ.get("DEBRIDAI_MODELS_DIR")
    if extra:
        folders += [Path(p) for p in extra.split(os.pathsep) if p.strip()]
    files, seen = [], set()
    for folder in folders:
        if not folder.is_dir():
            continue
        for pattern in ("*.gguf", "*.GGUF", "models/*.gguf", "models/*/*.gguf",
                        "*/*.gguf", "*/*/*.gguf"):
            for path in folder.glob(pattern):
                key = str(path.resolve()).lower()
                if key in seen or "mmproj" in path.name.lower():
                    continue
                split = SPLIT_PART.search(path.stem)
                if split and split.group(1) != "00001":
                    # Seule la premiere partie represente le modele : les
                    # suivantes sont chargees automatiquement par llama.cpp.
                    continue
                seen.add(key)
                files.append(path)
    models = []
    for path in sorted(files, key=lambda p: p.stat().st_size, reverse=True):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        stem = path.stem
        split = SPLIT_PART.search(stem)
        if split:
            # Taille affichee : celle de toutes les parties du modele.
            base = stem[:split.start()]
            for part in path.parent.glob(f"{base}-*-of-{split.group(2)}.gguf"):
                if part == path:
                    continue
                try:
                    size += part.stat().st_size
                except OSError:
                    pass
            stem = SPLIT_PART.sub("", stem)
        arch = gguf_arch(path) or ""
        models.append({
            "name": path.name,
            "path": str(path),
            "label": model_label(stem),
            "size": size,
            "size_h": human_size(size),
            "mtp": bool(re.search(r"[-_.]mtp", path.name, re.I)),
            "vision": bool(find_mmproj(path)),
            "arch": arch,
            "engine": "qwen4" if arch == "qwen4exp" else "llama",
        })
    return models


_MMPROJ_STOP = {"mmproj", "f16", "f32", "bf16", "q8", "q4", "q5", "q6", "k", "m", "s", "l",
                "xl", "xxs", "xs", "0", "1", "model", "vision", "projector", "encoder"}


def _name_tokens(text):
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return [word for word in text.split() if word not in _MMPROJ_STOP]


def find_mmproj(model_path):
    """Fichier de vision (mmproj) du modele : meme dossier, et meme nom autant
    que possible. Si aucun candidat ne ressemble au nom du modele, on n'envoie
    rien (un mauvais mmproj empeche llama-server de demarrer)."""
    model_tokens = _name_tokens(model_path.stem)
    candidates = sorted(model_path.parent.glob("*mmproj*.gguf"))
    best, best_score = None, 0
    for candidate in candidates:
        cand_tokens = _name_tokens(candidate.stem)
        score = 0
        for left, right in zip(model_tokens, cand_tokens):
            if left == right:
                score += 1
            else:
                break
        if score > best_score:
            best, best_score = candidate, score
    if best_score >= 2:
        return best
    # Dossier dedie au modele (sous-dossier de models\) : un seul mmproj = le sien.
    if len(candidates) == 1 and model_path.parent.resolve() not in (
            MODELS_DIR.resolve(), ROOT.resolve()):
        return candidates[0]
    return None


def get_model(name=None):
    models = find_models()
    if not models:
        return None
    wanted = name or read_settings().get("model")
    for model in models:
        if model["name"] == wanted:
            return model
    return models[0]


# --------------------------------------------------------------------------- #
# Cycle de vie de llama-server
# --------------------------------------------------------------------------- #

LLM = {"state": "idle", "detail": "", "model": None, "proc": None,
       "started": 0.0, "error": None, "alias": None}
LLM_LOCK = threading.Lock()
START_LOCK = threading.Lock()


def port_open(port, timeout=0.3):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def llm_ready():
    try:
        return requests.get(f"{LLM_URL}/health", timeout=2).status_code == 200
    except Exception:
        return False


def llm_model_ids():
    try:
        data = requests.get(f"{LLM_URL}/v1/models", timeout=3).json()
        return [m.get("id") for m in (data.get("data") or []) if m.get("id")]
    except Exception:
        return []


def llm_state():
    with LLM_LOCK:
        state = dict(LLM)
    state.pop("proc", None)
    state["ready"] = state["state"] == "ready" and llm_ready()
    state["port"] = LLM_PORT
    return state


def stop_llm():
    proc = LLM.get("proc")
    with LLM_LOCK:
        LLM["proc"] = None
        LLM["state"] = "idle"
        LLM["detail"] = ""
    if proc and proc.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               capture_output=True, timeout=20,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                proc.terminate()
        except Exception:
            pass
    # Laisse le port se liberer.
    for _ in range(40):
        if not port_open(LLM_PORT):
            break
        time.sleep(0.25)


def cleanup_orphans():
    """Arrete les processus restes d'une session precedente (application fermee
    en force, plantage) : un llama-server orphelin garde toute la memoire
    graphique et le moteur Qwen3-TTS n'a plus assez de VRAM pour lire.
    Ne touche qu'aux executables de DebridAI ; a appeler au demarrage, avant
    de lancer le moindre processus (quand on possede le serveur)."""
    if os.name != "nt":
        return
    llama_roots = set()
    for folder in (ROOT, BUNDLED_BIN, QWEN4_BIN, qwen_runtime_dir()):
        try:
            llama_roots.add(os.path.normcase(os.path.abspath(str(folder))))
        except OSError:
            pass
    binary = find_llama_bin()
    if binary:
        llama_roots.add(os.path.normcase(os.path.abspath(str(binary.parent))))
    qwen_root = os.path.normcase(os.path.abspath(str(qwen_runtime_dir())))
    moss_rt = os.path.normcase(os.path.abspath(str(moss_runtime_dir())))
    plex_rt = os.path.normcase(os.path.abspath(str(plex_runtime_dir())))
    ps = ("Get-Process -Name 'llama-server','python' -ErrorAction SilentlyContinue | "
          "ForEach-Object { try { \"$($_.Id)|$($_.Path)\" } catch {} }")
    powershell = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not powershell.is_file():
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run([str(powershell), "-NoProfile", "-Command", ps],
                              capture_output=True, text=True, timeout=20,
                              creationflags=flags, env=clean_child_env())
    except Exception:
        return
    me = str(os.getpid())
    for line in (proc.stdout or "").splitlines():
        pid, _, path = line.strip().partition("|")
        if not pid or pid == me or not path:
            continue
        try:
            norm = os.path.normcase(os.path.abspath(path))
        except OSError:
            continue
        name = os.path.basename(norm)
        orphan = False
        if name == "llama-server.exe":
            orphan = any(norm.startswith(root + os.sep) for root in llama_roots)
        elif name.startswith("python"):
            orphan = any(norm.startswith(root + os.sep) for root in (qwen_root, moss_rt, plex_rt))
        if not orphan:
            continue
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", pid], capture_output=True,
                           timeout=15, creationflags=flags)
            log("processus restant arrete : " + name + " (PID " + pid + ")")
        except Exception:
            pass


def build_command(binary, model, minimal=False):
    alias = re.sub(r"[^a-z0-9]+", "-", model["label"].lower()).strip("-")[:48] or "debridai"
    cmd = [str(binary), "-m", model["path"], "--alias", alias,
           "-ngl", NGL, "-c", str(CTX), "--jinja",
           "--host", "127.0.0.1", "--port", str(LLM_PORT)]
    if (model.get("arch") or "") == "qwen4exp":
        # Table PLE (embeddings n-gram, ~11 Go) lue a la demande sur le SSD,
        # et couches MoE reparties : une partie des experts reste sur le CPU.
        cmd += ["--load-mode", "mmap", "--lazy-mode", "on",
                "--n-cpu-moe", str(QWEN4_NCMOE)]
    mmproj = find_mmproj(Path(model["path"]))
    if mmproj:
        cmd += ["--mmproj", str(mmproj)]
    if minimal:
        return cmd, alias
    cmd += ["--batch-size", "512", "-np", "1", "--flash-attn", "on",
            "--temp", "1.0", "--top-p", "0.95", "--top-k", "20", "--min-p", "0.05",
            "--repeat-penalty", "1.0", "--image-min-tokens", "1024"]
    if model["mtp"]:
        cmd += ["--spec-type", "draft-mtp", "--spec-draft-n-min", "0",
                "--spec-draft-n-max", "3", "--spec-draft-p-min", "0.1"]
    # Le gabarit Qwen4 n'accepte que xhigh/high/low/off (pas « medium »).
    effort = REASONING_EFFORT
    if (model.get("arch") or "") == "qwen4exp" and effort != "low":
        effort = "high"
    cmd += ["--reasoning", "on", "--reasoning-effort", effort]
    return cmd, alias


def spawn_llm(binary, model, minimal=False):
    cmd, alias = build_command(binary, model, minimal)
    LLAMA_LOG.parent.mkdir(parents=True, exist_ok=True)
    handle = open(LLAMA_LOG, "w", encoding="utf-8", errors="replace")
    handle.write(" ".join(cmd) + "\n\n")
    handle.flush()
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | \
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(cmd, cwd=str(binary.parent), stdout=handle,
                            stderr=subprocess.STDOUT, creationflags=flags,
                            stdin=subprocess.DEVNULL)
    handle.close()
    with LLM_LOCK:
        LLM.update({"proc": proc, "alias": alias, "model": model["name"],
                    "started": time.time(), "error": None})
    return proc, alias


def llama_log_text(limit=400):
    """Dernieres lignes du journal llama-server, pour le terminal."""
    try:
        text = LLAMA_LOG.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    rows = [row for row in text.splitlines() if row.strip()]
    return "\n".join(rows[-limit:])[-20000:]


def tail_log(lines=14):
    try:
        text = LLAMA_LOG.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    rows = [row for row in text.splitlines() if row.strip()]
    return "\n".join(rows[-lines:])[-1200:]


def start_model(name, reason="demande"):
    """Demarre le modele demande (bloquant : a appeler dans un thread)."""
    with START_LOCK:
        return _start_model(name, reason)


def _start_model(name, reason="demande"):
    if _MOSS["active"] or _PLEX["active"]:
        with LLM_LOCK:
            LLM.update({"state": "idle", "detail": "", "error": None})
        log("chargement du modele refuse : studio audio exclusif actif")
        return False
    if EXTERNAL_LLM:
        ready = llm_ready()
        with LLM_LOCK:
            LLM.update({"state": "ready" if ready else "error",
                        "detail": "serveur externe", "model": name,
                        "error": None if ready else f"Aucun serveur sur {LLM_URL}"})
        return ready
    model = get_model(name)
    if not model:
        with LLM_LOCK:
            LLM.update({"state": "error", "error": "Aucun fichier .gguf trouve.",
                        "detail": "aucun modele"})
        return False
    binary = server_binary(model)
    if not binary:
        with LLM_LOCK:
            LLM.update({"state": "error", "detail": "llama-server introuvable",
                        "error": "llama-server.exe introuvable (DEBRIDAI_LLAMA_BIN)."})
        return False

    with LLM_LOCK:
        if LLM["proc"] is not None and LLM["model"] == model["name"] and llm_ready():
            LLM.update({"state": "ready", "detail": model["label"]})
            return True
        LLM.update({"state": "loading", "detail": "arret du modele precedent",
                    "model": model["name"], "error": None})

    stop_llm()
    with LLM_LOCK:
        LLM.update({"state": "loading", "detail": "demarrage de llama-server",
                    "model": model["name"], "started": time.time()})

    log(f"chargement de {model['name']} ({reason})")
    for attempt in ("normal", "minimal"):
        proc, alias = spawn_llm(binary, model, minimal=(attempt == "minimal"))
        deadline = time.time() + 300
        while time.time() < deadline:
            if _MOSS["active"] or _PLEX["active"]:
                break
            if proc.poll() is not None:
                break
            if llm_ready():
                with LLM_LOCK:
                    LLM.update({"state": "ready", "detail": model["label"],
                                "alias": alias, "started": time.time(), "error": None})
                write_settings({"model": model["name"]})
                log(f"modele pret : {model['name']}")
                return True
            time.sleep(1.0)
            with LLM_LOCK:
                if LLM["state"] == "loading":
                    LLM["detail"] = "chargement du modele (%ds)" % int(time.time() - LLM["started"])
        if _MOSS["active"] or _PLEX["active"]:
            stop_llm()
            return False
        code = proc.poll()
        stop_llm()
        if attempt == "minimal":
            hint = ""
            for other in (9931, 9932, 9933):
                if other == LLM_PORT or not port_open(other):
                    continue
                try:
                    if requests.get(f"http://127.0.0.1:{other}/v1/models",
                                    timeout=2).status_code == 200:
                        hint = (f"\n\nUn autre serveur LLM repond deja sur le port {other} : "
                                f"ferme sa fenetre pour liberer la carte graphique.")
                        break
                except Exception:
                    continue
            with LLM_LOCK:
                LLM.update({"state": "error", "detail": "echec du chargement",
                            "error": (f"llama-server s'est arrete (code {code}).\n\n"
                                      + tail_log() + hint),
                            "model": model["name"]})
            log("echec du chargement du modele")
            return False
    return False


def ensure_model():
    """Le modele choisi est-il pret ? Sinon on le charge (bloquant)."""
    if EXTERNAL_LLM:
        return llm_ready()
    with LLM_LOCK:
        state = LLM["state"]
        current = LLM["model"]
    model = get_model()
    if not model:
        return False
    if state == "ready" and current == model["name"] and llm_ready():
        return True
    if state == "loading" and current == model["name"]:
        for _ in range(300):
            if llm_ready():
                return True
            with LLM_LOCK:
                if LLM["state"] == "error":
                    return False
            time.sleep(1.0)
        return False
    return start_model(model["name"], reason="premier message")


def llm_name():
    ids = llm_model_ids()
    model = get_model()
    if model and ids:
        alias = re.sub(r"[^a-z0-9]+", "-", model["label"].lower()).strip("-")[:48]
        if alias in ids:
            return alias
    return ids[0] if ids else (model["name"] if model else "local")


def shutdown_llm():
    stop_llm()


atexit.register(shutdown_llm)


# --------------------------------------------------------------------------- #
# Client llama-server
# --------------------------------------------------------------------------- #

def strip_think(text):
    text = re.sub(r"^\s* thinking\s*.*?</think>", "", text or "", flags=re.S)
    return re.sub(r"^\s*</think>", "", text or "").strip()


def llm_complete(messages, temperature=0.3, max_tokens=600):
    payload = {"model": llm_name(), "messages": messages, "temperature": temperature,
               "top_p": 0.95, "top_k": 20, "min_p": 0.05, "repeat_penalty": 1.0,
               "max_tokens": max_tokens, "stream": False}
    resp = requests.post(f"{LLM_URL}/v1/chat/completions", json=payload, timeout=(10, 600))
    if resp.status_code != 200:
        raise RuntimeError(f"llama-server a repondu HTTP {resp.status_code}")
    # llama-server n'annonce pas de charset : decodage UTF-8 explicite.
    data = json.loads(resp.content.decode("utf-8", "replace"))
    message = data["choices"][0]["message"]
    return strip_think(message.get("content") or ""), (message.get("reasoning_content") or "")


def llm_stream(messages, on_delta, on_reasoning=None, temperature=0.6,
               max_tokens=2400, cancelled=None, finish=None):
    payload = {"model": llm_name(), "messages": messages, "temperature": temperature,
               "top_p": 0.95, "top_k": 20, "min_p": 0.05, "repeat_penalty": 1.0,
               "max_tokens": max_tokens, "stream": True}
    chunks = []
    with requests.post(f"{LLM_URL}/v1/chat/completions", json=payload,
                       stream=True, timeout=(10, 900)) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"llama-server a repondu HTTP {resp.status_code}")
        for raw in resp.iter_lines():
            if cancelled is not None and cancelled.is_set():
                break
            if not raw:
                continue
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("data:"):
                line = line[5:].strip()
            if line == "[DONE]":
                break
            try:
                chunk = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(chunk, dict) and chunk.get("error"):
                raise RuntimeError(str(chunk["error"])[:300])
            for choice in chunk.get("choices") or []:
                reason = choice.get("finish_reason")
                if reason and finish is not None:
                    finish["reason"] = reason
                delta = choice.get("delta") or {}
                if delta.get("reasoning_content") and on_reasoning:
                    on_reasoning(delta["reasoning_content"])
                piece = delta.get("content") or ""
                if piece:
                    chunks.append(piece)
                    on_delta(piece)
    return strip_think("".join(chunks))


# Test de vitesse : requete fixe, sortie deterministe, timings de llama-server.
BENCH_PROMPT = ("Recopie exactement ce texte, sans rien ajouter ni expliquer :\n"
                "Le renard brun rapide saute par-dessus le chien paresseux. "
                "Un test fixe mesure la vitesse de lecture et d'ecriture du modele local. "
                "Les chiffres obtenus se comparent d'un jour a l'autre sur la meme machine.")


def llm_benchmark(max_tokens=64):
    payload = {"model": llm_name(),
               "messages": [{"role": "user", "content": BENCH_PROMPT}],
               "temperature": 0.0, "top_k": 1, "top_p": 1.0, "min_p": 0.0,
               "seed": 42, "repeat_penalty": 1.0,
               "max_tokens": max_tokens, "stream": False,
               # Sans cache d'invite : la vitesse de lecture est mesuree a chaque test.
               "cache_prompt": False}
    started = time.time()
    resp = requests.post(f"{LLM_URL}/v1/chat/completions", json=payload,
                         timeout=(10, 300))
    elapsed = time.time() - started
    if resp.status_code != 200:
        raise RuntimeError(f"llama-server a repondu HTTP {resp.status_code}")
    data = json.loads(resp.content.decode("utf-8", "replace"))
    timings = data.get("timings") or {}
    usage = data.get("usage") or {}
    prompt_n = int(timings.get("prompt_n") or usage.get("prompt_tokens") or 0)
    reply_n = int(timings.get("predicted_n") or usage.get("completion_tokens") or 0)
    prompt_tps = timings.get("prompt_per_second")
    reply_tps = timings.get("predicted_per_second")
    if not reply_tps and elapsed > 0 and reply_n:
        # Serveur sans timings : vitesse moyenne sur la duree totale.
        reply_tps = reply_n / elapsed
    model = get_model()
    return {"ok": True, "model": model["label"] if model else llm_name(),
            "prompt_tokens": prompt_n, "reply_tokens": reply_n,
            "prompt_tps": round(float(prompt_tps), 1) if prompt_tps else None,
            "reply_tps": round(float(reply_tps), 1) if reply_tps else None,
            "seconds": round(elapsed, 2)}


# --------------------------------------------------------------------------- #
# Recherche web + lecture de pages
# --------------------------------------------------------------------------- #

def clean_text(value, limit=None):
    text = htmllib.unescape(re.sub(r"\s+", " ", str(value or ""))).strip()
    return text[:limit] if limit else text


JUNK_URL = re.compile(r"(bing\.com/aclick|googleadservices|doubleclick\.net|/aclk\?|"
                      r"clickserve\.dartsearch|bing\.com/ck/a)", re.I)
# Pages d'agregation ou d'accueil : jamais un article lisible sur le sujet.
JUNK_HOSTS = ("news.google.", "news.yahoo.", "video.google.", "images.google.")


def norm_url(url):
    try:
        parts = up.urlsplit(url)
    except ValueError:
        return url
    host = (parts.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    query = [(k, v) for k, v in up.parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith(("utm_", "fbclid", "gclid", "yclid", "igshid"))]
    path = re.sub(r"/+$", "", parts.path) or "/"
    return up.urlunsplit(("https", host, path, up.urlencode(query), ""))


def bad_result_url(url):
    """Vrai pour une page d'accueil, un agregateur ou un lien inutilisable."""
    try:
        parts = up.urlsplit(url)
    except ValueError:
        return True
    host = (parts.netloc or "").lower()
    if not host or any(name in host for name in SKIP_HOSTS) or any(name in host for name in JUNK_HOSTS):
        return True
    if not (parts.path or "").strip("/"):
        return True
    return False


def ddgs_search(backend, query, limit=6):
    try:
        from ddgs import DDGS
    except ImportError:
        return []
    try:
        rows = DDGS(timeout=15).text(query, backend=backend, max_results=limit)
    except Exception:
        rows = []
    found = []
    for row in rows or []:
        url = (row.get("href") or row.get("url") or "").strip()
        if not url.startswith("http") or JUNK_URL.search(url) or bad_result_url(url):
            continue
        found.append({"title": clean_text(row.get("title"), 200) or url, "url": url,
                      "snippet": clean_text(row.get("body"), 400), "engine": backend})
    return found


def custom_search(spec, query, limit=6):
    """Moteur ajoute par l'utilisateur : backend DuckDuckGo ou URL contenant {query}."""
    if spec.get("backend"):
        return ddgs_search(spec["backend"], query, limit)
    url = str(spec.get("url") or "").replace("{query}", up.quote_plus(query))
    try:
        resp = requests.get(url, headers=HEADERS, timeout=(8, 20))
    except Exception:
        return []
    if resp.status_code >= 400:
        return []
    # Certains sites renvoient vers leur accueil au lieu des resultats (anti-robot) :
    # sans ce garde-fou on lisait la page d'accueil et on prenait ses liens pour
    # des resultats (cas d'ahmia.fi, qui redirige /search/ vers /).
    if up.quote_plus(query) not in resp.url and not any(
            key in resp.url for key in ("?q=", "&q=", "query=", "search=", "text=")):
        return []
    raw = resp.content[:2_000_000]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    found, rows = [], []
    stripped = text.lstrip()
    if stripped.startswith(("{", "[")):
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            rows = payload.get("results") or payload.get("items") or []
        elif isinstance(payload, list):
            rows = payload
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        link = str(row.get("url") or row.get("href") or row.get("link") or "").strip()
        if not link.startswith("http") or JUNK_URL.search(link):
            continue
        found.append({"title": clean_text(row.get("title") or row.get("name"), 200) or link,
                      "url": link,
                      "snippet": clean_text(row.get("content") or row.get("snippet") or
                                            row.get("description"), 400),
                      "engine": spec["id"]})
        if len(found) >= limit:
            break
    if not found:
        # Page HTML classique : on prend les liens sortants qui ressemblent a des resultats.
        for match in re.finditer(r'<a\s[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
                                 text, re.I | re.S):
            link = htmllib.unescape(match.group(1)).strip()
            if not link.startswith("http") or JUNK_URL.search(link):
                continue
            if any(entry["url"] == link for entry in found):
                continue
            title = clean_text(re.sub(r"<[^>]+>", " ", match.group(2)), 200)
            if len(title) < 6:
                continue
            found.append({"title": title, "url": link, "snippet": "", "engine": spec["id"]})
            if len(found) >= limit:
                break
    return found


def engine_search(engine, query, limit=6):
    spec = CUSTOM_MAP.get(engine)
    if spec:
        return custom_search(spec, query, limit)
    return ddgs_search(engine, query, limit)


LEAD_IN = re.compile(r"^(?:(?:cherche(?:r)?\s+sur\s+(?:internet|le\s+web|le\s+net|google)|"
                     r"sur\s+(?:internet|le\s+web|le\s+net)|"
                     r"ok|okay|bon|alors|salut|hey|oui|non|merci|svp|stp|"
                     r"r[ée]sume(?:[- ]moi)?|synth[èe]se|"
                     r"fait(?:s)?[- ]moi|fais|peux[- ]tu|pouvez[- ]vous|je voudrais|je veux|"
                     r"j'aimerais|donne[- ]moi|trouve[- ]moi|cherche(?:r)?|recherche|explique[- ]moi|"
                     r"montre[- ]moi|dis[- ]moi)\b[\s,.!?:;-]*)", re.I)
# Sites nommes dans la demande : on leur consacre une requete ciblee.
SITE_HINTS = (("reddit", "site:reddit.com"), ("x.com", "site:x.com"),
              ("twitter", "site:x.com"))
# Pages qui ne rendent jamais de texte lisible (coquilles JavaScript, murs de login).
SKIP_HOSTS = ("youtube.com", "youtu.be", "instagram.com", "tiktok.com",
              "facebook.com", "pinterest.")
SOURCE_CHARS = 6000
QUERY_STOPWORDS = {"le", "la", "les", "l", "un", "une", "des", "du", "de", "d", "dans",
                   "sur", "pour", "par", "avec", "et", "ou", "au", "aux", "en", "ce",
                   "cet", "cette", "ces", "que", "qui", "quoi", "dont", "est", "sont",
                   "a", "il", "elle", "on", "nous", "vous", "ils", "elles", "je", "tu",
                   "mon", "ma", "mes", "leur", "leurs", "plus", "moins", "tres", "peu",
                   "meme", "genre", "rapport", "pensent", "propos", "mais", "donc", "aussi",
                   "car", "quand", "comment", "combien", "quel", "quelle", "quels", "quelles",
                   "the", "of", "about", "what", "people", "think", "com"}


def clean_query(text):
    """Enleve les formules de politesse et la ponctuation d'une demande."""
    value = clean_text(text)
    for _ in range(4):
        stripped = LEAD_IN.sub("", value).strip()
        if stripped == value:
            break
        value = stripped
    value = re.sub(r"\b(?:reddit|x)\.com\b", lambda m: m.group(0)[:-4], value, flags=re.I)
    value = value.replace("«", "").replace("»", "").replace('"', "")
    value = re.sub(r"[?!.]+", " ", value)
    return clean_text(value)


def keyword_query(text, limit=8):
    """Requete resserree : mots porteurs seulement (repli quand tout rend 0)."""
    cleaned = clean_query(text)
    site = re.search(r"site:([a-z0-9.-]+)", cleaned, re.I)
    cleaned = re.sub(r"site:[a-z0-9.-]+", " ", cleaned, flags=re.I)
    words = re.findall(r"[a-zà-ÿ0-9]+(?:-[a-zà-ÿ0-9]+)?", cleaned.lower())
    kept = [word for word in words if word not in QUERY_STOPWORDS
            and (len(word) > 2 or word in ("ia", "ai", "ui") or (word.isdigit() and word != "0"))]
    short = " ".join((kept or words)[:limit])
    return f"{short} site:{site.group(1).lower()}".strip() if site else short


def scoped_queries(text, queries):
    """Ajoute une requete site: quand la demande nomme Reddit ou X."""
    lowered = text.lower()
    base = keyword_query(re.sub(r"\b(?:reddit|twitter|internet|web)(?:\.com)?\b|\bx\.com\b",
                                " ", text, flags=re.I), 7)
    base = base or clean_query(text)[:80]
    year = today_fr().split()[-1]
    base = f"{base} {year}".strip()
    out = list(queries)
    for token, site in SITE_HINTS:
        if token in lowered and site not in " ".join(out):
            out.append(f"{base} {site}")
    return out[:3]


def run_search(queries, engines):
    """Croise requetes et moteurs, fusionne par URL, classe par consensus."""
    queries = [q for q in queries if isinstance(q, str) and q.strip()][:3]
    engines = [e for e in engines if e in ENGINES or e in CUSTOM_MAP] or list(DEFAULT_ENGINES)
    jobs = [(q, e) for q in queries for e in engines]
    rows, per_engine = [], {}
    with ThreadPoolExecutor(max_workers=min(6, len(jobs) or 1)) as pool:
        futures = {pool.submit(engine_search, e, q): (q, e) for q, e in jobs}
        for future in futures:
            query, engine = futures[future]
            try:
                found = future.result()
            except Exception:
                found = []
            per_engine[engine] = per_engine.get(engine, 0) + len(found)
            for rank, row in enumerate(found):
                rows.append({"row": row, "rank": rank, "query": query})
    # Un moteur muet (Google/Bing renvoient parfois des liens inutilisables) :
    # on complete avec Yahoo puis DuckDuckGo.
    missing = [engine for engine in engines if not per_engine.get(engine)]
    if missing:
        for filler in ("yahoo", "duckduckgo"):
            if per_engine.get(filler):
                continue
            got = 0
            for query in queries[:2]:
                for rank, row in enumerate(engine_search(filler, query)):
                    rows.append({"row": row, "rank": rank, "query": query})
                    per_engine[filler] = per_engine.get(filler, 0) + 1
                    got += 1
            if got:
                break
    # Rien du tout : reformulation en mots-cles et backends de secours.
    if not rows:
        for query in queries[:2]:
            short = keyword_query(query)
            for backend in FALLBACK_BACKENDS:
                for rank, row in enumerate(engine_search(backend, short)):
                    rows.append({"row": row, "rank": rank, "query": short})
                    per_engine[backend] = per_engine.get(backend, 0) + 1
    merged = {}
    for item in rows:
        if bad_result_url(item["row"]["url"]):
            continue
        key = norm_url(item["row"]["url"])
        entry = merged.get(key)
        if entry is None:
            entry = {"title": item["row"]["title"], "url": item["row"]["url"],
                     "snippet": item["row"]["snippet"], "engines": [], "score": 0.0}
            merged[key] = entry
        if item["row"]["engine"] not in entry["engines"]:
            entry["engines"].append(item["row"]["engine"])
        if len(item["row"]["snippet"]) > len(entry["snippet"]):
            entry["snippet"] = item["row"]["snippet"]
        entry["score"] += 1.0 / (item["rank"] + 3.0)
    ordered = sorted(merged.values(), key=lambda e: -e["score"])[:MAX_SOURCES]
    return ordered, per_engine


class _Extract(HTMLParser):
    VOID = {"br", "img", "hr", "meta", "link", "input", "source", "area", "base",
            "col", "embed", "param", "track", "wbr"}
    SKIP = {"script", "style", "noscript", "svg", "iframe", "object", "template",
            "nav", "header", "footer", "aside", "form", "button", "select",
            "textarea", "canvas", "dialog"}
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "tr", "td", "th", "h1", "h2", "h3",
             "h4", "h5", "h6", "section", "article", "main", "blockquote", "pre",
             "figure", "figcaption", "dt", "dd", "table", "hr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.all_parts, self.main_parts, self.title = [], [], ""
        self._stack, self._skip, self._main, self._in_title = [], 0, 0, False

    def _add(self, text):
        self.all_parts.append(text)
        if self._main > 0:
            self.main_parts.append(text)

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.VOID:
            if tag in ("br", "hr"):
                self._add("\n")
            return
        self._stack.append(tag)
        if tag in self.SKIP:
            self._skip += 1
        if tag in ("article", "main"):
            self._main += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self._add("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.VOID or tag not in self._stack:
            return
        while self._stack:
            current = self._stack.pop()
            if current in self.SKIP:
                self._skip = max(0, self._skip - 1)
            if current in ("article", "main"):
                self._main = max(0, self._main - 1)
            if current == "title":
                self._in_title = False
            if current in self.BLOCK:
                self._add("\n")
            if current == tag:
                break

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip and data.strip():
            self._add(data)


def tidy_text(raw):
    lines, seen = [], set()
    for chunk in raw.split("\n"):
        line = re.sub(r"[ \t\u00a0\u200b]+", " ", chunk).strip()
        if len(line) < 3 or line.lower() in seen:
            continue
        seen.add(line.lower())
        lines.append(line)
    return "\n".join(lines)


def _fold(text):
    """Minuscules sans accents, pour comparer les mots d'une page a la demande."""
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "").lower())
                   if unicodedata.category(c) != "Mn")


def search_terms(text):
    """Mots porteurs de la demande, avec synonymes utiles pour l'IA."""
    words = re.findall(r"[a-z0-9]{2,}", _fold(clean_query(text)))
    terms = []
    skip = {"resume", "resumer", "resumez", "synthese", "moi", "donne", "fais"}
    for word in words:
        if word in QUERY_STOPWORDS or word in skip:
            continue
        if word not in terms:
            terms.append(word)
        if word in ("ia", "ai"):
            for extra in ("intelligence artificielle", "openai", "mistral", "llm"):
                if extra not in terms:
                    terms.append(extra)
    return terms[:12]


GENERIC_TERMS = {"actualite", "actualites", "news", "info", "infos", "jour", "monde",
                 "france", "article", "articles", "derniere", "dernieres", "nouvelle",
                 "nouvelles", "resume", "synthese", "aujourdhui"}


def _term_found(term, blob):
    if " " in term:
        return term in blob
    if len(term) <= 3:
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", blob))
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"[a-z0-9]{0,3}", blob))


def page_relevant(title, body, terms):
    """La page parle vraiment du sujet : mots porteurs dans le texte, et dans
    le titre ou plusieurs fois dans la page."""
    if not terms:
        return True
    topic = [t for t in terms if t not in GENERIC_TERMS and not t.isdigit()]
    watching = topic or terms
    title_blob = _fold(title or "")
    body_blob = _fold(body or "")
    title_hits = sum(1 for t in watching if _term_found(t, title_blob))
    body_hits = sum(1 for t in watching if _term_found(t, body_blob))
    total = title_hits + body_hits
    need = 1 if len(watching) <= 1 else 2
    return total >= need and (title_hits >= 1 or body_hits >= 4)


FETCH_ERROR = ""
# Reddit filtre l'empreinte TLS de python-requests : la page d'embed passe par curl.
REDDIT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
REDDIT_TOKEN = {"value": None, "expires": 0.0}
REDDIT_LOCK = threading.Lock()
REDDIT_HOSTS = ("reddit.com", "redd.it")


def is_reddit(url):
    host = (up.urlsplit(url).netloc or "").lower().split(":")[0]
    return any(host == name or host.endswith("." + name) for name in REDDIT_HOSTS)


def reddit_token(force=False):
    """Jeton OAuth Reddit (client seul, ou compte si un mot de passe est fourni)."""
    if not REDDIT_CLIENT_ID or not REDDIT_SECRET:
        return None, "identifiants d'application absents"
    with REDDIT_LOCK:
        if (not force and REDDIT_TOKEN["value"]
                and REDDIT_TOKEN["expires"] > time.time() + 30):
            return REDDIT_TOKEN["value"], None
        data = {"grant_type": "client_credentials"}
        if REDDIT_USER and REDDIT_PASSWORD:
            data = {"grant_type": "password", "username": REDDIT_USER,
                    "password": REDDIT_PASSWORD}
        try:
            resp = requests.post("https://www.reddit.com/api/v1/access_token",
                                 auth=(REDDIT_CLIENT_ID, REDDIT_SECRET), data=data,
                                 headers={"User-Agent": UA}, timeout=(8, 20))
        except Exception as exc:
            return None, f"reseau : {str(exc)[:120]}"
        if resp.status_code != 200:
            return None, f"jeton refuse (HTTP {resp.status_code}) : {resp.text[:120]}"
        try:
            payload = resp.json()
        except ValueError:
            return None, "reponse de jeton illisible"
        token = payload.get("access_token")
        if not token:
            return None, "jeton absent de la reponse"
        REDDIT_TOKEN["value"] = token
        REDDIT_TOKEN["expires"] = time.time() + float(payload.get("expires_in") or 3600)
        return token, None


def reddit_api_url(url):
    """URL reddit.com -> endpoint oauth.reddit.com correspondant, ou None."""
    parts = up.urlsplit(url)
    path = (parts.path or "").rstrip("/")
    if path.endswith(".json"):
        path = path[:-5]
    if not path or path in ("/", ""):
        return None
    segments = [seg for seg in path.split("/") if seg]
    if "comments" in segments:
        index = segments.index("comments")
        path = "/" + "/".join(segments[:index + 3])
        return "https://oauth.reddit.com" + path + "?limit=100&depth=4&raw_json=1"
    return "https://oauth.reddit.com" + path + "?limit=50&raw_json=1"


def reddit_posts(node, depth=0):
    lines = []
    if depth > 3:
        return lines
    children = ((node or {}).get("data") or {}).get("children") or []
    for child in children:
        data = child.get("data") or {}
        kind = child.get("kind")
        if kind == "t3":
            title = clean_text(data.get("title"), 300)
            body = (data.get("selftext") or "").strip()
            lines.append(f"# {title}" + ("\n" + body if body else ""))
            if not body and data.get("url"):
                lines.append(f"(lien : {data['url']})")
        elif kind == "t1":
            body = (data.get("body") or "").strip()
            if body:
                score = data.get("score") or 0
                author = data.get("author") or "?"
                lines.append(f"- [{score}] {author} : {body}")
            replies = data.get("replies")
            if isinstance(replies, dict):
                lines.extend(reddit_posts(replies, depth + 1))
    return lines


def reddit_embed_url(url):
    parts = up.urlsplit(url)
    path = (parts.path or "").rstrip("/")
    if path.endswith(".json"):
        path = path[:-5]
    if "/comments/" not in path:
        return None
    return "https://embed.reddit.com" + path + "/"


def reddit_embed_read(url, max_chars=None):
    """Fil Reddit anonyme via la page embed officielle (lue avec curl)."""
    max_chars = PAGE_CHARS if max_chars is None else max_chars
    embed = reddit_embed_url(url)
    if not embed:
        return None, "seuls les fils /comments/ sont lisibles sans identifiants"
    try:
        proc = subprocess.run(["curl", "-sS", "-L", "--max-time", "25",
                               "-A", REDDIT_UA, embed],
                              capture_output=True, timeout=40,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None, "curl indisponible"
    if proc.returncode != 0:
        return None, "curl a echoue"
    raw = proc.stdout
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    if "You've been blocked" in text or len(text) < 2000:
        return None, "Reddit bloque la lecture anonyme"
    parser = _Extract()
    try:
        parser.feed(text)
    except Exception:
        pass
    main = tidy_text("".join(parser.main_parts))
    body = main if len(main) > 600 else tidy_text("".join(parser.all_parts))
    body = body.replace("\ufffd", "'")
    if len(body) < 200:
        return None, "page embed vide"
    title = clean_text(parser.title, 200)
    if not title or title.lower().startswith("reddit - the heart"):
        slug = up.unquote((up.urlsplit(url).path or "").rstrip("/").rsplit("/", 1)[-1])
        slug = slug.replace("_", " ").replace("-", " ").strip()
        title = (slug[:1].upper() + slug[1:]) if slug else "Reddit"
    return {"title": title, "text": body[:max_chars], "chars": len(body)}, None


def reddit_read(url, max_chars=None):
    """Contenu d'une page Reddit : API officielle si configuree, sinon page embed."""
    max_chars = PAGE_CHARS if max_chars is None else max_chars
    if not (REDDIT_CLIENT_ID and REDDIT_SECRET):
        return reddit_embed_read(url, max_chars)
    token, error = reddit_token()
    if not token:
        page, fallback_error = reddit_embed_read(url, max_chars)
        return (page, None) if page else (None, error or fallback_error)
    api = reddit_api_url(url)
    if not api:
        return None, "URL Reddit non reconnue"
    headers = {"Authorization": "bearer " + token, "User-Agent": UA}
    try:
        resp = requests.get(api, headers=headers, timeout=(8, 25))
        if resp.status_code in (401, 403):
            token, error = reddit_token(force=True)
            if not token:
                return None, error
            headers["Authorization"] = "bearer " + token
            resp = requests.get(api, headers=headers, timeout=(8, 25))
    except Exception as exc:
        return None, f"reseau : {str(exc)[:120]}"
    if resp.status_code != 200:
        return None, f"API Reddit HTTP {resp.status_code}"
    try:
        payload = resp.json()
    except ValueError:
        return None, "reponse Reddit illisible"
    nodes = payload if isinstance(payload, list) else [payload]
    text = tidy_text("\n\n".join("\n".join(reddit_posts(node)) for node in nodes).strip())
    if len(text) < 80:
        return None, "contenu vide"
    title = ""
    for node in nodes:
        for child in ((node or {}).get("data") or {}).get("children") or []:
            if child.get("kind") == "t3":
                title = clean_text((child.get("data") or {}).get("title"), 200)
                break
        if title:
            break
    return {"title": title, "text": text[:max_chars], "chars": len(text)}, None


def reddit_probe(client_id, secret, user, password):
    """Teste des identifiants Reddit sans les enregistrer."""
    global REDDIT_CLIENT_ID, REDDIT_SECRET, REDDIT_USER, REDDIT_PASSWORD
    if not client_id or not secret:
        return {"ok": False, "error": "identifiant et secret requis"}
    saved = (REDDIT_CLIENT_ID, REDDIT_SECRET, REDDIT_USER, REDDIT_PASSWORD,
             dict(REDDIT_TOKEN))
    try:
        REDDIT_CLIENT_ID, REDDIT_SECRET = client_id, secret
        REDDIT_USER, REDDIT_PASSWORD = user, password
        REDDIT_TOKEN["value"], REDDIT_TOKEN["expires"] = None, 0.0
        token, error = reddit_token(force=True)
        if not token:
            return {"ok": False, "error": error or "jeton refuse"}
        page, error = reddit_read("https://www.reddit.com/r/LocalLLaMA/", 4000)
        if page:
            return {"ok": True, "chars": page["chars"], "apercu": page["text"][:280]}
        return {"ok": False, "error": error or "lecture impossible"}
    finally:
        REDDIT_CLIENT_ID, REDDIT_SECRET, REDDIT_USER, REDDIT_PASSWORD = saved[:4]
        REDDIT_TOKEN.update(saved[4])


def fetch_page(url, max_chars=None):
    """Texte lisible d'une page, ou None. UTF-8 d'abord, repli cp1252."""
    global FETCH_ERROR
    FETCH_ERROR = ""
    max_chars = PAGE_CHARS if max_chars is None else max_chars
    if is_reddit(url):
        page, error = reddit_read(url, max_chars)
        if page:
            return page
        FETCH_ERROR = "Reddit : " + (error or "illisible")
        return None
    try:
        resp = requests.get(url, headers=HEADERS, timeout=(8, 25), allow_redirects=True)
    except Exception:
        return None
    if resp.status_code >= 400:
        return None
    raw = resp.content[:3_000_000]
    sample = raw[:4096].decode("latin-1", "replace")
    match = re.search(r'charset=["\']?([\w.-]+)', sample, re.I)
    encoding = match.group(1).lower() if match else ""
    if encoding in ("", "iso-8859-1", "latin-1", "latin1", "us-ascii", "ascii",
                    "windows-1252", "cp1252"):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", "replace")
    else:
        try:
            text = raw.decode(encoding, "replace")
        except LookupError:
            text = raw.decode("utf-8", "replace")
    parser = _Extract()
    try:
        parser.feed(text)
    except Exception:
        pass
    main = tidy_text("".join(parser.main_parts))
    body = main if len(main) > 600 else tidy_text("".join(parser.all_parts))
    if len(body) < 200:
        return None
    return {"title": clean_text(parser.title, 200), "text": body[:max_chars],
            "chars": len(body)}


# --------------------------------------------------------------------------- #
# Lecture vocale des reponses (Kokoro 82M, kokoro-onnx, CPU)
# --------------------------------------------------------------------------- #

TTS_DIR_NAME = "tts/kokoro"
TTS_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"
TTS_FILES = [("kokoro-v1.0.onnx", 325505369), ("voices-v1.0.bin", 28214398)]
TTS_MAX_CHARS = 1200
TTS_VOICES = {
    "ff_siwis": {"code": "fr-fr", "app": "fr", "name": "French - Siwis"},
    "af_heart": {"code": "en-us", "app": "en", "name": "English (US) - Heart"},
    "am_michael": {"code": "en-us", "app": "en", "name": "English (US) - Michael"},
    "bf_emma": {"code": "en-gb", "app": "en", "name": "English (UK) - Emma"},
    "ef_dora": {"code": "es", "app": "es", "name": "Spanish - Dora"},
    "em_alex": {"code": "es", "app": "es", "name": "Spanish - Alex"},
    "zf_xiaoxiao": {"code": "cmn", "app": "zh", "name": "Chinese - Xiaoxiao"},
    "zm_yunjian": {"code": "cmn", "app": "zh", "name": "Chinese - Yunjian"},
}
TTS_AUTO_VOICE = {"fr": "ff_siwis", "es": "ef_dora", "zh": "zf_xiaoxiao"}

# Prononciation des mots techniques, adaptee a chaque langue de lecture.
_TTS_LEXICON = {
    "fr": [
        ("DebridAI", "Débride A I"), ("TypeScript", "Taïpe script"),
        ("useEffect", "youze éfèct"), ("useState", "youze stète"),
        ("Next.js", "Nexte jé ès"), ("Tailwind", "Taille ouinde"),
        ("Supabase", "Soupa baze"), ("Postgres", "Poste grèsse"),
        ("Terraform", "Téra forme"), ("kubectl", "kube contrôle"),
        ("GitHub", "Guite Hube"), ("Docker", "Dokère"), ("Vercel", "Vèrselle"),
        ("Convex", "Konvexe"), ("React", "Réacte"), ("Redis", "Rédisse"),
        ("pnpm", "pi èn pi èm"), ("npm", "èn pi èm"), ("Bun", "Beune"),
        ("JSON", "jé sonne"), ("GGUF", "gé gé u èf"), ("HTML", "ache té èm elle"),
        ("CSS", "cé ès ès"), ("SQL", "èsse cu elle"), ("API", "a pi i"),
        ("Python", "Païtonne"), ("Windows", "Ouindose"), ("Linux", "Linuxe"),
        ("llama", "lama"),
    ],
    "en": [
        ("DebridAI", "Debrid A I"), ("TypeScript", "Type script"),
        ("useEffect", "youz effect"), ("useState", "youz state"),
        ("Next.js", "Next jay ess"), ("Tailwind", "Tail wind"),
        ("Supabase", "Soopa base"), ("Postgres", "Post gress"),
        ("Terraform", "Terra form"), ("kubectl", "kube control"),
        ("GitHub", "Git hub"), ("Vercel", "Ver sel"), ("Convex", "Kon vex"),
        ("React", "Ree act"), ("Redis", "Red iss"), ("pnpm", "pee en pee em"),
        ("npm", "en pee em"), ("JSON", "Jay son"), ("GGUF", "G G U F"),
        ("HTML", "H T M L"), ("CSS", "C S S"), ("SQL", "S Q L"),
        ("API", "A P I"), ("Python", "Pie thon"), ("Linux", "Linnux"),
        ("llama", "lama"),
    ],
    "es": [
        ("DebridAI", "Debrid A I"), ("TypeScript", "Taip script"),
        ("useEffect", "yus ifect"), ("useState", "yus steit"),
        ("Next.js", "Next yei es"), ("Tailwind", "Teil uind"),
        ("Supabase", "Supa beis"), ("Postgres", "Post gres"),
        ("Terraform", "Terra form"), ("kubectl", "kube control"),
        ("GitHub", "Git jab"), ("Vercel", "Ver sel"), ("Convex", "Kon vex"),
        ("React", "Riact"), ("Redis", "Redis"), ("pnpm", "pi en pi em"),
        ("npm", "en pi em"), ("Bun", "Ban"), ("JSON", "Yei son"),
        ("SQL", "ese cu ele"), ("API", "a pe i"), ("Python", "Paiton"),
        ("Linux", "Linux"), ("llama", "lama"),
    ],
    "zh": [],
}

_TTS = {"engine": None, "load_lock": threading.Lock(), "synth_lock": threading.Lock()}
_TTS_LOCK = threading.Lock()
_TTS_CANCEL = threading.Event()
_TTS_STATE = {"running": False, "stage": "idle", "error": "", "done_bytes": 0,
              "total_bytes": 0, "file": "", "started": 0.0}


class _TtsCancelled(Exception):
    pass


def tts_dir():
    return MODELS_DIR / "tts" / "kokoro"


def tts_installed():
    folder = tts_dir()
    return all((folder / name).is_file() and (folder / name).stat().st_size > size * 0.9
               for name, size in TTS_FILES)


def tts_snapshot():
    with _TTS_LOCK:
        state = dict(_TTS_STATE)
    state["installed"] = tts_installed()
    return state


def start_tts_download():
    with _TTS_LOCK:
        if _TTS_STATE["running"] or tts_installed():
            return None
        _TTS_CANCEL.clear()
        existing = sum((tts_dir() / name).stat().st_size
                       for name, _ in TTS_FILES if (tts_dir() / name).is_file())
        _TTS_STATE.update({"running": True, "stage": "download", "error": "",
                           "done_bytes": existing, "file": TTS_FILES[0][0],
                           "total_bytes": sum(size for _, size in TTS_FILES),
                           "started": time.time()})
    threading.Thread(target=_tts_worker, daemon=True, name="tts-download").start()
    return tts_snapshot()


def _tts_worker():
    folder = tts_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name, size in TTS_FILES:
            target = folder / name
            if target.is_file() and target.stat().st_size > size * 0.9:
                continue
            part = folder / (name + ".part")
            log("kokoro : telechargement de " + name)
            with _TTS_LOCK:
                _TTS_STATE["file"] = name
            counted = 0
            with requests.get(f"{TTS_URL}/{name}", stream=True, timeout=(10, 60),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(part, "wb") as handle:
                    for chunk in resp.iter_content(262144):
                        if _TTS_CANCEL.is_set():
                            raise _TtsCancelled()
                        if not chunk:
                            continue
                        handle.write(chunk)
                        counted += len(chunk)
                        with _TTS_LOCK:
                            _TTS_STATE["done_bytes"] += len(chunk)
            part.replace(target)
            with _TTS_LOCK:
                _TTS_STATE["done_bytes"] += max(0, target.stat().st_size - counted)
        if not tts_installed():
            raise RuntimeError("fichiers Kokoro absents apres telechargement")
        with _TTS_LOCK:
            _TTS_STATE.update({"running": False, "stage": "done"})
        log("kokoro installe dans " + str(folder))
    except _TtsCancelled:
        with _TTS_LOCK:
            _TTS_STATE.update({"running": False, "stage": "cancelled"})
        log("kokoro : telechargement annule")
    except Exception as exc:
        with _TTS_LOCK:
            _TTS_STATE.update({"running": False, "stage": "error",
                               "error": str(exc) or exc.__class__.__name__})
        log("kokoro : echec " + repr(exc))


def tts_status():
    hw = detect_hardware()
    ram = float(hw.get("ram_gb") or 0)
    cpus = os.cpu_count() or 0
    can = (ram >= 4 or ram <= 0) and (cpus >= 4 or cpus <= 0)
    return {"enabled": TTS_ENABLED, "available": importlib.util.find_spec("kokoro_onnx") is not None,
            "installed": tts_installed(), "voice": TTS_VOICE, "speed": TTS_SPEED,
            "voices": [{"id": key, "name": val["name"], "app": val["app"]}
                       for key, val in TTS_VOICES.items()],
            "fit": {"ram_gb": ram, "cpus": cpus, "can": can},
            "size_mb": round(sum(size for _, size in TTS_FILES) / 1e6),
            "loaded": _TTS["engine"] is not None, "progress": tts_snapshot(),
            "engine": TTS_ENGINE, "qwen_voice": QWEN_VOICE, "qwen": qwen_status(),
            "magpie_voice": MAGPIE_VOICE, "magpie": magpie_status(),
            "nano_voice": NANO_VOICE, "nano_ref": NANO_REF, "nano_ref_name": NANO_REF_NAME,
            "nano": nano_status(),
            "pocket_ref": POCKET_REF, "pocket_ref_name": POCKET_REF_NAME,
            "zonos_ref": ZONOS_REF, "zonos_ref_name": ZONOS_REF_NAME, "zonos_voice": ZONOS_VOICE,
            "pocket": pocket_status(), "zonos3": zonos_status()}


def tts_clean_text(text, lang="en"):
    """Texte lisible a voix haute : sans Markdown, sans code, mots techniques adaptes."""
    text = str(text or "")
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"^\s{0,3}>\s?", "", text, flags=re.M)
    text = re.sub(r"^\s{0,3}[-*+]\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*\d+[.)]\s+", "", text, flags=re.M)
    text = re.sub(r"(\*\*|__|\*|_|~~|\||#)", " ", text)
    text = htmllib.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s*\n\s*", ". ", text)
    code_lang = lang if lang in _TTS_LEXICON else "en"
    for term, say in _TTS_LEXICON.get(code_lang) or []:
        text = re.sub(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])",
                      say, text, flags=re.I)
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    text = re.sub(r"(\.\s*){2,}", ". ", text)
    text = text.strip(" .")
    if len(text) > TTS_MAX_CHARS:
        cut = text[:TTS_MAX_CHARS]
        pos = max(cut.rfind(mark) for mark in (".", "!", "?", "。", "！", "？"))
        if pos > 200:
            cut = cut[:pos + 1]
        text = cut
    return text


def tts_engine():
    with _TTS["load_lock"]:
        if _TTS["engine"] is None:
            from kokoro_onnx import EspeakConfig, Kokoro
            import espeakng_loader
            config = EspeakConfig(lib_path=espeakng_loader.get_library_path(),
                                  data_path=espeakng_loader.get_data_path())
            folder = tts_dir()
            _TTS["engine"] = Kokoro(str(folder / "kokoro-v1.0.onnx"),
                                    str(folder / "voices-v1.0.bin"), espeak_config=config)
        return _TTS["engine"]


def tts_voice_for(voice, lang):
    if voice in TTS_VOICES:
        return voice, TTS_VOICES[voice]["code"]
    app = str(lang or "en").lower()[:2]
    chosen = TTS_AUTO_VOICE.get(app, "af_heart")
    return chosen, TTS_VOICES[chosen]["code"]


def qwen_status():
    hw = detect_hardware()
    vram = float(hw.get("vram_gb") or 0) if hw.get("vendor") == "nvidia" else 0.0
    runtime_py = qwen_runtime_dir() / "venv" / "Scripts" / "python.exe"
    runtime = runtime_py.is_file() or stt_python() is not None
    return {"size": QWEN_SIZE, "sizes": [{"id": "0.6b", "mb": QWEN_MB["0.6b"], "label": "0.6B"},
                                          {"id": "1.7b", "mb": QWEN_MB["1.7b"], "label": "1.7B"}],
            "installed": {key: qwen_installed(key) for key in QWEN_REPOS},
            "runtime": runtime, "runtime_installed": runtime_py.is_file(),
            "vram_gb": vram, "vendor": hw.get("vendor") or "",
            "can": vram >= 8, "recommended": "1.7b" if vram >= 12 else "0.6b",
            "loaded": _QWEN["proc"] is not None, "loading": bool(_QWEN.get("starting")),
            "progress": qwen_snapshot()}


def tts_synthesize(text, lang="en", voice=None, speed=None):
    """Renvoie (wav_bytes, erreur)."""
    import numpy as np
    if not tts_installed():
        return None, "La voix n'est pas encore telechargee."
    spoken = tts_clean_text(text, lang)
    if not spoken:
        return None, "Rien a lire."
    voice_id, code = tts_voice_for(voice or TTS_VOICE, lang)
    speed = max(0.7, min(1.5, float(TTS_SPEED if speed is None else speed)))
    engine = tts_engine()
    with _TTS["synth_lock"]:
        samples, rate = engine.create(spoken, voice=voice_id, speed=speed, lang=code)
    pcm = np.clip(np.asarray(samples, dtype="float32") * 32767.0, -32768, 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(rate))
        handle.writeframes(pcm.tobytes())
    return buffer.getvalue(), ""


# --------------------------------------------------------------------------- #
# Voix naturelle Qwen3-TTS (modeles officiels safetensors, GPU NVIDIA requis)
# --------------------------------------------------------------------------- #

QWEN_REPOS = {"0.6b": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
              "1.7b": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"}
QWEN_MB = {"0.6b": 2500, "1.7b": 4600}
QWEN_LANGUAGE = {"fr": "French", "es": "Spanish", "zh": "Chinese", "en": "English"}
QWEN_SPEAKER = {"fr": "Serena", "es": "Serena", "zh": "Vivian", "en": "Aiden"}
# Les 9 voix du modele Qwen3-TTS CustomVoice (cle = identifiant renvoye par le moteur).
QWEN_VOICE_NAMES = {"aiden": "Aiden", "dylan": "Dylan", "eric": "Eric", "ono_anna": "Ono_Anna",
                    "ryan": "Ryan", "serena": "Serena", "sohee": "Sohee",
                    "uncle_fu": "Uncle_Fu", "vivian": "Vivian"}

_QWEN = {"proc": None, "size": None, "gen_lock": threading.Lock(),
         "starting": False, "manual_off": False}
_QWEN_START_LOCK = threading.Lock()
QWEN_TIMEOUT = 75
_QWEN_LOCK = threading.Lock()
_QWEN_CANCEL = threading.Event()
_QWEN_STATE = {"running": False, "stage": "idle", "size": "", "error": "", "detail": "",
               "done_bytes": 0, "total_bytes": 0, "file": "", "started": 0.0}


class _QwenCancelled(Exception):
    pass


def qwen_model_dir(size):
    return MODELS_DIR / "tts" / "qwen3" / size


def qwen_runtime_dir():
    return MODELS_DIR / "tts" / "qwen3" / "runtime"


def qwen_installed(size):
    folder = qwen_model_dir(size)
    return ((folder / "model.safetensors").is_file()
            and (folder / "speech_tokenizer" / "model.safetensors").is_file()
            and (folder / "config.json").is_file()
            and (folder / "speech_tokenizer" / "config.json").is_file())


def qwen_snapshot():
    with _QWEN_LOCK:
        return dict(_QWEN_STATE)


def qwen_worker_script():
    for folder in (BUNDLE_DIR, APP_DIR, Path(__file__).resolve().parent):
        path = folder / "qwen_tts_worker.py"
        if path.is_file():
            return path
    return None


def qwen_python():
    """Python qui contient torch CUDA + qwen-tts (runtime installe ou venv de dev)."""
    runtime_py = qwen_runtime_dir() / "venv" / "Scripts" / "python.exe"
    if runtime_py.is_file():
        return runtime_py
    return stt_python()


def _qwen_run(args, env, timeout):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run([str(a) for a in args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, env=env,
                          creationflags=flags)
    if proc.returncode != 0:
        lines = [line for line in ((proc.stderr or "") + "\n" + (proc.stdout or "")).splitlines()
                 if line.strip()]
        raise RuntimeError("installation du moteur : " +
                           (lines[-1][:200] if lines else f"code {proc.returncode}"))


def qwen_runtime_install():
    """Installe un Python autonome + PyTorch CUDA + qwen-tts dans models\tts\qwen3\runtime."""
    runtime = qwen_runtime_dir()
    runtime.mkdir(parents=True, exist_ok=True)
    py = runtime / "venv" / "Scripts" / "python.exe"
    if py.is_file():
        return py
    uv_exe = runtime / "uv.exe"
    if not uv_exe.is_file():
        with _QWEN_LOCK:
            _QWEN_STATE.update({"stage": "runtime", "detail": "telechargement de l'outil d'installation"})
        url = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
        archive = runtime / "uv.zip"
        with requests.get(url, stream=True, timeout=(10, 120),
                          headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
            resp.raise_for_status()
            with open(archive, "wb") as handle:
                for chunk in resp.iter_content(262144):
                    if _QWEN_CANCEL.is_set():
                        raise _QwenCancelled()
                    if chunk:
                        handle.write(chunk)
        with zipfile.ZipFile(archive) as zf:
            member = next((name for name in zf.namelist() if name.lower().endswith("uv.exe")), None)
            if not member:
                raise RuntimeError("uv.exe absent de l'archive")
            uv_exe.write_bytes(zf.read(member))
        try:
            archive.unlink()
        except OSError:
            pass
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["UV_PYTHON_INSTALL_DIR"] = str(runtime / "python")
    with _QWEN_LOCK:
        _QWEN_STATE.update({"stage": "runtime", "detail": "Python 3.12"})
    _qwen_run([uv_exe, "venv", "--python", "3.12", runtime / "venv"], env, 900)
    with _QWEN_LOCK:
        _QWEN_STATE.update({"stage": "runtime", "detail": "PyTorch CUDA (plusieurs Go)"})
    _qwen_run([uv_exe, "pip", "install", "--python", py, "--index-url",
               "https://download.pytorch.org/whl/cu128", "torch", "torchaudio"], env, 3600)
    with _QWEN_LOCK:
        _QWEN_STATE.update({"stage": "runtime", "detail": "moteur de voix"})
    # faster-qwen3-tts (graphes CUDA) remplace qwen-tts par qwen-tts-hf et demande
    # transformers 5.x : on fixe 5.15.1, version verifiee avec ce moteur.
    _qwen_run([uv_exe, "pip", "install", "--python", py, "faster-qwen3-tts",
               "transformers==5.15.1", "soundfile"], env, 1800)
    if not py.is_file():
        raise RuntimeError("python du runtime introuvable apres installation")
    return py


def start_qwen_download(size):
    size = str(size or "").strip().lower()
    if size not in QWEN_REPOS:
        return None, "Taille inconnue (0.6b ou 1.7b)."
    with _QWEN_LOCK:
        if _QWEN_STATE["running"]:
            return None, "telechargement deja en cours"
        if qwen_installed(size) and qwen_python() is not None:
            return dict(_QWEN_STATE), None
        _QWEN_CANCEL.clear()
        _QWEN_STATE.update({"running": True, "stage": "prepare", "size": size, "error": "",
                            "detail": "", "done_bytes": 0, "total_bytes": 0, "file": "",
                            "started": time.time()})
    threading.Thread(target=_qwen_worker, args=(size,), daemon=True, name="qwen-download").start()
    return qwen_snapshot(), None


def _qwen_worker(size):
    repo = QWEN_REPOS[size]
    folder = qwen_model_dir(size)
    try:
        if not qwen_installed(size):
            folder.mkdir(parents=True, exist_ok=True)
            with _QWEN_LOCK:
                _QWEN_STATE.update({"stage": "model"})
            resp = requests.get(f"https://huggingface.co/api/models/{repo}/tree/main?recursive=true",
                                timeout=(10, 30), headers={"User-Agent": f"DebridAI/{APP_VERSION}"})
            resp.raise_for_status()
            files = [row for row in resp.json() if row.get("type") == "file"]
            total = sum(int(row.get("size") or 0) for row in files)
            with _QWEN_LOCK:
                _QWEN_STATE["total_bytes"] = total
            for row in files:
                rel = str(row.get("path") or "").replace("\\", "/")
                if not rel or ".." in rel.split("/"):
                    continue
                want = int(row.get("size") or 0)
                target = folder / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.is_file() and target.stat().st_size == want:
                    with _QWEN_LOCK:
                        _QWEN_STATE["done_bytes"] += want
                    continue
                with _QWEN_LOCK:
                    _QWEN_STATE["file"] = rel
                part = target.with_name(target.name + ".part")
                url = f"https://huggingface.co/{repo}/resolve/main/{rel}"
                log(f"qwen3-tts : telechargement de {rel}")
                with requests.get(url, stream=True, timeout=(10, 120),
                                  headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as dl:
                    dl.raise_for_status()
                    with open(part, "wb") as handle:
                        for chunk in dl.iter_content(524288):
                            if _QWEN_CANCEL.is_set():
                                raise _QwenCancelled()
                            if not chunk:
                                continue
                            handle.write(chunk)
                            with _QWEN_LOCK:
                                _QWEN_STATE["done_bytes"] += len(chunk)
                part.replace(target)
            if not qwen_installed(size):
                raise RuntimeError("fichiers du modele absents apres telechargement")
            log("qwen3-tts : modele " + size + " telecharge dans " + str(folder))
        if qwen_python() is None:
            qwen_runtime_install()
            log("qwen3-tts : moteur Python installe dans " + str(qwen_runtime_dir()))
        with _QWEN_LOCK:
            _QWEN_STATE.update({"running": False, "stage": "done", "detail": ""})
    except _QwenCancelled:
        with _QWEN_LOCK:
            _QWEN_STATE.update({"running": False, "stage": "cancelled"})
        log("qwen3-tts : telechargement annule")
    except Exception as exc:
        with _QWEN_LOCK:
            _QWEN_STATE.update({"running": False, "stage": "error",
                                "error": str(exc) or exc.__class__.__name__})
        log("qwen3-tts : echec " + repr(exc))


def qwen_worker_stop():
    with _QWEN["gen_lock"]:
        proc = _QWEN["proc"]
        _QWEN["proc"] = None
        _QWEN["size"] = None
    if proc:
        try:
            proc.stdin.write(json.dumps({"quit": True}) + "\n")
            proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _qwen_read(proc, timeout):
    box = queue.Queue(1)

    def reader():
        try:
            box.put(proc.stdout.readline())
        except Exception:
            box.put("")

    threading.Thread(target=reader, daemon=True).start()
    try:
        line = box.get(timeout=timeout)
    except queue.Empty:
        return None
    if not line or not line.strip():
        return None
    try:
        return json.loads(line)
    except Exception:
        return None


def qwen_worker_start(size):
    # Un seul demarrage a la fois : deux demandes simultanees ne doivent pas
    # lancer deux workers (le second garderait la VRAM sans etre utilise).
    with _QWEN_START_LOCK:
        return _qwen_worker_start(size)


def _qwen_worker_start(size):
    py = qwen_python()
    script = qwen_worker_script()
    if not script:
        return None, "Fichier du moteur Qwen3-TTS absent de cette version : reinstalle DebridAI."
    if not py:
        return None, ("Moteur Qwen3-TTS absent : ouvre Reglages > Lecture vocale et installe le "
                      "moteur (ou telecharge Qwen3-TTS), puis reessaie.")
    if not qwen_installed(size):
        return None, "Le modele Qwen3-TTS " + size + " n'est pas telecharge."
    if _QWEN["proc"] and _QWEN["proc"].poll() is None and _QWEN["size"] == size:
        return _QWEN["proc"], None
    qwen_worker_stop()
    _QWEN["manual_off"] = False
    _QWEN["starting"] = True
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # Les journaux du worker (bibliotheques, erreurs Python) vont dans un fichier :
    # stderr en pipe pourrait se bloquer, et DEVNULL cache la cause des echecs.
    err_path = DATA / "qwen_tts.log"
    try:
        err_handle = open(err_path, "w", encoding="utf-8", errors="replace")
    except OSError:
        err_handle = subprocess.DEVNULL
    try:
        # -P : retire le dossier du script (_MEI du lanceur PyInstaller) de sys.path,
        # sinon Python 3.12 importe le _ctypes.pyd de Python 3.11 du _MEI et echoue
        # avec 'Module use of python311.dll conflicts with this version of Python'.
        proc = subprocess.Popen([str(py), "-P", str(script), str(qwen_model_dir(size))],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=err_handle, text=True, encoding="utf-8",
                                errors="replace", env=env, creationflags=flags,
                                cwd=str(qwen_model_dir(size)))
    except Exception as exc:
        _QWEN["starting"] = False
        return None, "Lancement du moteur Qwen3-TTS impossible : " + str(exc)
    finally:
        if err_handle is not subprocess.DEVNULL:
            try:
                err_handle.close()
            except OSError:
                pass
    first = _qwen_read(proc, 240)
    if not first or not first.get("ready"):
        _QWEN["starting"] = False
        try:
            proc.kill()
        except Exception:
            pass
        try:
            lines = [line.strip() for line in err_path.read_text(encoding="utf-8", errors="replace").splitlines()
                     if line.strip()]
            if lines:
                log("qwen3-tts : echec du moteur : " + " | ".join(lines[-4:])[:1200])
        except OSError:
            pass
        return None, "Qwen3-TTS n'a pas pu demarrer : " + ((first or {}).get("error") or "delai depasse")
    with _QWEN["gen_lock"]:
        if TTS_ENGINE != "qwen3":
            # Retour a Kokoro pendant le chargement : on arrete le worker tout de suite.
            _QWEN["starting"] = False
            try:
                proc.kill()
            except Exception:
                pass
            return None, "Moteur Qwen3-TTS arrete (moteur de voix change)."
        _QWEN["proc"] = proc
        _QWEN["size"] = size
        _QWEN["starting"] = False
    return proc, None


def _qwen_kill(proc):
    """Arrete un worker bloque ou mort et l'oublie (hors gen_lock)."""
    try:
        proc.kill()
    except Exception:
        pass
    with _QWEN["gen_lock"]:
        if _QWEN["proc"] is proc:
            _QWEN["proc"] = None
            _QWEN["size"] = None


def qwen_preload():
    """Charge le moteur de voix (appel manuel ou premiere lecture)."""
    if not TTS_ENABLED or TTS_ENGINE != "qwen3" or _QWEN.get("manual_off"):
        _QWEN["starting"] = False
        return
    size = (QWEN_SIZE if qwen_installed(QWEN_SIZE)
            else next((s for s in QWEN_REPOS if qwen_installed(s)), None))
    if not size or not qwen_python():
        _QWEN["starting"] = False
        return
    if _QWEN["proc"] is not None and _QWEN["proc"].poll() is None and _QWEN["size"] == size:
        _QWEN["starting"] = False
        return
    started = time.time()
    proc, error = qwen_worker_start(size)
    if error:
        _QWEN["starting"] = False
        log("qwen3-tts : chargement impossible : " + str(error)[:200])
    else:
        log("qwen3-tts : moteur charge en " + str(round(time.time() - started, 1)) + " s")


def qwen_load_async():
    """Demarre le moteur de voix en tache de fond (bouton Charger)."""
    if not TTS_ENABLED or TTS_ENGINE != "qwen3":
        _QWEN["starting"] = False
        return
    _QWEN["manual_off"] = False
    _QWEN["starting"] = True

    def run():
        deadline = time.time() + 180
        while time.time() < deadline and llm_state().get("state") == "loading":
            time.sleep(0.5)
        try:
            qwen_preload()
        except Exception as exc:
            _QWEN["starting"] = False
            log("qwen3-tts : chargement impossible : " + repr(exc))
        finally:
            if _QWEN["proc"] is None or _QWEN["proc"].poll() is not None:
                _QWEN["starting"] = False
    threading.Thread(target=run, daemon=True, name="studio-voice").start()


def qwen_synthesize(text, lang="en", size=None, voice=None):
    size = size if size in QWEN_REPOS else (QWEN_SIZE if qwen_installed(QWEN_SIZE) else
                                             next((s for s in QWEN_REPOS if qwen_installed(s)), "0.6b"))
    spoken = tts_clean_text(text, lang)
    if not spoken:
        return None, "Rien a lire."
    lang_code = str(lang or "en").lower()[:2]
    language = QWEN_LANGUAGE.get(lang_code, "English")
    # Voix demandee (essai dans les reglages), sinon le reglage, sinon la voix de la langue.
    wanted = str(voice or "").strip().lower()
    if wanted not in QWEN_VOICE_NAMES:
        wanted = QWEN_VOICE if QWEN_VOICE in QWEN_VOICE_NAMES else ""
    speaker = QWEN_VOICE_NAMES[wanted] if wanted else QWEN_SPEAKER.get(lang_code, "Aiden")
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="debridai-qwen-")
    os.close(fd)
    try:
        reply = None
        for attempt in (0, 1):
            proc, error = qwen_worker_start(size)
            if error:
                return None, error
            timed_out = False
            with _QWEN["gen_lock"]:
                if _QWEN["proc"] is not proc or proc.poll() is not None:
                    reply = None
                else:
                    try:
                        proc.stdin.write(json.dumps({"text": spoken, "language": language,
                                                     "speaker": speaker, "out": path},
                                                    ensure_ascii=False) + "\n")
                        proc.stdin.flush()
                        reply = _qwen_read(proc, QWEN_TIMEOUT)
                        timed_out = reply is None
                    except (OSError, ValueError):
                        reply = None
            if reply is not None:
                break
            if timed_out:
                _qwen_kill(proc)
                log("qwen3-tts : delai depasse (" + str(len(spoken)) + " caracteres), moteur relance")
                return None, "Qwen3-TTS : le moteur n'a pas repondu a temps. Il a ete relance, reessaie."
            _qwen_kill(proc)
            if attempt == 1:
                return None, "Qwen3-TTS : le moteur s'est arrete."
        if not reply.get("ok"):
            return None, "Qwen3-TTS : " + (reply.get("error") or "pas de reponse")
        payload = Path(path).read_bytes()
        return payload, ""
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# MagpieTTS Multilingual 357M (nvidia/magpie_tts_multilingual_357m, GPU NVIDIA)
# --------------------------------------------------------------------------- #

MAGPIE_RUNTIME_URL = ("https://github.com/NVIDIA/NeMo-Speech.cpp/releases/download/"
                      "v0.4.0/nemo-speech-0.4.0-windows-x86_64-cuda.zip")
MAGPIE_LANG = {"en": "en-US", "fr": "fr-FR", "es": "es-ES", "de": "de-DE", "it": "it-IT",
               "vi": "vi-VN", "hi": "hi-IN", "ar": "ar-AE", "ko": "ko-KR", "pt": "pt-BR"}
MAGPIE_TIMEOUT = 180
_MAGPIE = {"proc": None, "starting": False,
           "progress": {"stage": "idle", "detail": "", "done_bytes": 0,
                        "total_bytes": 0, "error": ""},
           "lock": threading.Lock(), "start_lock": threading.Lock()}


def magpie_root():
    return MODELS_DIR / "tts" / "magpie"


def magpie_models_dir():
    return magpie_root() / "models"


def magpie_runtime_dir():
    return magpie_root() / "runtime"


def magpie_exe():
    rt = magpie_runtime_dir()
    if not rt.is_dir():
        return None
    for path in rt.glob("nemo-speech-*/bin/nemo-speech.exe"):
        if path.is_file():
            return path
    fixed = rt / "bin" / "nemo-speech.exe"
    return fixed if fixed.is_file() else None


def magpie_paths():
    """(gguf Magpie, dossier tokenizer, gguf NanoCodec) ou None."""
    base = magpie_models_dir() / "nvidia"
    if not base.is_dir():
        return None
    gguf = tok = codec = None
    for path in base.glob("magpie_tts_multilingual_357m/*/*.gguf"):
        if path.is_file():
            gguf = path
            tok = path.parent / "tokenizer"
            break
    for path in base.glob("nemo-nano-codec-*/*/*.gguf"):
        if path.is_file():
            codec = path
            break
    if not gguf or not codec or not tok.is_dir():
        return None
    return gguf, tok, codec


def magpie_installed():
    return magpie_exe() is not None and magpie_paths() is not None


def magpie_speaker_id(name):
    """Index numerique de la voix dans le checkpoint Magpie (v2607 : Aria=0 ... Sofia=4)."""
    key = str(name or "").strip().lower()
    paths = magpie_paths()
    if paths:
        try:
            for f in sorted(paths[1].glob("*.speakers.json")):
                data = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    for nm, idx in data.items():
                        if str(nm).strip().lower() == key and isinstance(idx, int):
                            return str(idx)
        except Exception:
            pass
    return str(MAGPIE_SPEAKER_IDS.get(key, 0))


def magpie_snapshot():
    with _MAGPIE["lock"]:
        return dict(_MAGPIE["progress"])


def _magpie_progress(**patch):
    with _MAGPIE["lock"]:
        _MAGPIE["progress"].update(patch)


def magpie_worker_alive():
    proc = _MAGPIE["proc"]
    return bool(proc is not None and proc.poll() is None)


def magpie_worker_stop():
    proc = _MAGPIE["proc"]
    _MAGPIE["proc"] = None
    if not proc:
        return
    try:
        proc.terminate()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def magpie_status():
    return {"installed": magpie_installed(), "runtime": magpie_exe() is not None,
            "models": magpie_paths() is not None, "loaded": magpie_worker_alive(),
            "loading": bool(_MAGPIE["starting"]), "voices": list(MAGPIE_VOICES.values()),
            "voice": MAGPIE_VOICE, "progress": magpie_snapshot()}


def magpie_ensure():
    """Installe NeMo-Speech.cpp et telecharge MagpieTTS 357M au premier usage."""
    rt = magpie_runtime_dir()
    rt.mkdir(parents=True, exist_ok=True)
    if magpie_exe() is None:
        _magpie_progress(stage="runtime", detail="NeMo-Speech.cpp CUDA (~520 Mo)",
                         done_bytes=0, total_bytes=0, error="")
        log("magpie-tts : telechargement du moteur NeMo-Speech.cpp")
        archive = rt / "nemo-speech.zip"
        done = 0
        try:
            with requests.get(MAGPIE_RUNTIME_URL, stream=True, timeout=(15, 120),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("Content-Length") or 0)
                _magpie_progress(total_bytes=total)
                with open(archive, "wb") as handle:
                    for chunk in resp.iter_content(1024 * 1024):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        done += len(chunk)
                        _magpie_progress(done_bytes=done)
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(rt)
        finally:
            try:
                archive.unlink()
            except OSError:
                pass
        if magpie_exe() is None:
            raise RuntimeError("nemo-speech.exe absent de l'archive telechargee")
        log("magpie-tts : moteur installe")
    if magpie_paths() is None:
        exe = magpie_exe()
        _magpie_progress(stage="model", detail="MagpieTTS 357M + NanoCodec (~800 Mo)",
                         done_bytes=0, total_bytes=0, error="")
        log("magpie-tts : telechargement du modele nvidia/magpie_tts_multilingual_357m")
        env = external_python_env()
        env["NEMO_SPEECH_MODEL_DIR"] = str(magpie_models_dir())
        env["PYTHONUTF8"] = "1"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run([str(exe), "--quiet", "pull", "magpie"], cwd=str(magpie_root()),
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=1800, env=env, creationflags=flags)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("telechargement du modele trop long") from exc
        if proc.returncode != 0 or magpie_paths() is None:
            lines = [line.strip() for line in ((proc.stderr or "") + "\n" + (proc.stdout or "")).splitlines()
                     if line.strip()]
            raise RuntimeError(lines[-1][:200] if lines else f"code {proc.returncode}")
        log("magpie-tts : modele telecharge")


def magpie_worker_start():
    """Demarre le serveur local NeMo-Speech (TTS Magpie) et attend qu'il soit pret."""
    with _MAGPIE["start_lock"]:
        if magpie_worker_alive():
            return _MAGPIE["proc"], None
        _MAGPIE["starting"] = True
        try:
            try:
                magpie_ensure()
            except Exception as exc:
                _magpie_progress(stage="error", error=str(exc) or exc.__class__.__name__)
                log("magpie-tts : installation impossible : " + repr(exc))
                return None, "MagpieTTS n'est pas installe : " + (str(exc) or exc.__class__.__name__)
            magpie_worker_stop()
            exe = magpie_exe()
            paths = magpie_paths()
            env = external_python_env()
            env["NEMO_SPEECH_MODEL_DIR"] = str(magpie_models_dir())
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            log_path = DATA / "magpie_tts.log"
            try:
                err_handle = open(log_path, "w", encoding="utf-8", errors="replace")
            except OSError:
                err_handle = subprocess.DEVNULL
            try:
                proc = subprocess.Popen([str(exe), "serve", "--host", "127.0.0.1",
                                         "--port", str(MAGPIE_PORT), "--tts-model", str(paths[0]),
                                         "--codec-model", str(paths[2]), "--tokenizer-dir", str(paths[1]),
                                         "--tts.threads", "4"],
                                        stdin=subprocess.DEVNULL, stdout=err_handle, stderr=err_handle,
                                        env=env, creationflags=flags, cwd=str(magpie_root()))
            except Exception as exc:
                return None, "Lancement du moteur MagpieTTS impossible : " + str(exc)
            finally:
                if err_handle is not subprocess.DEVNULL:
                    try:
                        err_handle.close()
                    except OSError:
                        pass
            deadline = time.time() + 90
            ready = False
            while time.time() < deadline:
                if proc.poll() is not None:
                    break
                try:
                    with urlreq.urlopen(f"http://127.0.0.1:{MAGPIE_PORT}/ready", timeout=1) as resp:
                        if resp.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.3)
            if not ready:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    lines = [line.strip() for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                             if line.strip()]
                    if lines:
                        log("magpie-tts : echec du moteur : " + " | ".join(lines[-5:])[:1400])
                except OSError:
                    pass
                return None, "MagpieTTS n'a pas pu demarrer (voir studio.log)."
            _MAGPIE["proc"] = proc
            _magpie_progress(stage="done", detail="", error="")
            log("magpie-tts : moteur charge sur le GPU")
            return proc, None
        finally:
            _MAGPIE["starting"] = False


def magpie_synthesize(text, lang="en", voice=None):
    """Renvoie (wav_bytes, erreur) via le serveur local NeMo-Speech."""
    spoken = tts_clean_text(text, lang)
    if not spoken:
        return None, "Rien a lire."
    code = str(lang or "en").lower()[:2]
    language = MAGPIE_LANG.get(code)
    if not language:
        return None, ("MagpieTTS ne lit pas le chinois ni le japonais : "
                      "choisis Qwen3-TTS dans Reglages > Lecture vocale.")
    proc, error = magpie_worker_start()
    if error:
        return None, error
    wanted = str(voice or "").strip().lower()
    if wanted not in MAGPIE_VOICES:
        wanted = MAGPIE_VOICE if MAGPIE_VOICE in MAGPIE_VOICES else ""
    name = MAGPIE_VOICES[wanted] if wanted else "Aria"
    body = json.dumps({"input": spoken, "language": language, "voice": magpie_speaker_id(name),
                       "response_format": "wav"}).encode("utf-8")
    req = urlreq.Request(f"http://127.0.0.1:{MAGPIE_PORT}/v1/audio/speech", data=body,
                         headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlreq.urlopen(req, timeout=MAGPIE_TIMEOUT) as resp:
            payload = resp.read()
        if not payload:
            return None, "MagpieTTS : audio vide."
        return payload, ""
    except Exception as exc:
        detail = str(exc)
        try:
            if hasattr(exc, "read"):
                raw = exc.read().decode("utf-8", "replace")
                data = json.loads(raw)
                detail = ((data.get("error") or {}).get("message") or raw)[:200]
        except Exception:
            pass
        log("magpie-tts : echec synthese : " + str(detail)[:300])
        return None, "MagpieTTS : " + detail


# --------------------------------------------------------------------------- #
# MOSS-TTS : studio audio separe et exclusif (aucun autre modele charge)
# --------------------------------------------------------------------------- #

MOSS_MODEL_REPO = "OpenMOSS-Team/MOSS-TTS-Local-Transformer-v1.5"
MOSS_CODEC_REPO = "OpenMOSS-Team/MOSS-Audio-Tokenizer-v2"
MOSS_MODEL_FILES = [
    (".gitattributes", 1570), ("README.md", 16442), ("__init__.py", 254),
    ("added_tokens.json", 790), ("chat_template.jinja", 4168), ("config.json", 10045),
    ("configuration_moss_tts.py", 7160), ("gpt2_decoder.py", 30896), ("merges.txt", 1671853),
    ("modeling_moss_tts.py", 26379), ("processing_moss_tts.py", 37496),
    ("processor_config.json", 210), ("qwen3_decoder.py", 25473),
    ("special_tokens_map.json", 394), ("tokenizer.json", 11423220),
    ("tokenizer_config.json", 5727), ("vocab.json", 2776833),
    ("model.safetensors", 9100859544),
]
MOSS_CODEC_FILES = [
    (".gitattributes", 2159), ("LICENSE", 11324), ("README.md", 12976), ("__init__.py", 52),
    ("config.json", 10166), ("configuration_moss_audio_tokenizer.py", 19772),
    ("model.safetensors.index.json", 191718),
    ("modeling_moss_audio_tokenizer.py", 105970),
    ("model-00001-of-00003.safetensors", 3978639168),
    ("model-00002-of-00003.safetensors", 3992738352),
    ("model-00003-of-00003.safetensors", 523681336),
]
MOSS_LANGS = {"": "", "zh": "Chinese", "yue": "Cantonese", "en": "English", "ar": "Arabic",
              "cs": "Czech", "da": "Danish", "nl": "Dutch", "fi": "Finnish", "fr": "French",
              "de": "German", "el": "Greek", "he": "Hebrew", "hi": "Hindi", "hu": "Hungarian",
              "it": "Italian", "ja": "Japanese", "ko": "Korean", "mk": "Macedonian",
              "ms": "Malay", "fa": "Persian", "pl": "Polish", "pt": "Portuguese",
              "ro": "Romanian", "ru": "Russian", "es": "Spanish", "sw": "Swahili",
              "sv": "Swedish", "tl": "Tagalog", "th": "Thai", "tr": "Turkish", "vi": "Vietnamese"}
MOSS_VQ = (12,)
MOSS_MAX_TEXT = 5000
MOSS_REF_MAX = 25 * 1024 * 1024
MOSS_TIMEOUT = 600


def moss_root():
    return MODELS_DIR / "moss"


def moss_runtime_dir():
    return moss_root() / "runtime"


def moss_model_dir():
    return moss_root() / "models" / "tts-local-v1.5"


def moss_codec_dir():
    return moss_root() / "models" / "audio-tokenizer-v2"


def moss_python():
    py = moss_runtime_dir() / "venv" / "Scripts" / "python.exe"
    return py if py.is_file() else None


def moss_data_dir():
    folder = DATA / "moss"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def moss_outputs_dir():
    folder = moss_data_dir() / "outputs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def moss_refs_dir():
    folder = moss_data_dir() / "refs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def moss_total_bytes():
    return sum(size for _, size in MOSS_MODEL_FILES) + sum(size for _, size in MOSS_CODEC_FILES)


_MOSS = {"proc": None, "loaded": False, "starting": False, "active": False, "error": "",
         "gen_lock": threading.Lock()}
_MOSS_START_LOCK = threading.Lock()
_MOSS_LOCK = threading.Lock()
_MOSS_CANCEL = threading.Event()
_MOSS_HIST_LOCK = threading.Lock()
_MOSS_STATE = {"running": False, "stage": "idle", "error": "", "detail": "",
               "done_bytes": 0, "total_bytes": 0, "file": "", "scope": "", "started": 0.0}


class _MossCancelled(Exception):
    pass


def moss_snapshot():
    with _MOSS_LOCK:
        return dict(_MOSS_STATE)


def moss_runtime_installed():
    runtime = moss_runtime_dir()
    return ((runtime / "venv" / "Scripts" / "python.exe").is_file()
            and (runtime / "ready.txt").is_file())


def moss_model_installed():
    model = moss_model_dir()
    codec = moss_codec_dir()
    need_model = ("config.json", "tokenizer.json", "tokenizer_config.json", "vocab.json",
                  "merges.txt", "processing_moss_tts.py", "modeling_moss_tts.py",
                  "configuration_moss_tts.py", "gpt2_decoder.py", "qwen3_decoder.py",
                  "processor_config.json", "model.safetensors")
    need_codec = ("config.json", "configuration_moss_audio_tokenizer.py",
                  "modeling_moss_audio_tokenizer.py", "model.safetensors.index.json",
                  "model-00001-of-00003.safetensors", "model-00002-of-00003.safetensors",
                  "model-00003-of-00003.safetensors")
    return (all((model / name).is_file() for name in need_model)
            and all((codec / name).is_file() for name in need_codec))


def moss_worker_script():
    for folder in (BUNDLE_DIR, APP_DIR, Path(__file__).resolve().parent):
        path = folder / "moss_worker.py"
        if path.is_file():
            return path
    return None


def moss_worker_alive():
    proc = _MOSS["proc"]
    return bool(proc is not None and proc.poll() is None)


def moss_status():
    return {"active": bool(_MOSS["active"]), "runtime": moss_runtime_installed(),
            "model": moss_model_installed(), "loaded": bool(_MOSS["loaded"] and moss_worker_alive()),
            "loading": bool(_MOSS["starting"]), "error": _MOSS["error"],
            "progress": moss_snapshot(), "model_name": "MOSS-TTS Local Transformer v1.5 (4B, 48 kHz stereo)",
            "mb": round(moss_total_bytes() / 1e6), "languages": list(MOSS_LANGS.keys()),
            "vq": list(MOSS_VQ)}


def moss_history_read():
    path = moss_data_dir() / "history.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def moss_history_write(items):
    path = moss_data_dir() / "history.json"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def moss_add_history(payload, meta, seconds):
    hid = f"moss-{int(time.time() * 1000)}-{secrets.token_hex(3)}"
    (moss_outputs_dir() / (hid + ".wav")).write_bytes(payload)
    entry = {"id": hid, "kind": str(meta.get("kind") or "tts"),
             "text": str(meta.get("text") or "")[:400],
             "language": str(meta.get("language") or ""), "clone": bool(meta.get("clone")),
             "ref_name": str(meta.get("ref_name") or "")[:120],
             "steps": int(meta.get("steps") or 0),
             "lines": int(meta.get("lines") or 0),
             "seconds": round(float(seconds or 0), 2), "created": time.time()}
    with _MOSS_HIST_LOCK:
        items = moss_history_read()
        items.insert(0, entry)
        keep = items[:120]
        for old in items[120:]:
            try:
                (moss_outputs_dir() / (str(old.get("id") or "") + ".wav")).unlink()
            except OSError:
                pass
        moss_history_write(keep)
    return entry


def moss_delete_history(hid):
    hid = re.sub(r"[^0-9A-Za-z_-]", "", str(hid or ""))
    if not hid:
        return False
    with _MOSS_HIST_LOCK:
        items = moss_history_read()
        keep = [item for item in items if item.get("id") != hid]
        found = len(keep) != len(items)
        moss_history_write(keep)
    try:
        (moss_outputs_dir() / (hid + ".wav")).unlink()
    except OSError:
        pass
    return found


def moss_clear_history():
    with _MOSS_HIST_LOCK:
        items = moss_history_read()
        moss_history_write([])
    for item in items:
        try:
            (moss_outputs_dir() / (str(item.get("id") or "") + ".wav")).unlink()
        except OSError:
            pass


def moss_save_ref(name, data_b64):
    data_b64 = str(data_b64 or "")
    if data_b64.startswith("data:") and "," in data_b64:
        data_b64 = data_b64.split(",", 1)[1]
    try:
        raw = base64.b64decode(data_b64, validate=False)
    except Exception:
        return None, "audio de reference invalide"
    if not raw:
        return None, "audio de reference vide"
    if len(raw) > MOSS_REF_MAX:
        return None, "audio de reference trop lourd (25 Mo max)"
    clean_name = Path(str(name or "voix.wav")).name[:120]
    ext = Path(clean_name).suffix.lower()
    if ext not in (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".webm"):
        ext = ".wav"
        clean_name = clean_name + ".wav"
    rid = f"ref-{int(time.time() * 1000)}-{secrets.token_hex(3)}"
    (moss_refs_dir() / (rid + ext)).write_bytes(raw)
    (moss_refs_dir() / (rid + ".json")).write_text(
        json.dumps({"name": clean_name}, ensure_ascii=False), encoding="utf-8")
    return {"ref": rid, "name": clean_name}, ""


def moss_ref_resolve(rid):
    rid = re.sub(r"[^0-9A-Za-z_-]", "", str(rid or ""))
    if not rid:
        return None, ""
    folder = moss_refs_dir()
    name = ""
    try:
        name = str(json.loads((folder / (rid + ".json")).read_text(encoding="utf-8")).get("name") or "")
    except Exception:
        name = ""
    for path in folder.glob(rid + ".*"):
        if path.suffix.lower() != ".json" and path.is_file():
            return path, name
    return None, name


def moss_enter():
    """Mode exclusif : arrete le LLM, la voix Qwen, Kokoro et la dictee."""
    with _MOSS_LOCK:
        already = _MOSS["active"]
        _MOSS["active"] = True
    if already:
        return moss_status()
    try:
        stop_llm()
    except Exception:
        pass
    _QWEN["manual_off"] = True
    _QWEN["starting"] = False
    try:
        qwen_worker_stop()
    except Exception:
        pass
    try:
        with _TTS["load_lock"]:
            _TTS["engine"] = None
    except Exception:
        pass
    try:
        with _stt["lock"]:
            _stt["recognizer"] = None
    except Exception:
        pass
    try:
        canary_worker_stop()
    except Exception:
        pass
    try:
        diar_worker_stop()
    except Exception:
        pass
    try:
        magpie_worker_stop()
    except Exception:
        pass
    try:
        plex_worker_stop()
        _PLEX["starting"] = False
        _PLEX["active"] = False
    except Exception:
        pass
    gc.collect()
    log("moss-tts : mode exclusif active (modeles DebridAI decharges)")
    return moss_status()


def moss_leave():
    """Quitte le studio : arrete MOSS-TTS. Le LLM reste decharge."""
    moss_worker_stop()
    _MOSS["starting"] = False
    se_worker_stop()
    _SE["starting"] = False
    mt_worker_stop()
    with _MOSS_LOCK:
        was = _MOSS["active"]
        _MOSS["active"] = False
        _MOSS["error"] = ""
    if was:
        log("moss-tts : mode exclusif quitte (moteur MOSS decharge)")
    return moss_status()


def moss_worker_stop():
    proc = _MOSS["proc"]
    _MOSS["proc"] = None
    _MOSS["loaded"] = False
    if not proc:
        return
    try:
        proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
        proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def moss_worker_start():
    with _MOSS_START_LOCK:
        return _moss_worker_start()


def _moss_worker_start():
    py = moss_python()
    script = moss_worker_script()
    if not script:
        return None, "Fichier du moteur MOSS-TTS absent de cette version : reinstalle DebridAI."
    if not py or not moss_runtime_installed():
        return None, "Le moteur MOSS-TTS n'est pas installe."
    if not moss_model_installed():
        return None, "Le modele MOSS-TTS n'est pas telecharge."
    if moss_worker_alive() and _MOSS["loaded"]:
        return _MOSS["proc"], None
    # Un seul modele MOSS sur le GPU : on libere le generateur d'effets sonores.
    se_worker_stop()
    _SE["starting"] = False
    moss_worker_stop()
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_path = DATA / "moss_tts.log"
    try:
        err_handle = open(log_path, "w", encoding="utf-8", errors="replace")
    except OSError:
        err_handle = subprocess.DEVNULL
    try:
        proc = subprocess.Popen([str(py), "-P", str(script), str(moss_model_dir()),
                                 str(moss_codec_dir())],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=err_handle, text=True, encoding="utf-8",
                                errors="replace", env=env, creationflags=flags,
                                cwd=str(moss_root()))
    except Exception as exc:
        return None, "Lancement du moteur MOSS-TTS impossible : " + str(exc)
    finally:
        if err_handle is not subprocess.DEVNULL:
            try:
                err_handle.close()
            except OSError:
                pass
    first = _qwen_read(proc, 600)
    if not first or not first.get("ready"):
        try:
            proc.kill()
        except Exception:
            pass
        try:
            lines = [line.strip() for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                     if line.strip()]
            if lines:
                log("moss-tts : echec du moteur : " + " | ".join(lines[-5:])[:1400])
        except OSError:
            pass
        return None, "MOSS-TTS n'a pas pu demarrer : " + ((first or {}).get("error") or "delai depasse")
    if not _MOSS["active"]:
        # L'utilisateur a quitte l'onglet pendant le chargement.
        try:
            proc.kill()
        except Exception:
            pass
        return None, "Chargement annule (onglet MOSS-TTS quitte)."
    _MOSS["proc"] = proc
    _MOSS["loaded"] = True
    return proc, None


def moss_load_async():
    if _MOSS["starting"]:
        return False, "Chargement deja en cours."
    if moss_worker_alive() and _MOSS["loaded"]:
        return True, ""
    _MOSS["starting"] = True
    _MOSS["error"] = ""

    def run():
        started = time.time()
        try:
            proc, error = moss_worker_start()
            if error:
                _MOSS["error"] = error
                log("moss-tts : chargement impossible : " + str(error)[:300])
            else:
                log("moss-tts : moteur charge en " + str(round(time.time() - started, 1)) + " s")
        except Exception as exc:
            _MOSS["error"] = f"{type(exc).__name__}: {exc}"
            log("moss-tts : chargement impossible : " + repr(exc))
        finally:
            _MOSS["starting"] = False

    threading.Thread(target=run, daemon=True, name="moss-load").start()
    return True, ""


def moss_synthesize(text, language="", ref_path=None, tokens=None, n_vq=12,
                    lines=None, refs=None, timeout=None):
    proc, error = moss_worker_start()
    if error:
        return None, error
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="debridai-moss-")
    os.close(fd)
    try:
        reply = None
        wait_s = float(timeout) if timeout else float(MOSS_TIMEOUT)
        with _MOSS["gen_lock"]:
            if not moss_worker_alive() or _MOSS["proc"] is not proc:
                return None, "MOSS-TTS : le moteur s'est arrete."
            try:
                if lines:
                    payload = {"op": "dialogue", "lines": lines, "refs": refs or {}, "out": path,
                               "language": MOSS_LANGS.get(language, "") or None}
                else:
                    payload = {"op": "speak", "text": text, "out": path,
                               "language": MOSS_LANGS.get(language, "") or None,
                               "ref": str(ref_path) if ref_path else None,
                               "tokens": tokens, "n_vq": n_vq}
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                reply = _qwen_read(proc, wait_s)
            except (OSError, ValueError):
                reply = None
        if reply is None:
            moss_worker_stop()
            return None, "MOSS-TTS n'a pas repondu a temps : le moteur a ete decharge, reessaie."
        if not reply.get("ok"):
            return None, "MOSS-TTS : " + (reply.get("error") or "pas de reponse")
        payload = Path(path).read_bytes()
        return {"wav": payload, "seconds": float(reply.get("seconds") or 0),
                "sr": int(reply.get("sr") or 24000),
                "lines": int(reply.get("lines") or 0)}, ""
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def start_moss_install():
    with _MOSS_LOCK:
        if _MOSS_STATE["running"]:
            return None, "Une installation ou un telechargement est deja en cours."
        if moss_runtime_installed():
            return dict(_MOSS_STATE), ""
        _MOSS_CANCEL.clear()
        _MOSS_STATE.update({"running": True, "stage": "runtime", "error": "",
                            "detail": "preparation", "done_bytes": 0, "total_bytes": 0,
                            "file": "", "scope": "runtime", "started": time.time()})
    threading.Thread(target=_moss_install_worker, daemon=True, name="moss-install").start()
    return moss_snapshot(), ""


def _moss_install_worker():
    runtime = moss_runtime_dir()
    try:
        runtime.mkdir(parents=True, exist_ok=True)
        uv = runtime / "uv.exe"
        if not uv.is_file():
            with _MOSS_LOCK:
                _MOSS_STATE.update({"stage": "runtime", "detail": "telechargement de l'outil d'installation"})
            url = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
            archive = runtime / "uv.zip"
            with requests.get(url, stream=True, timeout=(10, 120),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(archive, "wb") as handle:
                    for chunk in resp.iter_content(262144):
                        if _MOSS_CANCEL.is_set():
                            raise _MossCancelled()
                        if chunk:
                            handle.write(chunk)
            with zipfile.ZipFile(archive) as zf:
                member = next((name for name in zf.namelist() if name.lower().endswith("uv.exe")), None)
                if not member:
                    raise RuntimeError("uv.exe absent de l'archive")
                uv.write_bytes(zf.read(member))
            try:
                archive.unlink()
            except OSError:
                pass
        env = external_python_env()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["UV_PYTHON_INSTALL_DIR"] = str(runtime / "python")
        env["UV_CACHE_DIR"] = str(moss_data_dir() / "uvcache")
        with _MOSS_LOCK:
            _MOSS_STATE.update({"stage": "runtime", "detail": "Python 3.12"})
        _qwen_run([uv, "venv", "--python", "3.12", runtime / "venv"], env, 900)
        py = runtime / "venv" / "Scripts" / "python.exe"
        with _MOSS_LOCK:
            _MOSS_STATE.update({"stage": "runtime", "detail": "PyTorch CUDA (plusieurs Go)"})
        _qwen_run([uv, "pip", "install", "--python", py, "--index-url",
                   "https://download.pytorch.org/whl/cu128", "torch==2.9.1", "torchaudio==2.9.1"],
                  env, 5400)
        with _MOSS_LOCK:
            _MOSS_STATE.update({"stage": "runtime", "detail": "dependances MOSS-TTS"})
        _qwen_run([uv, "pip", "install", "--python", py, "torchcodec==0.8.1",
                   "transformers==5.0.0", "accelerate>=1.10.1", "safetensors==0.6.2",
                   "numpy==2.1.0", "orjson==3.11.4", "tqdm==4.67.1", "PyYAML==6.0.3",
                   "einops==0.8.1", "scipy==1.16.2", "librosa==0.11.0", "tiktoken==0.12.0",
                   "psutil", "ninja", "soundfile"], env, 3600)
        if not py.is_file():
            raise RuntimeError("python du runtime MOSS-TTS introuvable apres installation")
        (runtime / "ready.txt").write_text(APP_VERSION, encoding="utf-8")
        with _MOSS_LOCK:
            _MOSS_STATE.update({"running": False, "stage": "done", "detail": ""})
        log("moss-tts : moteur installe dans " + str(runtime))
    except _MossCancelled:
        with _MOSS_LOCK:
            _MOSS_STATE.update({"running": False, "stage": "cancelled", "detail": ""})
        log("moss-tts : installation du moteur annulee")
    except Exception as exc:
        with _MOSS_LOCK:
            _MOSS_STATE.update({"running": False, "stage": "error", "detail": "",
                                "error": str(exc) or exc.__class__.__name__})
        log("moss-tts : echec de l'installation du moteur " + repr(exc))


def start_moss_download():
    with _MOSS_LOCK:
        if _MOSS_STATE["running"]:
            return None, "Une installation ou un telechargement est deja en cours."
        if moss_model_installed():
            return dict(_MOSS_STATE), ""
        total = moss_total_bytes()
        _MOSS_CANCEL.clear()
        _MOSS_STATE.update({"running": True, "stage": "model", "error": "", "detail": "",
                            "done_bytes": 0, "total_bytes": total, "file": "",
                            "scope": "model", "started": time.time()})
    threading.Thread(target=_moss_download_worker, daemon=True, name="moss-download").start()
    return moss_snapshot(), ""


def _moss_download_worker():
    jobs = ([(MOSS_MODEL_REPO, moss_model_dir(), name, size) for name, size in MOSS_MODEL_FILES]
            + [(MOSS_CODEC_REPO, moss_codec_dir(), name, size) for name, size in MOSS_CODEC_FILES])
    try:
        for repo, folder, name, size in jobs:
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / name
            if target.is_file() and (not size or target.stat().st_size == size):
                with _MOSS_LOCK:
                    _MOSS_STATE["done_bytes"] += target.stat().st_size
                continue
            with _MOSS_LOCK:
                _MOSS_STATE["file"] = name
                _MOSS_STATE["detail"] = name
            part = target.with_name(target.name + ".part")
            url = HF_RESOLVE.format(repo=repo, path=up.quote(name))
            if size > 50_000_000:
                log("moss-tts : telechargement de " + name)
            with requests.get(url, stream=True, timeout=(15, 120),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(part, "wb") as handle:
                    for chunk in resp.iter_content(1024 * 1024):
                        if _MOSS_CANCEL.is_set():
                            raise _MossCancelled()
                        if not chunk:
                            continue
                        handle.write(chunk)
                        with _MOSS_LOCK:
                            _MOSS_STATE["done_bytes"] += len(chunk)
            part.replace(target)
        if not moss_model_installed():
            raise RuntimeError("fichiers MOSS-TTS absents apres telechargement")
        with _MOSS_LOCK:
            _MOSS_STATE.update({"running": False, "stage": "done", "file": "", "detail": ""})
        log("moss-tts : modele telecharge dans " + str(moss_root() / "models"))
    except _MossCancelled:
        for _repo, folder, name, _size in jobs:
            try:
                (folder / (name + ".part")).unlink()
            except OSError:
                pass
        with _MOSS_LOCK:
            _MOSS_STATE.update({"running": False, "stage": "cancelled", "file": "", "detail": ""})
        log("moss-tts : telechargement du modele annule")
    except Exception as exc:
        with _MOSS_LOCK:
            _MOSS_STATE.update({"running": False, "stage": "error", "file": "", "detail": "",
                                "error": str(exc) or exc.__class__.__name__})
        log("moss-tts : echec du telechargement " + repr(exc))


# MOSS-TTS-Nano (ONNX, CPU) : voix legere pour l'onglet Voix
# --------------------------------------------------------------------------- #

NANO_SHA = "dc75ef90620157bc73cd2950614c79b4eba3ee01"
NANO_SRC_URL = "https://codeload.github.com/OpenMOSS/MOSS-TTS-Nano/tar.gz/" + NANO_SHA
NANO_TTS_REPO = "OpenMOSS-Team/MOSS-TTS-Nano-100M-ONNX"
NANO_CODEC_REPO = "OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX"
NANO_TTS_FILES = [
    ("README.md", 6277), ("browser_poc_manifest.json", 503354),
    ("moss_tts_decode_step.onnx", 291483), ("moss_tts_global_shared.data", 440813568),
    ("moss_tts_local_cached_step.onnx", 53685), ("moss_tts_local_decoder.onnx", 49231),
    ("moss_tts_local_fixed_sampled_frame.onnx", 471262),
    ("moss_tts_local_shared.data", 229678080), ("moss_tts_prefill.onnx", 283305),
    ("tokenizer.model", 470897), ("tts_browser_onnx_meta.json", 4487),
]
NANO_CODEC_FILES = [
    ("README.md", 4892), ("codec_browser_onnx_meta.json", 17036),
    ("moss_audio_tokenizer_decode_full.onnx", 681902),
    ("moss_audio_tokenizer_decode_shared.data", 44198912),
    ("moss_audio_tokenizer_decode_step.onnx", 351400),
    ("moss_audio_tokenizer_encode.data", 44507136),
    ("moss_audio_tokenizer_encode.onnx", 815775),
]
NANO_TIMEOUT = 300


def nano_root():
    return MODELS_DIR / "moss" / "nano"


def nano_runtime_dir():
    return nano_root() / "runtime"


def nano_code_dir():
    return nano_root() / "code"


def nano_tts_dir():
    return MODELS_DIR / "moss" / "models" / "nano" / "MOSS-TTS-Nano-100M-ONNX"


def nano_codec_dir():
    return MODELS_DIR / "moss" / "models" / "nano" / "MOSS-Audio-Tokenizer-Nano-ONNX"


def nano_python():
    py = nano_runtime_dir() / "venv" / "Scripts" / "python.exe"
    return py if py.is_file() else None


def nano_total_bytes():
    return sum(size for _, size in NANO_TTS_FILES) + sum(size for _, size in NANO_CODEC_FILES)


def nano_runtime_installed():
    return ((nano_runtime_dir() / "venv" / "Scripts" / "python.exe").is_file()
            and (nano_runtime_dir() / "ready.txt").is_file()
            and (nano_code_dir() / "ort_cpu_runtime.py").is_file())


def nano_model_installed():
    return (all((nano_tts_dir() / name).is_file() for name, _ in NANO_TTS_FILES)
            and all((nano_codec_dir() / name).is_file() for name, _ in NANO_CODEC_FILES))


_NANO = {"proc": None, "loaded": False, "starting": False, "error": "", "voices": [],
         "gen_lock": threading.Lock()}
_NANO_LOCK = threading.Lock()
_NANO_START_LOCK = threading.Lock()
_NANO_CANCEL = threading.Event()
_NANO_STATE = {"running": False, "stage": "idle", "error": "", "detail": "",
               "done_bytes": 0, "total_bytes": 0, "file": "", "scope": "", "started": 0.0}


class _NanoCancelled(Exception):
    pass


def nano_snapshot():
    with _NANO_LOCK:
        return dict(_NANO_STATE)


def nano_worker_script():
    for folder in (BUNDLE_DIR, APP_DIR, Path(__file__).resolve().parent):
        path = folder / "nano_worker.py"
        if path.is_file():
            return path
    return None


def nano_worker_alive():
    proc = _NANO["proc"]
    return bool(proc is not None and proc.poll() is None)


_NANO_VOICES = []


def nano_manifest_voices():
    """Voix integrees lues dans le manifeste du modele (sans charger le worker)."""
    if _NANO_VOICES:
        return list(_NANO_VOICES)
    try:
        manifest = json.loads((nano_tts_dir() / "browser_poc_manifest.json").read_text(encoding="utf-8"))
        for item in manifest.get("builtin_voices") or []:
            name = str(item.get("voice") or "").strip()
            if name:
                _NANO_VOICES.append({"voice": name, "group": str(item.get("group") or ""),
                                     "display": str(item.get("display_name") or name)})
    except Exception:
        pass
    return list(_NANO_VOICES)


def nano_status():
    voices = list(_NANO["voices"]) or nano_manifest_voices()
    return {"runtime": nano_runtime_installed(), "model": nano_model_installed(),
            "installed": nano_runtime_installed() and nano_model_installed(),
            "loaded": bool(_NANO["loaded"] and nano_worker_alive()),
            "loading": bool(_NANO["starting"]), "error": _NANO["error"],
            "voices": [v["voice"] for v in voices],
            "voice_info": voices,
            "mb": round(nano_total_bytes() / 1e6), "progress": nano_snapshot()}


def nano_worker_stop():
    proc = _NANO["proc"]
    _NANO["proc"] = None
    _NANO["loaded"] = False
    if not proc:
        return
    try:
        proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
        proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _nano_worker_start():
    py = nano_python()
    script = nano_worker_script()
    if not script:
        return None, "Fichier du moteur MOSS-TTS-Nano absent de cette version : reinstalle DebridAI."
    if not nano_runtime_installed() or not nano_model_installed():
        return None, "Le moteur MOSS-TTS-Nano n'est pas installe."
    if nano_worker_alive() and _NANO["loaded"]:
        return _NANO["proc"], None
    nano_worker_stop()
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_path = DATA / "nano_tts.log"
    try:
        err_handle = open(log_path, "w", encoding="utf-8", errors="replace")
    except OSError:
        err_handle = subprocess.DEVNULL
    threads = max(2, min(8, (os.cpu_count() or 4) - 2))
    try:
        proc = subprocess.Popen([str(py), "-P", str(script), str(nano_code_dir()), str(nano_tts_dir()), str(threads)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=err_handle, text=True, encoding="utf-8",
                                errors="replace", env=env, creationflags=flags,
                                cwd=str(nano_root()))
    except Exception as exc:
        return None, "Lancement du moteur MOSS-TTS-Nano impossible : " + str(exc)
    finally:
        if err_handle is not subprocess.DEVNULL:
            try:
                err_handle.close()
            except OSError:
                pass
    first = _qwen_read(proc, 240)
    if not first or not first.get("ready"):
        try:
            proc.kill()
        except Exception:
            pass
        return None, "MOSS-TTS-Nano n'a pas pu demarrer : " + ((first or {}).get("error") or "delai depasse")
    _NANO["proc"] = proc
    _NANO["loaded"] = True
    _NANO["voices"] = list(first.get("voices") or [])
    _NANO["error"] = ""
    return proc, None


def nano_worker_start():
    with _NANO_START_LOCK:
        return _nano_worker_start()


def nano_load_async():
    if _NANO["starting"] or nano_worker_alive():
        return False, ""
    _NANO["starting"] = True

    def run():
        try:
            proc, error = nano_worker_start()
            if error:
                _NANO["error"] = error
                log("moss-tts-nano : chargement impossible : " + str(error)[:300])
            else:
                log("moss-tts-nano : moteur charge (CPU)")
        except Exception as exc:
            _NANO["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            _NANO["starting"] = False

    threading.Thread(target=run, daemon=True, name="nano-load").start()
    return True, ""


def nano_synthesize(text, voice=None, ref_path=None):
    proc, error = nano_worker_start()
    if error:
        return None, error
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="debridai-nano-")
    os.close(fd)
    try:
        reply = None
        with _NANO["gen_lock"]:
            if not nano_worker_alive() or _NANO["proc"] is not proc:
                return None, "MOSS-TTS-Nano : le moteur s'est arrete."
            try:
                proc.stdin.write(json.dumps({
                    "op": "speak", "text": text, "out": path,
                    "voice": voice or "Ava",
                    "ref": str(ref_path) if ref_path else None}, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                reply = _qwen_read(proc, NANO_TIMEOUT)
            except (OSError, ValueError):
                reply = None
        if reply is None:
            nano_worker_stop()
            return None, "MOSS-TTS-Nano n'a pas repondu a temps : le moteur a ete decharge, reessaie."
        if not reply.get("ok"):
            return None, "MOSS-TTS-Nano : " + (reply.get("error") or "pas de reponse")
        return {"wav": Path(path).read_bytes(), "seconds": float(reply.get("seconds") or 0),
                "sr": int(reply.get("sr") or 48000)}, ""
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def start_nano_install():
    with _NANO_LOCK:
        if _NANO_STATE["running"]:
            return None, "Une installation ou un telechargement est deja en cours."
        if nano_runtime_installed():
            return dict(_NANO_STATE), ""
        _NANO_CANCEL.clear()
        _NANO_STATE.update({"running": True, "stage": "runtime", "error": "",
                            "detail": "preparation", "done_bytes": 0, "total_bytes": 0,
                            "file": "", "scope": "runtime", "started": time.time()})
    threading.Thread(target=_nano_install_worker, daemon=True, name="nano-install").start()
    return nano_snapshot(), ""


def _nano_install_worker():
    runtime = nano_runtime_dir()
    code = nano_code_dir()
    try:
        runtime.mkdir(parents=True, exist_ok=True)
        code.mkdir(parents=True, exist_ok=True)
        uv = runtime / "uv.exe"
        moss_uv = moss_runtime_dir() / "uv.exe"
        if not uv.is_file() and moss_uv.is_file():
            shutil.copyfile(moss_uv, uv)
        if not uv.is_file():
            url = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
            archive = runtime / "uv.zip"
            with requests.get(url, stream=True, timeout=(10, 120),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(archive, "wb") as handle:
                    for chunk in resp.iter_content(262144):
                        if _NANO_CANCEL.is_set():
                            raise _NanoCancelled()
                        if chunk:
                            handle.write(chunk)
            with zipfile.ZipFile(archive) as zf:
                member = next((name for name in zf.namelist() if name.lower().endswith("uv.exe")), None)
                if not member:
                    raise RuntimeError("uv.exe absent de l'archive")
                uv.write_bytes(zf.read(member))
            try:
                archive.unlink()
            except OSError:
                pass
        env = external_python_env()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        moss_py_dir = moss_runtime_dir() / "python"
        env["UV_PYTHON_INSTALL_DIR"] = str(moss_py_dir if moss_py_dir.is_dir() else runtime / "python")
        env["UV_CACHE_DIR"] = str(moss_data_dir() / "uvcache")
        py = runtime / "venv" / "Scripts" / "python.exe"
        if not py.is_file():
            with _NANO_LOCK:
                _NANO_STATE.update({"stage": "runtime", "detail": "Python 3.12"})
            _qwen_run([uv, "venv", "--python", "3.12", runtime / "venv"], env, 900)
        with _NANO_LOCK:
            _NANO_STATE.update({"stage": "runtime", "detail": "PyTorch CPU et onnxruntime"})
        _qwen_run([uv, "pip", "install", "--python", py, "--index-url",
                   "https://download.pytorch.org/whl/cpu", "torch==2.9.0", "torchaudio==2.9.0"], env, 3600)
        _qwen_run([uv, "pip", "install", "--python", py, "onnxruntime>=1.20.0", "numpy>=1.24,<2.3",
                   "sentencepiece==0.2.3", "soundfile==0.13.1"], env, 1800)
        with _NANO_LOCK:
            _NANO_STATE.update({"stage": "runtime", "detail": "code du modele MOSS-TTS-Nano"})
        archive = runtime / "moss-tts-nano.tar.gz"
        with requests.get(NANO_SRC_URL, stream=True, timeout=(15, 120),
                          headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
            resp.raise_for_status()
            with open(archive, "wb") as handle:
                for chunk in resp.iter_content(262144):
                    if _NANO_CANCEL.is_set():
                        raise _NanoCancelled()
                    if chunk:
                        handle.write(chunk)
        prefix = "MOSS-TTS-Nano-" + NANO_SHA + "/"
        extracted = False
        with tarfile.open(archive, "r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile() or not member.name.startswith(prefix):
                    continue
                rel = member.name[len(prefix):]
                target = code / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                data = tf.extractfile(member)
                if data is not None:
                    target.write_bytes(data.read())
                    extracted = True
        try:
            archive.unlink()
        except OSError:
            pass
        if not extracted or not (code / "ort_cpu_runtime.py").is_file():
            raise RuntimeError("code MOSS-TTS-Nano absent de l'archive")
        if not py.is_file():
            raise RuntimeError("python du runtime MOSS-TTS-Nano introuvable apres installation")
        (runtime / "ready.txt").write_text(APP_VERSION, encoding="utf-8")
        with _NANO_LOCK:
            _NANO_STATE.update({"running": False, "stage": "done", "detail": ""})
        log("moss-tts-nano : moteur installe dans " + str(runtime))
    except _NanoCancelled:
        with _NANO_LOCK:
            _NANO_STATE.update({"running": False, "stage": "cancelled", "detail": ""})
        log("moss-tts-nano : installation du moteur annulee")
    except Exception as exc:
        with _NANO_LOCK:
            _NANO_STATE.update({"running": False, "stage": "error", "detail": "",
                                "error": str(exc) or exc.__class__.__name__})
        log("moss-tts-nano : echec de l'installation du moteur " + repr(exc))


def start_nano_download():
    with _NANO_LOCK:
        if _NANO_STATE["running"]:
            return None, "Une installation ou un telechargement est deja en cours."
        if nano_model_installed():
            return dict(_NANO_STATE), ""
        _NANO_CANCEL.clear()
        _NANO_STATE.update({"running": True, "stage": "model", "error": "", "detail": "",
                            "done_bytes": 0, "total_bytes": nano_total_bytes(), "file": "",
                            "scope": "model", "started": time.time()})
    threading.Thread(target=_nano_download_worker, daemon=True, name="nano-download").start()
    return nano_snapshot(), ""


def _nano_download_worker():
    jobs = ([(NANO_TTS_REPO, nano_tts_dir(), name, size) for name, size in NANO_TTS_FILES]
            + [(NANO_CODEC_REPO, nano_codec_dir(), name, size) for name, size in NANO_CODEC_FILES])
    try:
        for repo, folder, name, size in jobs:
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / name
            if target.is_file() and (not size or target.stat().st_size == size):
                with _NANO_LOCK:
                    _NANO_STATE["done_bytes"] += target.stat().st_size
                continue
            with _NANO_LOCK:
                _NANO_STATE["file"] = name
                _NANO_STATE["detail"] = name
            part = target.with_name(target.name + ".part")
            url = HF_RESOLVE.format(repo=repo, path=up.quote(name))
            with requests.get(url, stream=True, timeout=(15, 120),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(part, "wb") as handle:
                    for chunk in resp.iter_content(1024 * 1024):
                        if _NANO_CANCEL.is_set():
                            raise _NanoCancelled()
                        if not chunk:
                            continue
                        handle.write(chunk)
                        with _NANO_LOCK:
                            _NANO_STATE["done_bytes"] += len(chunk)
            part.replace(target)
        if not nano_model_installed():
            raise RuntimeError("fichiers MOSS-TTS-Nano absents apres telechargement")
        with _NANO_LOCK:
            _NANO_STATE.update({"running": False, "stage": "done", "file": "", "detail": ""})
        log("moss-tts-nano : modele telecharge (0,76 Go)")
    except _NanoCancelled:
        for _repo, folder, name, _size in jobs:
            try:
                (folder / (name + ".part")).unlink()
            except OSError:
                pass
        with _NANO_LOCK:
            _NANO_STATE.update({"running": False, "stage": "cancelled", "file": "", "detail": ""})
    except Exception as exc:
        with _NANO_LOCK:
            _NANO_STATE.update({"running": False, "stage": "error", "file": "", "detail": "",
                                "error": str(exc) or exc.__class__.__name__})
        log("moss-tts-nano : echec du telechargement " + repr(exc))


# --------------------------------------------------------------------------- #
# Pocket TTS et ZONOS3-Mini (llama.cpp, clonage de voix, GPU si NVIDIA)
# --------------------------------------------------------------------------- #

TTSLLAMA_URL = "https://github.com/ggml-org/llama.cpp/releases/download/b13689/"
TTSLLAMA_CUDA = ["llama-b13689-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip"]
TTSLLAMA_CPU = ["llama-b13689-bin-win-cpu-x64.zip"]
POCKET_REPO = "EryriLabs/pocket-tts-GGUF"
# Langue -> (modele, mmproj, taille modele, taille mmproj) dans EryriLabs/pocket-tts-GGUF.
POCKET_PACKS = {
    "fr": ("french/pocket-tts-french.gguf", "french/mmproj-pocket-tts-french.gguf", 612681760, 59858080),
    "en": ("pocket-tts-en.gguf", "mmproj-pocket-tts-en.gguf", 159390816, 59858080),
    "es": ("spanish/pocket-tts-spanish.gguf", "spanish/mmproj-pocket-tts-spanish.gguf", 159392320, 59858080),
}
POCKET_PORTS = {"fr": 9975, "en": 9977, "es": 9978}
ZONOS_REPO = "ggml-org/ZONOS3-Mini-GGUF"
ZONOS_FILES = [("ZONOS3-Mini-Q8_0.gguf", 854726208),
               ("mmproj-ZONOS3-Mini-F32.gguf", 1142502880)]
ZONOS_PORT = 9976
ZONOS_VOICES = ["Savannah_en-American_F_1", "Ananya_hi_F_1", "Arjun_hi_M_1", "Chaitanya_te_M_1",
                "Cillian_en-Irish_M_1", "Gaspard_fr_M_1", "Ginevra_it_F_1", "Haoran_zh-energetic_M_1",
                "Imogen_en-British_F_1", "Jett_en-energetic_M_1", "Leonor_pt_F_1", "Liesel_de_F_1",
                "Lorenzo_it_M_1", "Meilin_zh-energetic_F_1", "Minjun_ko_M_1", "Morgana_en-witch_F_1",
                "Rodrigo_es_M_1", "Rupert_en-British_M_1", "Sakura_en-anime_F_1", "Seoyeon_ko_F_1",
                "Sravya_te_F_1", "Thaddeus_en-announcervoice_M_1", "Thiago_pt_M_1",
                "Willow_en-asrm_F_1", "Wolfgang_de_M_1", "Wyatt_en-American_M_1", "Ximena_es_F_1"]
ZONOS_DEFAULT_VOICE = {"fr": "Gaspard_fr_M_1", "es": "Ximena_es_F_1", "de": "Liesel_de_F_1",
                       "it": "Ginevra_it_F_1", "pt": "Leonor_pt_F_1", "hi": "Ananya_hi_F_1",
                       "te": "Sravya_te_F_1", "ko": "Seoyeon_ko_F_1", "zh": "Haoran_zh-energetic_M_1"}
TTSLLAMA_TIMEOUT = 180
_TTSLLAMA = {"pocket": {"proc": None, "pack": "", "starting": False, "error": "",
                       "gen_lock": threading.Lock()},
             "zonos3": {"proc": None, "pack": "", "starting": False, "error": "",
                        "gen_lock": threading.Lock()}}
_TTSLLAMA_STATE = {
    "pocket": {"running": False, "stage": "idle", "error": "", "detail": "",
               "done_bytes": 0, "total_bytes": 0, "file": "", "scope": "", "started": 0.0},
    "zonos3": {"running": False, "stage": "idle", "error": "", "detail": "",
               "done_bytes": 0, "total_bytes": 0, "file": "", "scope": "", "started": 0.0},
}
_TTSLLAMA_LOCK = threading.Lock()
_TTSLLAMA_START = threading.Lock()


def _ttsllama_snapshot(engine):
    with _TTSLLAMA_LOCK:
        return dict(_TTSLLAMA_STATE[engine])


def _ttsllama_update(engine, **values):
    with _TTSLLAMA_LOCK:
        _TTSLLAMA_STATE[engine].update(values)


def _ttsllama_alive(engine):
    proc = _TTSLLAMA[engine]["proc"]
    return bool(proc is not None and proc.poll() is None)


def _ttsllama_kill(engine):
    proc = _TTSLLAMA[engine]["proc"]
    _TTSLLAMA[engine]["proc"] = None
    _TTSLLAMA[engine]["pack"] = ""
    if not proc:
        return
    try:
        proc.terminate()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def ttsllama_stop(engine):
    engine = "zonos3" if engine == "zonos3" else "pocket"
    with _TTSLLAMA_START:
        _ttsllama_kill(engine)


def ttsllama_stop_all():
    for engine in ("pocket", "zonos3"):
        try:
            ttsllama_stop(engine)
        except Exception:
            pass


def ttsllama_dir():
    return MODELS_DIR / "tts" / "llama-tts"


def ttsllama_exe():
    path = ttsllama_dir() / "llama-server.exe"
    return path if path.is_file() else None


def ttsllama_runtime_installed():
    return ttsllama_exe() is not None and (ttsllama_dir() / "llama-tts.exe").is_file() \
        and (ttsllama_dir() / "ready.txt").is_file()


def pocket_dir():
    return MODELS_DIR / "tts" / "pocket"


def zonos_dir():
    return MODELS_DIR / "tts" / "zonos3"


def pocket_pack(lang):
    code = str(lang or "en").lower()[:2]
    return code if code in POCKET_PACKS else "en"


def pocket_pack_paths(pack):
    model, mmproj, _sm, _sp = POCKET_PACKS[pack]
    return pocket_dir() / os.path.basename(model), pocket_dir() / os.path.basename(mmproj)


def pocket_model_installed():
    for pack, (_model, _mmproj, sm, sp) in POCKET_PACKS.items():
        model, mmproj = pocket_pack_paths(pack)
        try:
            if not model.is_file() or model.stat().st_size != sm:
                return False
            if not mmproj.is_file() or mmproj.stat().st_size != sp:
                return False
        except OSError:
            return False
    return True


def pocket_total_bytes():
    return sum(sm + sp for _m, _p, sm, sp in POCKET_PACKS.values())


def pocket_status():
    runtime = ttsllama_runtime_installed()
    model = pocket_model_installed()
    return {"runtime": runtime, "model": model, "installed": runtime and model,
            "loaded": bool(_TTSLLAMA["pocket"]["proc"] is not None
                           and _TTSLLAMA["pocket"]["proc"].poll() is None),
            "loading": bool(_TTSLLAMA["pocket"]["starting"]),
            "error": _TTSLLAMA["pocket"]["error"], "voices": [],
            "mb": round(pocket_total_bytes() / 1e6), "progress": _ttsllama_snapshot("pocket")}


def zonos_model_installed():
    folder = zonos_dir()
    for name, size in ZONOS_FILES:
        path = folder / name
        try:
            if not path.is_file() or path.stat().st_size != size:
                return False
        except OSError:
            return False
    return True


def zonos_total_bytes():
    return sum(size for _name, size in ZONOS_FILES)


def zonos_status():
    runtime = ttsllama_runtime_installed()
    model = zonos_model_installed()
    return {"runtime": runtime, "model": model, "installed": runtime and model,
            "loaded": bool(_TTSLLAMA["zonos3"]["proc"] is not None
                           and _TTSLLAMA["zonos3"]["proc"].poll() is None),
            "loading": bool(_TTSLLAMA["zonos3"]["starting"]),
            "error": _TTSLLAMA["zonos3"]["error"], "voices": list(ZONOS_VOICES),
            "voice": ZONOS_VOICE, "mb": round((zonos_total_bytes() + 1) / 1e6),
            "progress": _ttsllama_snapshot("zonos3")}


def pocket_installed():
    return ttsllama_runtime_installed() and pocket_model_installed()


def zonos_installed():
    return ttsllama_runtime_installed() and zonos_model_installed()


def _ttsllama_models(engine):
    """Liste (repo, chemin distant, fichier local, taille attendue) a telecharger."""
    jobs = []
    if engine == "pocket":
        for pack in POCKET_PACKS:
            model, mmproj, sm, sp = POCKET_PACKS[pack]
            jobs.append((POCKET_REPO, model, os.path.basename(model), sm))
            jobs.append((POCKET_REPO, mmproj, os.path.basename(mmproj), sp))
        return jobs
    for name, size in ZONOS_FILES:
        jobs.append((ZONOS_REPO, name, name, size))
    return jobs


def _ttsllama_start(engine, lang="en"):
    """Demarre (ou reutilise) llama-server pour le moteur et la langue demandes."""
    with _TTSLLAMA_START:
        info = _TTSLLAMA[engine]
        if engine == "pocket":
            if not ttsllama_runtime_installed() or not pocket_model_installed():
                return None, "Pocket TTS n'est pas installe : onglet Voix, installe le moteur et telecharge le modele."
            pack = pocket_pack(lang)
            if _ttsllama_alive(engine) and info["pack"] == pack:
                return info["proc"], None
            model, mmproj = pocket_pack_paths(pack)
            port = POCKET_PORTS[pack]
        else:
            if not ttsllama_runtime_installed() or not zonos_model_installed():
                return None, "ZONOS3-Mini n'est pas installe : onglet Voix, installe le moteur et telecharge le modele."
            pack = ""
            if _ttsllama_alive(engine):
                return info["proc"], None
            model, mmproj = zonos_dir() / ZONOS_FILES[0][0], zonos_dir() / ZONOS_FILES[1][0]
            port = ZONOS_PORT
        _ttsllama_kill(engine)
        exe = ttsllama_exe()
        hw = detect_hardware()
        gpu = (hw.get("vendor") or "") == "nvidia"
        threads = max(2, min(8, (os.cpu_count() or 4) - 2))
        args = [str(exe), "--host", "127.0.0.1", "--port", str(port), "-m", str(model),
                "-mm", str(mmproj), "-ngl", "99" if gpu else "0", "-t", str(threads)]
        if not gpu:
            args.append("--no-mmproj-offload")
        env = external_python_env()
        env["PYTHONUTF8"] = "1"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        log_path = DATA / ("ttsllama-%s.log" % pack if pack else "ttsllama-zonos3.log")
        try:
            err_handle = open(log_path, "w", encoding="utf-8", errors="replace")
        except OSError:
            err_handle = subprocess.DEVNULL
        try:
            proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=err_handle,
                                    stderr=err_handle, env=env, creationflags=flags,
                                    cwd=str(ttsllama_dir()))
        except Exception as exc:
            return None, "Lancement du moteur de voix impossible : " + str(exc)
        finally:
            if err_handle is not subprocess.DEVNULL:
                try:
                    err_handle.close()
                except OSError:
                    pass
        deadline = time.time() + 90
        ready = False
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                with urlreq.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as resp:
                    if resp.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.3)
        if not ready:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                lines = [line.strip() for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                         if line.strip()]
                if lines:
                    log("voix %s : echec du moteur : %s" % (engine, " | ".join(lines[-4:])[:800]))
            except OSError:
                pass
            return None, "Le moteur de voix n'a pas pu demarrer (voir studio.log)."
        info["proc"] = proc
        info["pack"] = pack
        info["error"] = ""
        log("voix %s : moteur charge (%s)" % (engine, pack or "zonos3"))
        return proc, None


def _ttsllama_request(engine, lang, body):
    """Envoie une demande /tts au serveur du moteur et renvoie (wav_bytes, erreur)."""
    proc, error = _ttsllama_start(engine, lang)
    if error:
        return None, error
    port = ZONOS_PORT if engine == "zonos3" else POCKET_PORTS[pocket_pack(lang)]
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    with _TTSLLAMA[engine]["gen_lock"]:
        if not _ttsllama_alive(engine):
            return None, "Le moteur de voix s'est arrete : reessaie."
        req = urlreq.Request(f"http://127.0.0.1:{port}/tts", data=data,
                             headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlreq.urlopen(req, timeout=TTSLLAMA_TIMEOUT) as resp:
                payload = resp.read()
        except Exception as exc:
            detail = str(exc)
            try:
                if hasattr(exc, "read"):
                    detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            log("voix %s : echec synthese : %s" % (engine, str(detail)[:300]))
            return None, "Voix : " + str(detail)[:200]
    if not payload:
        return None, "Voix : audio vide."
    return payload, ""


def _tts_kweight(samples, rate):
    """Filtre K (ITU-R BS.1770) : deux biquades, pour un taux d'echantillonnage quelconque."""
    f0, g, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    a = 10 ** (g / 40.0)
    w0 = 2 * math.pi * f0 / rate
    al = math.sin(w0) / (2 * q)
    c = math.cos(w0)
    sa = math.sqrt(a)
    hs = [a * ((a + 1) + (a - 1) * c + 2 * sa * al), -2 * a * ((a - 1) + (a + 1) * c),
          a * ((a + 1) + (a - 1) * c - 2 * sa * al), (a + 1) - (a - 1) * c + 2 * sa * al,
          2 * ((a - 1) - (a + 1) * c), (a + 1) - (a - 1) * c - 2 * sa * al]
    b0, b1, b2, a1, a2 = hs[0], hs[1], hs[2], hs[4] / hs[3], hs[5] / hs[3]
    b0, b1, b2 = b0 / hs[3], b1 / hs[3], b2 / hs[3]
    x1 = x2 = y1 = y2 = 0.0
    mid = []
    ap = mid.append
    for v in samples:
        y = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, v, y1, y
        ap(y)
    f0, q = 38.13547087602444, 0.5003270373238773
    w0 = 2 * math.pi * f0 / rate
    al = math.sin(w0) / (2 * q)
    c = math.cos(w0)
    den = 1 + al
    b0, b1, b2 = (1 + c) / 2 / den, -(1 + c) / den, (1 + c) / 2 / den
    a1, a2 = -2 * c / den, (1 - al) / den
    x1 = x2 = y1 = y2 = 0.0
    out = []
    ap = out.append
    for v in mid:
        y = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, v, y1, y
        ap(y)
    return out


def _tts_lufs(samples, rate):
    """Volume percu (LUFS, ITU-R BS.1770) d'un signal mono 16 bits."""
    k = _tts_kweight([v / 32768.0 for v in samples], rate)
    n = len(k)
    if n <= 0:
        return -99.0
    block = int(round(rate * 0.4))
    step = int(round(rate * 0.1))
    if n < block:
        ms = sum(v * v for v in k) / n
        return -0.691 + 10 * math.log10(max(ms, 1e-12))
    powers = []
    for i in range(0, n - block + 1, step):
        seg = k[i:i + block]
        powers.append(sum(v * v for v in seg) / block)
    z = [-0.691 + 10 * math.log10(max(p, 1e-12)) for p in powers]
    abs_gate = [p for p, l in zip(powers, z) if l > -70.0]
    if not abs_gate:
        return -99.0
    rel = -0.691 + 10 * math.log10(sum(abs_gate) / len(abs_gate)) - 10.0
    gated = [p for p in abs_gate if -0.691 + 10 * math.log10(max(p, 1e-12)) > rel]
    if not gated:
        gated = abs_gate
    return -0.691 + 10 * math.log10(sum(gated) / len(gated))


def _tts_normalize_wav(payload, target_lufs=-19.0, peak_db=-1.0):
    """Uniformise le volume d'une phrase : coupe les silences et bruits de debut/fin,
    lisse les ecarts de niveau entre mots (gain doux +-9/+12 dB), puis cale le volume
    percu (LUFS) sur la cible avec un limiteur doux. Evite les phrases trop fortes ou trop faibles."""
    try:
        with wave.open(io.BytesIO(payload), "rb") as w:
            if w.getsampwidth() != 2 or w.getcomptype() != "NONE":
                return payload
            ch = w.getnchannels()
            rate = w.getframerate()
            samples = array.array("h")
            samples.frombytes(w.readframes(w.getnframes()))
        n = len(samples)
        if not n:
            return payload
        win = max(1, int(rate * 0.05)) * ch  # trames de 50 ms
        nfr = n // win
        if nfr < 2:
            return payload
        rms = []
        for i in range(nfr):
            seg = samples[i * win:(i + 1) * win]
            rms.append(math.sqrt(sum(v * v for v in seg) / len(seg)))
        ordered = sorted(rms)
        top = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
        if top <= 0:
            return payload
        gate_db = 20 * math.log10(top / 32768.0) - 26.0
        speech = [(20 * math.log10(max(r, 1) / 32768.0)) > gate_db for r in rms]
        if not any(speech):
            return payload
        sp_pow = [r * r for r, ok in zip(rms, speech) if ok]
        mean_db = 10 * math.log10(sum(sp_pow) / len(sp_pow) / (32768.0 ** 2))
        gain = []
        for r, ok in zip(rms, speech):
            if not ok:
                gain.append(0.0)
            else:
                gain.append(max(-9.0, min(12.0, mean_db - 20 * math.log10(max(r, 1) / 32768.0))))
        sm = []
        for i in range(nfr):
            lo = max(0, i - 3)
            hi = min(nfr, i + 4)
            sm.append(sum(gain[lo:hi]) / (hi - lo))
        first = next(i for i, ok in enumerate(speech) if ok)
        last = max(i for i, ok in enumerate(speech) if ok)
        a = max(0, (first - 3) * win)
        b = min(n, (last + 1 + 3) * win)
        total = (b - a) // ch
        out = array.array("h", [0] * total)
        ramp = max(1, int(rate * 0.01)) * ch
        for i in range(nfr):
            s0 = max(a, i * win)
            s1 = min(b, (i + 1) * win)
            if s0 >= s1:
                continue
            g = 10 ** (sm[i] / 20.0)
            for j in range(s0, s1):
                v = samples[j] * g
                k = j - a
                if k < ramp:
                    v *= k / ramp
                elif k >= (b - a) - ramp:
                    v *= ((b - a) - k) / ramp
                out[k] = max(-32768, min(32767, int(round(v))))
        cur = _tts_lufs(out, rate)
        if cur < -60.0:
            # Resultat anormal (silence seul) : on garde l'audio d'origine.
            return payload
        if cur > -70.0:
            g = 10 ** ((target_lufs - cur) / 20.0)
            ceil = 32768.0 * 10 ** (peak_db / 20.0)
            span = 32767.0 - ceil

            def _shape(v):
                x = v * g
                ax = abs(x)
                if ax <= ceil:
                    return max(-32768, min(32767, int(round(x))))
                y = ceil + span * math.tanh((ax - ceil) / span)
                return int(round(y if x > 0 else -y))

            out = array.array("h", (_shape(v) for v in out))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(ch)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(out.tobytes())
        return buf.getvalue()
    except Exception:
        return payload


def _wav_lufs(payload):
    try:
        with wave.open(io.BytesIO(payload), "rb") as w:
            if w.getsampwidth() != 2 or w.getcomptype() != "NONE":
                return 0.0
            rate = w.getframerate()
            samples = array.array("h")
            samples.frombytes(w.readframes(w.getnframes()))
        return _tts_lufs(samples, rate)
    except Exception:
        return 0.0


POCKET_SPEECH_MIN_LUFS = -58.0


def _pocket_ref_b64(ref_path):
    try:
        return base64.b64encode(Path(ref_path).read_bytes()).decode("ascii")
    except OSError:
        return ""


def pocket_synthesize(text, lang="en", ref_path=None):
    """Pocket TTS : clone l'audio de reference (obligatoire). Renvoie (wav_bytes, erreur)."""
    spoken = tts_clean_text(text, lang)
    if not spoken:
        return None, "Rien a lire."
    if not ttsllama_runtime_installed() or not pocket_model_installed():
        return None, "Pocket TTS n'est pas installe : onglet Voix, installe le moteur et telecharge le modele."
    ref_b64 = _pocket_ref_b64(ref_path) if ref_path else ""
    if not ref_b64:
        return None, "Pocket TTS a besoin d'un audio de reference : choisis-le dans l'onglet Voix."
    base = {"input": spoken, "speaker_ref_b64": ref_b64}
    wav, error = _ttsllama_request("pocket", lang, base)
    if error:
        return None, error
    best, best_l = wav, _wav_lufs(wav)
    if best_l < POCKET_SPEECH_MIN_LUFS:
        # Phrases tres courtes : le modele sort parfois un simple souffle. On reessaie
        # avec un peu plus de temperature et des graines differentes.
        for temp, seed in ((1.3, 1), (1.5, 2), (1.5, 3), (1.6, 5), (1.6, 8)):
            body = dict(base, temperature=temp, seed=seed)
            w2, e2 = _ttsllama_request("pocket", lang, body)
            if e2 or not w2:
                continue
            l2 = _wav_lufs(w2)
            if l2 > best_l:
                best, best_l = w2, l2
            if best_l >= POCKET_SPEECH_MIN_LUFS:
                break
        log("pocket-tts : phrase courte, souffle au lieu de parole (%.1f LUFS) -> reessais : %.1f LUFS" % (_wav_lufs(wav), best_l))
    return _tts_normalize_wav(best), ""


def zonos_synthesize(text, lang="en", voice=None, ref_path=None):
    """ZONOS3-Mini : voix predefinie ou clonage depuis un audio de reference."""
    spoken = tts_clean_text(text, lang)
    if not spoken:
        return None, "Rien a lire."
    if not ttsllama_runtime_installed() or not zonos_model_installed():
        return None, "ZONOS3-Mini n'est pas installe : onglet Voix, installe le moteur et telecharge le modele."
    code = str(lang or "en").lower()[:2]
    body = {"input": spoken, "lang": code}
    ref_b64 = _pocket_ref_b64(ref_path) if ref_path else ""
    if ref_b64:
        body["speaker_ref_b64"] = ref_b64
    else:
        name = str(voice or "").strip()
        if not name or name == "auto":
            name = ZONOS_VOICE if ZONOS_VOICE != "auto" else ZONOS_DEFAULT_VOICE.get(code, "Savannah_en-American_F_1")
        if name in ZONOS_VOICES:
            body["voice"] = name
    wav, error = _ttsllama_request("zonos3", lang, body)
    if error:
        return None, error
    return _tts_normalize_wav(wav), ""


def _ttsllama_install_runtime(engine):
    """Telecharge llama.cpp (llama-server + DLL) dans models\tts\llama-tts."""
    folder = ttsllama_dir()
    if ttsllama_runtime_installed():
        return
    folder.mkdir(parents=True, exist_ok=True)
    gpu = (detect_hardware().get("vendor") or "") == "nvidia"
    names = TTSLLAMA_CUDA if gpu else TTSLLAMA_CPU
    _ttsllama_update(engine, stage="runtime", detail="llama.cpp (%s)" % ("CUDA" if gpu else "CPU"),
                     done_bytes=0, total_bytes=0, error="")
    for name in names:
        archive = folder / name
        with requests.get(TTSLLAMA_URL + name, stream=True, timeout=(15, 180),
                          headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
            resp.raise_for_status()
            with open(archive, "wb") as handle:
                for chunk in resp.iter_content(1024 * 1024):
                    if chunk:
                        handle.write(chunk)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(folder)
        try:
            archive.unlink()
        except OSError:
            pass
    if ttsllama_exe() is None or not (folder / "llama-tts.exe").is_file():
        raise RuntimeError("llama-server.exe absent de l'archive telechargee")
    (folder / "ready.txt").write_text(APP_VERSION + (" cuda" if gpu else " cpu"), encoding="utf-8")
    log("voix llama.cpp : moteur installe dans " + str(folder))


def _ttsllama_install_worker(engine):
    try:
        _ttsllama_install_runtime(engine)
        _ttsllama_update(engine, running=False, stage="done", detail="")
    except Exception as exc:
        _ttsllama_update(engine, running=False, stage="error", detail="",
                         error=str(exc) or exc.__class__.__name__)
        log("voix llama.cpp : echec de l'installation " + repr(exc))


def _ttsllama_download_worker(engine):
    jobs = _ttsllama_models(engine)
    folder = pocket_dir() if engine == "pocket" else zonos_dir()
    done0 = 0
    for _repo, _remote, name, size in jobs:
        target = folder / name
        if target.is_file() and target.stat().st_size == size:
            done0 += size
    try:
        if not ttsllama_runtime_installed():
            _ttsllama_install_runtime(engine)
            _ttsllama_update(engine, stage="model", detail="", done_bytes=0,
                             total_bytes=zonos_total_bytes() if engine == "zonos3" else pocket_total_bytes())
        else:
            _ttsllama_update(engine, stage="model", detail="")
        _ttsllama_update(engine, done_bytes=done0)
        for repo, remote, name, size in jobs:
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / name
            if target.is_file() and target.stat().st_size == size:
                continue
            _ttsllama_update(engine, file=name, detail=name)
            part = target.with_name(target.name + ".part")
            url = HF_RESOLVE.format(repo=repo, path=up.quote(remote))
            with requests.get(url, stream=True, timeout=(15, 180),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(part, "wb") as handle:
                    for chunk in resp.iter_content(1024 * 1024):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        with _TTSLLAMA_LOCK:
                            _TTSLLAMA_STATE[engine]["done_bytes"] += len(chunk)
            part.replace(target)
        ok = pocket_model_installed() if engine == "pocket" else zonos_model_installed()
        if not ok:
            raise RuntimeError("fichiers du modele absents apres telechargement")
        _ttsllama_update(engine, running=False, stage="done", file="", detail="")
        log(("pocket-tts" if engine == "pocket" else "zonos3-mini") + " : modele telecharge")
    except Exception as exc:
        for _repo, _remote, name, _size in jobs:
            try:
                (folder / (name + ".part")).unlink()
            except OSError:
                pass
        _ttsllama_update(engine, running=False, stage="error", file="", detail="",
                         error=str(exc) or exc.__class__.__name__)
        log("voix %s : echec du telechargement %r" % (engine, exc))


def start_ttsllama_install(engine):
    with _TTSLLAMA_LOCK:
        if any(st["running"] for st in _TTSLLAMA_STATE.values()):
            return None, "Une installation ou un telechargement est deja en cours."
        if ttsllama_runtime_installed():
            return dict(_TTSLLAMA_STATE[engine]), ""
        _TTSLLAMA_STATE[engine].update({"running": True, "stage": "runtime", "error": "",
                                        "detail": "preparation", "done_bytes": 0, "total_bytes": 0,
                                        "file": "", "scope": "runtime", "started": time.time()})
    threading.Thread(target=_ttsllama_install_worker, args=(engine,), daemon=True,
                     name="ttsllama-install").start()
    return _ttsllama_snapshot(engine), ""


def start_ttsllama_download(engine):
    with _TTSLLAMA_LOCK:
        if any(st["running"] for st in _TTSLLAMA_STATE.values()):
            return None, "Une installation ou un telechargement est deja en cours."
        if (pocket_model_installed() if engine == "pocket" else zonos_model_installed()) and ttsllama_runtime_installed():
            return dict(_TTSLLAMA_STATE[engine]), ""
        total = pocket_total_bytes() if engine == "pocket" else zonos_total_bytes()
        _TTSLLAMA_STATE[engine].update({"running": True,
                                        "stage": "runtime" if not ttsllama_runtime_installed() else "model",
                                        "error": "", "detail": "", "done_bytes": 0, "total_bytes": total,
                                        "file": "", "scope": "model", "started": time.time()})
    threading.Thread(target=_ttsllama_download_worker, args=(engine,), daemon=True,
                     name="ttsllama-download").start()
    return _ttsllama_snapshot(engine), ""


# MOSS-SoundEffect v2.0 : generateur d'effets sonores (prompt -> audio 48 kHz)
# --------------------------------------------------------------------------- #

SE_REPO = "OpenMOSS-Team/MOSS-SoundEffect-v2.0"
SE_SRC_SHA = "6d24d68d3cb785c9ce8b627e18e1ae83c162c7f0"
SE_SRC_URL = "https://codeload.github.com/OpenMOSS/MOSS-TTS/tar.gz/" + SE_SRC_SHA
SE_FILES = [
    (".gitattributes", 1580), ("README.md", 4098), ("model_index.json", 504),
    ("scheduler/scheduler_config.json", 134),
    ("text_encoder/config.json", 726), ("text_encoder/generation_config.json", 239),
    ("text_encoder/model-00001-of-00002.safetensors", 3441185608),
    ("text_encoder/model-00002-of-00002.safetensors", 622329984),
    ("text_encoder/model.safetensors.index.json", 25605),
    ("tokenizer/merges.txt", 1671853), ("tokenizer/tokenizer.json", 11422654),
    ("tokenizer/tokenizer_config.json", 9732), ("tokenizer/vocab.json", 2776833),
    ("transformer/config.json", 311),
    ("transformer/diffusion_pytorch_model.safetensors", 5664274560),
    ("vae/config.json", 169), ("vae/vae_128d_48k.pth", 1486465965),
]
SE_MT_REPO = "Helsinki-NLP/opus-mt-fr-en"
SE_MT_FILES = [
    ("config.json", 1416), ("generation_config.json", 293),
    ("model.safetensors", 300803608), ("source.spm", 802397),
    ("target.spm", 778395), ("tokenizer_config.json", 42), ("vocab.json", 1339166),
]
MT_TIMEOUT = 60
SE_MAX_PROMPT = 500
SE_MAX_SECONDS = 30.0
SE_DEFAULT_SECONDS = 10.0
SE_DEFAULT_STEPS = 50
SE_DEFAULT_CFG = 4.0
SE_TIMEOUT = 1800


def se_root():
    return MODELS_DIR / "moss" / "se"


def se_runtime_dir():
    return se_root() / "runtime"


def se_src_dir():
    return se_runtime_dir() / "src"


def se_model_dir():
    return MODELS_DIR / "moss" / "models" / "soundeffect-v2.0"


def se_python():
    py = se_runtime_dir() / "venv" / "Scripts" / "python.exe"
    return py if py.is_file() else None


def se_mt_dir():
    return MODELS_DIR / "moss" / "models" / "opus-mt-fr-en"


def se_mt_installed():
    model = se_mt_dir()
    for name, size in SE_MT_FILES:
        path = model / name
        try:
            if not path.is_file() or (size and path.stat().st_size != size):
                return False
        except OSError:
            return False
    return True


def se_mt_bytes():
    return sum(size for _name, size in SE_MT_FILES)


def se_total_bytes():
    return sum(size for _name, size in SE_FILES) + se_mt_bytes()


_SE = {"proc": None, "loaded": False, "starting": False, "error": "",
       "gen_lock": threading.Lock()}
_SE_START_LOCK = threading.Lock()
_SE_LOCK = threading.Lock()
_SE_CANCEL = threading.Event()
_SE_STATE = {"running": False, "stage": "idle", "error": "", "detail": "",
             "done_bytes": 0, "total_bytes": 0, "file": "", "scope": "", "started": 0.0}


class _SeCancelled(Exception):
    pass


def se_snapshot():
    with _SE_LOCK:
        return dict(_SE_STATE)


def se_runtime_installed():
    runtime = se_runtime_dir()
    return ((runtime / "venv" / "Scripts" / "python.exe").is_file()
            and (runtime / "ready.txt").is_file()
            and (se_src_dir() / "moss_soundeffect_v2" / "__init__.py").is_file())


def se_model_installed():
    model = se_model_dir()
    return all((model / name).is_file() for name, _size in SE_FILES
               if name not in (".gitattributes", "README.md"))


def se_worker_script():
    for folder in (BUNDLE_DIR, APP_DIR, Path(__file__).resolve().parent):
        path = folder / "se_worker.py"
        if path.is_file():
            return path
    return None


def se_worker_alive():
    proc = _SE["proc"]
    return bool(proc is not None and proc.poll() is None)


def se_status():
    return {"runtime": se_runtime_installed(), "model": se_model_installed(),
            "loaded": bool(_SE["loaded"] and se_worker_alive()),
            "loading": bool(_SE["starting"]), "error": _SE["error"],
            "progress": se_snapshot(),
            "model_name": "MOSS-SoundEffect v2.0 (DiT 1.3B, 48 kHz mono, 30 s max)",
            "mb": round(se_total_bytes() / 1e6), "max_seconds": SE_MAX_SECONDS,
            "translate": se_mt_installed(), "mt_mb": round(se_mt_bytes() / 1e6),
            "default_seconds": SE_DEFAULT_SECONDS, "default_steps": SE_DEFAULT_STEPS,
            "default_cfg": SE_DEFAULT_CFG}


def se_worker_stop():
    proc = _SE["proc"]
    _SE["proc"] = None
    _SE["loaded"] = False
    if not proc:
        return
    try:
        proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
        proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def se_worker_start():
    with _SE_START_LOCK:
        return _se_worker_start()


def _se_worker_start():
    py = se_python()
    script = se_worker_script()
    if not script:
        return None, "Fichier du moteur MOSS-SoundEffect absent de cette version : reinstalle DebridAI."
    if not py or not se_runtime_installed():
        return None, "Le moteur MOSS-SoundEffect n'est pas installe."
    if not se_model_installed():
        return None, "Le modele MOSS-SoundEffect n'est pas telecharge."
    if se_worker_alive() and _SE["loaded"]:
        return _SE["proc"], None
    # Un seul modele MOSS sur le GPU : on libere la voix MOSS-TTS.
    moss_worker_stop()
    _MOSS["starting"] = False
    se_worker_stop()
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    # Pas de torch.compile / Triton sur Windows : calcul eager classique.
    env["TORCHDYNAMO_DISABLE"] = "1"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_path = DATA / "se_worker.log"
    try:
        err_handle = open(log_path, "w", encoding="utf-8", errors="replace")
    except OSError:
        err_handle = subprocess.DEVNULL
    try:
        proc = subprocess.Popen([str(py), "-P", str(script), str(se_model_dir()),
                                 str(se_src_dir())],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=err_handle, text=True, encoding="utf-8",
                                errors="replace", env=env, creationflags=flags,
                                cwd=str(se_root()))
    except Exception as exc:
        return None, "Lancement du moteur MOSS-SoundEffect impossible : " + str(exc)
    finally:
        if err_handle is not subprocess.DEVNULL:
            try:
                err_handle.close()
            except OSError:
                pass
    first = _qwen_read(proc, 900)
    if not first or not first.get("ready"):
        try:
            proc.kill()
        except Exception:
            pass
        try:
            lines = [line.strip() for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                     if line.strip()]
            if lines:
                log("moss-soundeffect : echec du moteur : " + " | ".join(lines[-5:])[:1400])
        except OSError:
            pass
        return None, "MOSS-SoundEffect n'a pas pu demarrer : " + ((first or {}).get("error") or "delai depasse")
    if not _MOSS["active"]:
        # L'utilisateur a quitte l'onglet pendant le chargement.
        try:
            proc.kill()
        except Exception:
            pass
        return None, "Chargement annule (onglet MOSS-TTS quitte)."
    _SE["proc"] = proc
    _SE["loaded"] = True
    return proc, None


def se_load_async():
    if _SE["starting"]:
        return False, "Chargement deja en cours."
    if se_worker_alive() and _SE["loaded"]:
        return True, ""
    _SE["starting"] = True
    _SE["error"] = ""

    def run():
        started = time.time()
        try:
            proc, error = se_worker_start()
            if error:
                _SE["error"] = error
                log("moss-soundeffect : chargement impossible : " + str(error)[:300])
            else:
                log("moss-soundeffect : moteur charge en " + str(round(time.time() - started, 1)) + " s")
        except Exception as exc:
            _SE["error"] = f"{type(exc).__name__}: {exc}"
            log("moss-soundeffect : chargement impossible : " + repr(exc))
        finally:
            _SE["starting"] = False

    threading.Thread(target=run, daemon=True, name="se-load").start()
    return True, ""


def se_synthesize(prompt, seconds=SE_DEFAULT_SECONDS, steps=SE_DEFAULT_STEPS,
                  cfg=SE_DEFAULT_CFG, seed=None):
    proc, error = se_worker_start()
    if error:
        return None, error
    if seed is None:
        seed = secrets.randbelow(2_000_000_000)
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="debridai-se-")
    os.close(fd)
    try:
        reply = None
        with _SE["gen_lock"]:
            if not se_worker_alive() or _SE["proc"] is not proc:
                return None, "MOSS-SoundEffect : le moteur s'est arrete."
            try:
                proc.stdin.write(json.dumps({
                    "op": "generate", "prompt": prompt, "out": path,
                    "seconds": seconds, "steps": steps, "cfg": cfg, "seed": seed},
                    ensure_ascii=False) + "\n")
                proc.stdin.flush()
                reply = _qwen_read(proc, SE_TIMEOUT)
            except (OSError, ValueError):
                reply = None
        if reply is None:
            se_worker_stop()
            return None, "MOSS-SoundEffect n'a pas repondu a temps : le moteur a ete decharge, reessaie."
        if not reply.get("ok"):
            return None, "MOSS-SoundEffect : " + (reply.get("error") or "pas de reponse")
        payload = Path(path).read_bytes()
        return {"wav": payload, "seconds": float(reply.get("seconds") or 0),
                "sr": int(reply.get("sr") or 48000)}, ""
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


# Traduction francais -> anglais des descriptions (MarianMT, CPU, runtime SE).
_MT = {"proc": None, "lock": threading.Lock()}
_MT_START_LOCK = threading.Lock()


def mt_worker_script():
    for folder in (BUNDLE_DIR, APP_DIR, Path(__file__).resolve().parent):
        path = folder / "mt_worker.py"
        if path.is_file():
            return path
    return None


def mt_worker_alive():
    proc = _MT["proc"]
    return bool(proc is not None and proc.poll() is None)


def mt_worker_stop():
    proc = _MT["proc"]
    _MT["proc"] = None
    if not proc:
        return
    try:
        proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
        proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def mt_worker_start():
    with _MT_START_LOCK:
        return _mt_worker_start()


def _mt_worker_start():
    py = se_python()
    script = mt_worker_script()
    if not script:
        return None, "Fichier du traducteur absent de cette version : reinstalle DebridAI."
    if not py or not se_runtime_installed():
        return None, "Le moteur MOSS-SoundEffect n'est pas installe."
    if not se_mt_installed():
        return None, "Le modele de traduction n'est pas telecharge : clique sur Telecharger le modele."
    if mt_worker_alive():
        return _MT["proc"], None
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    env["TORCHDYNAMO_DISABLE"] = "1"
    # Traduction sur le processeur : le GPU reste au modele audio.
    env["CUDA_VISIBLE_DEVICES"] = ""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_path = DATA / "mt_worker.log"
    try:
        err_handle = open(log_path, "w", encoding="utf-8", errors="replace")
    except OSError:
        err_handle = subprocess.DEVNULL
    try:
        proc = subprocess.Popen([str(py), "-P", str(script), str(se_mt_dir())],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=err_handle, text=True, encoding="utf-8",
                                errors="replace", env=env, creationflags=flags,
                                cwd=str(se_root()))
    except Exception as exc:
        return None, "Lancement du traducteur impossible : " + str(exc)
    finally:
        if err_handle is not subprocess.DEVNULL:
            try:
                err_handle.close()
            except OSError:
                pass
    first = _qwen_read(proc, 180)
    if not first or not first.get("ready"):
        try:
            proc.kill()
        except Exception:
            pass
        return None, "Traducteur : " + ((first or {}).get("error") or "delai depasse")
    _MT["proc"] = proc
    return proc, None


def se_translate(text):
    """Traduit un texte du francais vers l'anglais. Renvoie (texte, erreur)."""
    text = " ".join(str(text or "").split())
    if not text:
        return "", ""
    proc, error = mt_worker_start()
    if error:
        return None, error
    reply = None
    with _MT["lock"]:
        if not mt_worker_alive() or _MT["proc"] is not proc:
            return None, "Traducteur : le moteur s'est arrete."
        try:
            proc.stdin.write(json.dumps({"op": "translate", "text": text},
                                        ensure_ascii=False) + "\n")
            proc.stdin.flush()
            reply = _qwen_read(proc, MT_TIMEOUT)
        except (OSError, ValueError):
            reply = None
    if reply is None:
        mt_worker_stop()
        return None, "Traducteur : pas de reponse, reessaie."
    if not reply.get("ok"):
        return None, "Traduction : " + (reply.get("error") or "pas de reponse")
    return str(reply.get("text") or "").strip(), ""


def start_se_install():
    with _SE_LOCK:
        if _SE_STATE["running"]:
            return None, "Une installation ou un telechargement est deja en cours."
        if se_runtime_installed():
            return dict(_SE_STATE), ""
        _SE_CANCEL.clear()
        _SE_STATE.update({"running": True, "stage": "runtime", "error": "",
                          "detail": "preparation", "done_bytes": 0, "total_bytes": 0,
                          "file": "", "scope": "runtime", "started": time.time()})
    threading.Thread(target=_se_install_worker, daemon=True, name="se-install").start()
    return se_snapshot(), ""


def _se_install_worker():
    runtime = se_runtime_dir()
    src = se_src_dir()
    try:
        runtime.mkdir(parents=True, exist_ok=True)
        src.mkdir(parents=True, exist_ok=True)
        uv = runtime / "uv.exe"
        moss_uv = moss_runtime_dir() / "uv.exe"
        if not uv.is_file() and moss_uv.is_file():
            shutil.copyfile(moss_uv, uv)
        if not uv.is_file():
            with _SE_LOCK:
                _SE_STATE.update({"stage": "runtime", "detail": "telechargement de l'outil d'installation"})
            url = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
            archive = runtime / "uv.zip"
            with requests.get(url, stream=True, timeout=(10, 120),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(archive, "wb") as handle:
                    for chunk in resp.iter_content(262144):
                        if _SE_CANCEL.is_set():
                            raise _SeCancelled()
                        if chunk:
                            handle.write(chunk)
            with zipfile.ZipFile(archive) as zf:
                member = next((name for name in zf.namelist() if name.lower().endswith("uv.exe")), None)
                if not member:
                    raise RuntimeError("uv.exe absent de l'archive")
                uv.write_bytes(zf.read(member))
            try:
                archive.unlink()
            except OSError:
                pass
        env = external_python_env()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        moss_py_dir = moss_runtime_dir() / "python"
        env["UV_PYTHON_INSTALL_DIR"] = str(moss_py_dir if moss_py_dir.is_dir() else runtime / "python")
        env["UV_CACHE_DIR"] = str(moss_data_dir() / "uvcache")
        py = runtime / "venv" / "Scripts" / "python.exe"
        if not py.is_file():
            with _SE_LOCK:
                _SE_STATE.update({"stage": "runtime", "detail": "Python 3.12"})
            _qwen_run([uv, "venv", "--python", "3.12", runtime / "venv"], env, 900)
        with _SE_LOCK:
            _SE_STATE.update({"stage": "runtime", "detail": "PyTorch CUDA (plusieurs Go)"})
        _qwen_run([uv, "pip", "install", "--python", py, "--index-url",
                   "https://download.pytorch.org/whl/cu128", "torch==2.9.0", "torchaudio==2.9.0",
                   "torchvision==0.24.0"], env, 5400)
        with _SE_LOCK:
            _SE_STATE.update({"stage": "runtime", "detail": "dependances MOSS-SoundEffect"})
        _qwen_run([uv, "pip", "install", "--python", py, "diffusers==0.37.1",
                   "transformers==4.57.1", "sentencepiece==0.2.3", "sacremoses==0.2.0",
                   "numpy==1.26.4", "descript-audiotools==0.7.2",
                   "soundfile==0.13.1", "einops==0.8.2", "safetensors==0.7.0", "ftfy==6.3.1",
                   "regex==2026.4.4", "imageio==2.37.3", "pillow==12.2.0", "tqdm==4.67.3",
                   "psutil", "torchcodec==0.8.0", "typing-extensions"], env, 3600)
        with _SE_LOCK:
            _SE_STATE.update({"stage": "runtime", "detail": "code du modele MOSS-SoundEffect"})
        archive = runtime / "moss-tts.tar.gz"
        with requests.get(SE_SRC_URL, stream=True, timeout=(15, 120),
                          headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
            resp.raise_for_status()
            with open(archive, "wb") as handle:
                for chunk in resp.iter_content(262144):
                    if _SE_CANCEL.is_set():
                        raise _SeCancelled()
                    if chunk:
                        handle.write(chunk)
        prefix = "moss_soundeffect_v2/"
        extracted = False
        with tarfile.open(archive, "r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                parts = member.name.split("/", 1)
                if len(parts) != 2:
                    continue
                rel = parts[1]
                if not rel.startswith(prefix):
                    continue
                target = src / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                data = tf.extractfile(member)
                if data is not None:
                    target.write_bytes(data.read())
                    extracted = True
        try:
            archive.unlink()
        except OSError:
            pass
        if not extracted or not (src / "moss_soundeffect_v2" / "__init__.py").is_file():
            raise RuntimeError("code moss_soundeffect_v2 absent de l'archive")
        if not py.is_file():
            raise RuntimeError("python du runtime MOSS-SoundEffect introuvable apres installation")
        (runtime / "ready.txt").write_text(APP_VERSION, encoding="utf-8")
        with _SE_LOCK:
            _SE_STATE.update({"running": False, "stage": "done", "detail": ""})
        log("moss-soundeffect : moteur installe dans " + str(runtime))
    except _SeCancelled:
        with _SE_LOCK:
            _SE_STATE.update({"running": False, "stage": "cancelled", "detail": ""})
        log("moss-soundeffect : installation du moteur annulee")
    except Exception as exc:
        with _SE_LOCK:
            _SE_STATE.update({"running": False, "stage": "error", "detail": "",
                              "error": str(exc) or exc.__class__.__name__})
        log("moss-soundeffect : echec de l'installation du moteur " + repr(exc))


def start_se_download():
    with _SE_LOCK:
        if _SE_STATE["running"]:
            return None, "Une installation ou un telechargement est deja en cours."
        if se_model_installed() and se_mt_installed():
            return dict(_SE_STATE), ""
        _SE_CANCEL.clear()
        _SE_STATE.update({"running": True, "stage": "model", "error": "", "detail": "",
                          "done_bytes": 0, "total_bytes": se_total_bytes(), "file": "",
                          "scope": "model", "started": time.time()})
    threading.Thread(target=_se_download_worker, daemon=True, name="se-download").start()
    return se_snapshot(), ""


def _se_download_worker():
    folder = se_model_dir()
    jobs = [(SE_REPO, folder, name, size) for name, size in SE_FILES] + \
           [(SE_MT_REPO, se_mt_dir(), name, size) for name, size in SE_MT_FILES]
    try:
        for repo, dest, name, size in jobs:
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_file() and (not size or target.stat().st_size == size):
                with _SE_LOCK:
                    _SE_STATE["done_bytes"] += target.stat().st_size
                continue
            with _SE_LOCK:
                _SE_STATE["file"] = name
                _SE_STATE["detail"] = name
            part = target.with_name(target.name + ".part")
            url = HF_RESOLVE.format(repo=repo, path=up.quote(name))
            if size > 50_000_000:
                log("moss-soundeffect : telechargement de " + name)
            with requests.get(url, stream=True, timeout=(15, 120),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(part, "wb") as handle:
                    for chunk in resp.iter_content(1024 * 1024):
                        if _SE_CANCEL.is_set():
                            raise _SeCancelled()
                        if not chunk:
                            continue
                        handle.write(chunk)
                        with _SE_LOCK:
                            _SE_STATE["done_bytes"] += len(chunk)
            part.replace(target)
        if not se_model_installed() or not se_mt_installed():
            raise RuntimeError("fichiers MOSS-SoundEffect absents apres telechargement")
        with _SE_LOCK:
            _SE_STATE.update({"running": False, "stage": "done", "file": "", "detail": ""})
        log("moss-soundeffect : modele telecharge dans " + str(folder))
    except _SeCancelled:
        for _repo, dest, name, _size in jobs:
            try:
                (dest / (name + ".part")).unlink()
            except OSError:
                pass
        with _SE_LOCK:
            _SE_STATE.update({"running": False, "stage": "cancelled", "file": "", "detail": ""})
        log("moss-soundeffect : telechargement du modele annule")
    except Exception as exc:
        with _SE_LOCK:
            _SE_STATE.update({"running": False, "stage": "error", "file": "", "detail": "",
                              "error": str(exc) or exc.__class__.__name__})
        log("moss-soundeffect : echec du telechargement " + repr(exc))


# PersonaPlex 7B INT8 : studio de conversation vocale dedie et exclusif
# --------------------------------------------------------------------------- #

PLEX_REPO = "nookwright/personaplex-7b-v1-int8"
PLEX_NVIDIA_REPO = "nvidia/personaplex-7b-v1"
PLEX_SRC_SHA = "3428dfd95309a7f3c84fd93259ded0f810d1ff91"
PLEX_SRC_URL = "https://github.com/NVIDIA/personaplex/archive/%s.tar.gz" % PLEX_SRC_SHA
PLEX_FILES = [
    (PLEX_REPO, "personaplex_int8.patch", 5252),
    (PLEX_REPO, "model_int8.safetensors", 10168975184),
    (PLEX_NVIDIA_REPO, "tokenizer-e351c8d8-checkpoint125.safetensors", 384644900),
    (PLEX_NVIDIA_REPO, "tokenizer_spm_32k_3.model", 552778),
    (PLEX_NVIDIA_REPO, "voices.tgz", 6095521),
    (PLEX_NVIDIA_REPO, "config.json", 56),
]
PLEX_VOICES = ["NATF0", "NATF1", "NATF2", "NATF3", "NATM0", "NATM1", "NATM2", "NATM3",
               "VARF0", "VARF1", "VARF2", "VARF3", "VARF4",
               "VARM0", "VARM1", "VARM2", "VARM3", "VARM4"]
PLEX_VOICE_DEFAULT = "NATF2"
PLEX_PROMPT_DEFAULT = ("You are a wise and friendly teacher. Answer questions or provide "
                       "advice in a clear and engaging way.")
PLEX_MAX_PROMPT = 2000
PLEX_MAX_AUDIO = 40 * 1024 * 1024
PLEX_MAX_SECONDS = 30.0
PLEX_MAX_SILENCE = 10.0
PLEX_TIMEOUT = 600


def plex_root():
    return MODELS_DIR / "personaplex"


def plex_runtime_dir():
    return plex_root() / "runtime"


def plex_src_dir():
    return plex_root() / "src"


def plex_model_dir():
    return plex_root() / "models"


def plex_python():
    py = plex_runtime_dir() / "venv" / "Scripts" / "python.exe"
    return py if py.is_file() else None


def plex_token_path():
    return DATA / "hf_token.txt"


def plex_token():
    for key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        value = (os.environ.get(key) or "").strip()
        if value:
            return value
    try:
        return plex_token_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def plex_data_dir():
    folder = DATA / "personaplex"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def plex_outputs_dir():
    folder = plex_data_dir() / "outputs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def plex_total_bytes():
    return sum(size for _repo, _name, size in PLEX_FILES)


_PLEX = {"proc": None, "loaded": False, "starting": False, "active": False, "error": "",
         "gen_lock": threading.Lock()}
_PLEX_START_LOCK = threading.Lock()
_PLEX_LOCK = threading.Lock()
_PLEX_CANCEL = threading.Event()
_PLEX_HIST_LOCK = threading.Lock()
_PLEX_STATE = {"running": False, "stage": "idle", "error": "", "detail": "",
               "done_bytes": 0, "total_bytes": 0, "file": "", "scope": "", "started": 0.0}


class _PlexCancelled(Exception):
    pass


def plex_snapshot():
    with _PLEX_LOCK:
        return dict(_PLEX_STATE)


def plex_source_ready():
    loader = plex_src_dir() / "moshi" / "models" / "loaders.py"
    try:
        return loader.is_file() and "_is_int8_checkpoint" in loader.read_text(encoding="utf-8")
    except OSError:
        return False


def plex_runtime_installed():
    runtime = plex_runtime_dir()
    return ((runtime / "venv" / "Scripts" / "python.exe").is_file()
            and (runtime / "ready.txt").is_file()
            and plex_source_ready())


def plex_model_installed():
    folder = plex_model_dir()
    need = ("model_int8.safetensors", "tokenizer-e351c8d8-checkpoint125.safetensors",
            "tokenizer_spm_32k_3.model")
    sizes = {"model_int8.safetensors": 10168975184,
             "tokenizer-e351c8d8-checkpoint125.safetensors": 384644900,
             "tokenizer_spm_32k_3.model": 552778}
    for name in need:
        target = folder / name
        if not target.is_file() or target.stat().st_size != sizes[name]:
            return False
    return all((folder / "voices" / (v + ".pt")).is_file() for v in PLEX_VOICES)


def plex_voice_path(voice):
    voice = str(voice or PLEX_VOICE_DEFAULT)
    if voice not in PLEX_VOICES:
        voice = PLEX_VOICE_DEFAULT
    return plex_model_dir() / "voices" / (voice + ".pt")


def plex_worker_script():
    for folder in (BUNDLE_DIR, APP_DIR, Path(__file__).resolve().parent):
        path = folder / "plex_worker.py"
        if path.is_file():
            return path
    return None


def plex_worker_alive():
    proc = _PLEX["proc"]
    return bool(proc is not None and proc.poll() is None)


def plex_status():
    return {"active": bool(_PLEX["active"]), "runtime": plex_runtime_installed(),
            "source": plex_source_ready(), "model": plex_model_installed(),
            "token": bool(plex_token()),
            "loaded": bool(_PLEX["loaded"] and plex_worker_alive()),
            "loading": bool(_PLEX["starting"]), "error": _PLEX["error"],
            "progress": plex_snapshot(), "model_name": "PersonaPlex 7B v1 (INT8, anglais)",
            "mb": round(plex_total_bytes() / 1e6), "voices": list(PLEX_VOICES),
            "default_voice": PLEX_VOICE_DEFAULT, "default_prompt": PLEX_PROMPT_DEFAULT,
            "max_seconds": PLEX_MAX_SECONDS}


def plex_history_read():
    path = plex_data_dir() / "history.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def plex_history_write(items):
    path = plex_data_dir() / "history.json"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def plex_add_history(payload, meta, seconds):
    hid = f"plex-{int(time.time() * 1000)}-{secrets.token_hex(3)}"
    (plex_outputs_dir() / (hid + ".wav")).write_bytes(payload)
    entry = {"id": hid, "prompt": str(meta.get("prompt") or "")[:300],
             "voice": str(meta.get("voice") or "")[:16],
             "answer": str(meta.get("answer") or "")[:600],
             "seconds": round(float(seconds or 0), 2),
             "elapsed": float(meta.get("elapsed") or 0), "created": time.time()}
    with _PLEX_HIST_LOCK:
        items = plex_history_read()
        items.insert(0, entry)
        keep = items[:80]
        for old in items[80:]:
            try:
                (plex_outputs_dir() / (str(old.get("id") or "") + ".wav")).unlink()
            except OSError:
                pass
        plex_history_write(keep)
    return entry


def plex_delete_history(hid):
    hid = re.sub(r"[^0-9A-Za-z_-]", "", str(hid or ""))
    if not hid:
        return False
    with _PLEX_HIST_LOCK:
        items = plex_history_read()
        keep = [item for item in items if item.get("id") != hid]
        found = len(keep) != len(items)
        plex_history_write(keep)
    try:
        (plex_outputs_dir() / (hid + ".wav")).unlink()
    except OSError:
        pass
    return found


def plex_clear_history():
    with _PLEX_HIST_LOCK:
        items = plex_history_read()
        plex_history_write([])
    for item in items:
        try:
            (plex_outputs_dir() / (str(item.get("id") or "") + ".wav")).unlink()
        except OSError:
            pass


def plex_enter():
    """Mode exclusif : arrete le LLM, la voix du chat, la dictee et MOSS-TTS."""
    with _PLEX_LOCK:
        already = _PLEX["active"]
        _PLEX["active"] = True
    if already:
        return plex_status()
    try:
        stop_llm()
    except Exception:
        pass
    _QWEN["manual_off"] = True
    _QWEN["starting"] = False
    try:
        qwen_worker_stop()
    except Exception:
        pass
    try:
        with _TTS["load_lock"]:
            _TTS["engine"] = None
    except Exception:
        pass
    try:
        with _stt["lock"]:
            _stt["recognizer"] = None
    except Exception:
        pass
    try:
        canary_worker_stop()
    except Exception:
        pass
    try:
        magpie_worker_stop()
    except Exception:
        pass
    try:
        moss_worker_stop()
        _MOSS["starting"] = False
        _MOSS["active"] = False
    except Exception:
        pass
    gc.collect()
    log("personaplex : mode exclusif active (modeles DebridAI decharges)")
    return plex_status()


def plex_leave():
    """Quitte le studio : arrete PersonaPlex. Le LLM reste decharge."""
    plex_worker_stop()
    _PLEX["starting"] = False
    with _PLEX_LOCK:
        was = _PLEX["active"]
        _PLEX["active"] = False
        _PLEX["error"] = ""
    if was:
        log("personaplex : mode exclusif quitte (moteur PersonaPlex decharge)")
    return plex_status()


def plex_worker_stop():
    proc = _PLEX["proc"]
    _PLEX["proc"] = None
    _PLEX["loaded"] = False
    if not proc:
        return
    try:
        proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
        proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def plex_worker_start():
    with _PLEX_START_LOCK:
        return _plex_worker_start()


def _plex_worker_start():
    py = plex_python()
    script = plex_worker_script()
    if not script:
        return None, "Fichier du moteur PersonaPlex absent de cette version : reinstalle DebridAI."
    if not py or not plex_runtime_installed():
        return None, "Le moteur PersonaPlex n'est pas installe."
    if not plex_model_installed():
        return None, "Le modele PersonaPlex n'est pas telecharge."
    if plex_worker_alive() and _PLEX["loaded"]:
        return _PLEX["proc"], None
    plex_worker_stop()
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    env["NO_TORCH_COMPILE"] = "1"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_path = DATA / "personaplex.log"
    try:
        err_handle = open(log_path, "w", encoding="utf-8", errors="replace")
    except OSError:
        err_handle = subprocess.DEVNULL
    try:
        proc = subprocess.Popen([str(py), "-P", str(script), str(plex_src_dir()),
                                 str(plex_model_dir())],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=err_handle, text=True, encoding="utf-8",
                                errors="replace", env=env, creationflags=flags,
                                cwd=str(plex_root()))
    except Exception as exc:
        return None, "Lancement du moteur PersonaPlex impossible : " + str(exc)
    finally:
        if err_handle is not subprocess.DEVNULL:
            try:
                err_handle.close()
            except OSError:
                pass
    first = _qwen_read(proc, 900)
    if not first or not first.get("ready"):
        try:
            proc.kill()
        except Exception:
            pass
        try:
            lines = [line.strip() for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                     if line.strip()]
            if lines:
                log("personaplex : echec du moteur : " + " | ".join(lines[-5:])[:1400])
        except OSError:
            pass
        return None, "PersonaPlex n'a pas pu demarrer : " + ((first or {}).get("error") or "delai depasse")
    if not _PLEX["active"]:
        try:
            proc.kill()
        except Exception:
            pass
        return None, "Chargement annule (onglet PersonaPlex quitte)."
    _PLEX["proc"] = proc
    _PLEX["loaded"] = True
    return proc, None


def plex_load_async():
    if _PLEX["starting"]:
        return False, "Chargement deja en cours."
    if plex_worker_alive() and _PLEX["loaded"]:
        return True, ""
    _PLEX["starting"] = True
    _PLEX["error"] = ""

    def run():
        started = time.time()
        try:
            proc, error = plex_worker_start()
            if error:
                _PLEX["error"] = error
                log("personaplex : chargement impossible : " + str(error)[:300])
            else:
                log("personaplex : moteur charge en " + str(round(time.time() - started, 1)) + " s")
        except Exception as exc:
            _PLEX["error"] = f"{type(exc).__name__}: {exc}"
            log("personaplex : chargement impossible : " + repr(exc))
        finally:
            _PLEX["starting"] = False

    threading.Thread(target=run, daemon=True, name="plex-load").start()
    return True, ""


def plex_synthesize(input_wav, text_prompt, voice, seed=None, temp_audio=0.8,
                    temp_text=0.7, topk_audio=250, topk_text=25):
    proc, error = plex_worker_start()
    if error:
        return None, error
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="debridai-plex-")
    os.close(fd)
    try:
        reply = None
        with _PLEX["gen_lock"]:
            if not plex_worker_alive() or _PLEX["proc"] is not proc:
                return None, "PersonaPlex : le moteur s'est arrete."
            try:
                proc.stdin.write(json.dumps({
                    "op": "run", "input": str(input_wav), "out": path,
                    "text_prompt": text_prompt, "voice": str(voice),
                    "seed": seed, "temp_audio": temp_audio, "temp_text": temp_text,
                    "topk_audio": topk_audio, "topk_text": topk_text}, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                reply = _qwen_read(proc, PLEX_TIMEOUT)
            except (OSError, ValueError):
                reply = None
        if reply is None:
            plex_worker_stop()
            return None, "PersonaPlex n'a pas repondu a temps : le moteur a ete decharge, reessaie."
        if not reply.get("ok"):
            return None, "PersonaPlex : " + (reply.get("error") or "pas de reponse")
        payload = Path(path).read_bytes()
        return {"wav": payload, "seconds": float(reply.get("seconds") or 0),
                "sr": int(reply.get("sr") or 24000), "text": str(reply.get("text") or ""),
                "elapsed": float(reply.get("elapsed") or 0)}, ""
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _plex_decode_audio(data):
    """Decode un audio (webm/opus, wav, mp3...) en WAV mono 24 kHz PCM16."""
    import av
    import numpy as np
    chunks = []
    container = None
    try:
        container = av.open(io.BytesIO(data))
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=24000)
        for frame in container.decode(stream):
            frame.pts = None
            for out in resampler.resample(frame):
                chunks.append(np.asarray(out.to_ndarray(), dtype=np.int16).reshape(-1))
        try:
            for out in resampler.resample(None):
                chunks.append(np.asarray(out.to_ndarray(), dtype=np.int16).reshape(-1))
        except Exception:
            pass
    except Exception as exc:
        return None, 0.0, "Audio illisible : " + (str(exc) or type(exc).__name__)
    finally:
        if container is not None:
            try:
                container.close()
            except Exception:
                pass
    if not chunks:
        return None, 0.0, "Aucun son dans l'audio."
    pcm = np.concatenate(chunks)
    seconds = len(pcm) / 24000.0
    if seconds > PLEX_MAX_SECONDS:
        return None, 0.0, "Audio trop long (30 secondes maximum)."
    if seconds < 0.2:
        return None, 0.0, "Audio trop court."
    return pcm, seconds, ""


def _plex_wav_bytes(pcm, silence_s=0.0):
    import numpy as np
    if silence_s > 0:
        pad = np.zeros(int(24000 * silence_s), dtype=np.int16)
        pcm = np.concatenate([pcm, pad])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(pcm.astype("<i2").tobytes())
    return buf.getvalue(), len(pcm) / 24000.0


def _plex_apply_unified(text, diff_text):
    """Applique un diff unifie simple (un seul fichier) sans dependre de git."""
    lines = text.splitlines()
    src = diff_text.splitlines()
    hunks = []
    current = None
    for line in src:
        if line.startswith("@@"):
            match = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            if not match:
                raise RuntimeError("diff invalide (en-tete de bloc)")
            current = {"start": int(match.group(1)), "lines": []}
            hunks.append(current)
        elif current is not None and line[:1] in (" ", "+", "-"):
            current["lines"].append((line[:1], line[1:]))
        elif current is not None and line.startswith("\\"):
            continue
    if not hunks:
        raise RuntimeError("diff vide")
    result = []
    pos = 0
    for hunk in hunks:
        old = [content for tag, content in hunk["lines"] if tag in (" ", "-")]
        new = [content for tag, content in hunk["lines"] if tag in (" ", "+")]
        start = hunk["start"] - 1 if old else hunk["start"]
        if start < pos or lines[start:start + len(old)] != old:
            raise RuntimeError("diff non applicable (contexte different)")
        result.extend(lines[pos:start])
        result.extend(new)
        pos = start + len(old)
    result.extend(lines[pos:])
    return "\n".join(result) + "\n"


def _plex_extract_source(archive):
    root = plex_root()
    tmp = root / "src_tmp"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = []
            for member in tar.getmembers():
                name = member.name.replace("\\", "/")
                parts = [part for part in name.split("/") if part and part != "."]
                if not parts or ".." in parts or member.issym() or member.islnk():
                    continue
                member.name = "/".join(parts[1:])
                if not member.name:
                    continue
                members.append(member)
            try:
                tar.extractall(tmp, members=members, filter="data")
            except TypeError:
                tar.extractall(tmp, members=members)
        source = tmp / "moshi"
        if not (source / "moshi" / "models" / "loaders.py").is_file():
            raise RuntimeError("code source PersonaPlex incomplet")
        target = plex_src_dir()
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        shutil.move(str(source), str(target))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def plex_ensure_source(progress):
    if plex_source_ready():
        return
    root = plex_root()
    root.mkdir(parents=True, exist_ok=True)
    models = plex_model_dir()
    models.mkdir(parents=True, exist_ok=True)
    progress("code source PersonaPlex")
    archive = root / "personaplex-src.tar.gz"
    if not archive.is_file() or archive.stat().st_size < 100000:
        tmp = archive.with_name(archive.name + ".part")
        with requests.get(PLEX_SRC_URL, stream=True, timeout=(15, 120),
                          headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
            resp.raise_for_status()
            with open(tmp, "wb") as handle:
                for chunk in resp.iter_content(262144):
                    if _PLEX_CANCEL.is_set():
                        raise _PlexCancelled()
                    if chunk:
                        handle.write(chunk)
        tmp.replace(archive)
    _plex_extract_source(archive)
    patch_file = models / "personaplex_int8.patch"
    if not patch_file.is_file():
        with requests.get(HF_RESOLVE.format(repo=PLEX_REPO, path="personaplex_int8.patch"),
                          timeout=(15, 120), headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
            resp.raise_for_status()
            patch_file.write_bytes(resp.content)
    loader = plex_src_dir() / "moshi" / "models" / "loaders.py"
    loader.write_text(_plex_apply_unified(loader.read_text(encoding="utf-8"),
                                          patch_file.read_text(encoding="utf-8", errors="replace")),
                      encoding="utf-8", newline="\n")
    try:
        archive.unlink()
    except OSError:
        pass
    if not plex_source_ready():
        raise RuntimeError("code source PersonaPlex non prepare")


def start_plex_install():
    with _PLEX_LOCK:
        if _PLEX_STATE["running"]:
            return None, "Une installation ou un telechargement est deja en cours."
        if plex_runtime_installed():
            return dict(_PLEX_STATE), ""
        _PLEX_CANCEL.clear()
        _PLEX_STATE.update({"running": True, "stage": "runtime", "error": "",
                            "detail": "preparation", "done_bytes": 0, "total_bytes": 0,
                            "file": "", "scope": "runtime", "started": time.time()})
    threading.Thread(target=_plex_install_worker, daemon=True, name="plex-install").start()
    return plex_snapshot(), ""


def _plex_install_worker():
    runtime = plex_runtime_dir()
    root = plex_root()
    root.mkdir(parents=True, exist_ok=True)

    def progress(detail, stage="runtime"):
        with _PLEX_LOCK:
            _PLEX_STATE.update({"stage": stage, "detail": detail})

    try:
        runtime.mkdir(parents=True, exist_ok=True)
        patch_file = plex_model_dir() / "personaplex_int8.patch"
        if not patch_file.is_file():
            plex_model_dir().mkdir(parents=True, exist_ok=True)
            with requests.get(HF_RESOLVE.format(repo=PLEX_REPO, path="personaplex_int8.patch"),
                              timeout=(15, 120), headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                patch_file.write_bytes(resp.content)
        if not plex_source_ready():
            progress("code source PersonaPlex")
            plex_ensure_source(lambda detail: progress(detail))
        uv = runtime / "uv.exe"
        if not uv.is_file():
            moss_uv = moss_runtime_dir() / "uv.exe"
            if moss_uv.is_file():
                shutil.copyfile(moss_uv, uv)
        if not uv.is_file():
            progress("telechargement de l'outil d'installation")
            url = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
            archive = runtime / "uv.zip"
            with requests.get(url, stream=True, timeout=(10, 120),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(archive, "wb") as handle:
                    for chunk in resp.iter_content(262144):
                        if _PLEX_CANCEL.is_set():
                            raise _PlexCancelled()
                        if chunk:
                            handle.write(chunk)
            with zipfile.ZipFile(archive) as zf:
                member = next((name for name in zf.namelist() if name.lower().endswith("uv.exe")), None)
                if not member:
                    raise RuntimeError("uv.exe absent de l'archive")
                uv.write_bytes(zf.read(member))
            try:
                archive.unlink()
            except OSError:
                pass
        env = external_python_env()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["UV_PYTHON_INSTALL_DIR"] = str(runtime / "python")
        cache = DATA / "moss" / "uvcache"
        if cache.is_dir():
            env["UV_CACHE_DIR"] = str(cache)
        else:
            env["UV_CACHE_DIR"] = str(plex_data_dir() / "uvcache")
        progress("Python 3.12")
        _qwen_run([uv, "venv", "--python", "3.12", runtime / "venv"], env, 900)
        py = runtime / "venv" / "Scripts" / "python.exe"
        progress("PyTorch CUDA 12.8 (plusieurs Go)")
        _qwen_run([uv, "pip", "install", "--python", py, "--index-url",
                   "https://download.pytorch.org/whl/cu128", "torch==2.9.1", "torchaudio==2.9.1"],
                  env, 5400)
        progress("dependances PersonaPlex (moshi, sphn...)")
        _qwen_run([uv, "pip", "install", "--python", py, "numpy==2.1.0", "safetensors==0.6.2",
                   "einops==0.8.1", "sentencepiece==0.2.3", "sounddevice==0.5.1", "sphn==0.1.4",
                   "aiohttp", "accelerate", "soundfile", "tqdm", "scipy", "huggingface-hub",
                   "pyloudnorm"], env, 1800)
        if not py.is_file():
            raise RuntimeError("python du runtime PersonaPlex introuvable apres installation")
        if not plex_source_ready():
            raise RuntimeError("code source PersonaPlex non prepare")
        (runtime / "ready.txt").write_text(APP_VERSION, encoding="utf-8")
        with _PLEX_LOCK:
            _PLEX_STATE.update({"running": False, "stage": "done", "detail": ""})
        log("personaplex : moteur installe dans " + str(runtime))
    except _PlexCancelled:
        with _PLEX_LOCK:
            _PLEX_STATE.update({"running": False, "stage": "cancelled", "detail": ""})
        log("personaplex : installation du moteur annulee")
    except Exception as exc:
        with _PLEX_LOCK:
            _PLEX_STATE.update({"running": False, "stage": "error", "detail": "",
                                "error": str(exc) or exc.__class__.__name__})
        log("personaplex : echec de l'installation du moteur " + repr(exc))


def start_plex_download():
    with _PLEX_LOCK:
        if _PLEX_STATE["running"]:
            return None, "Une installation ou un telechargement est deja en cours."
        if plex_model_installed() and plex_source_ready():
            return dict(_PLEX_STATE), ""
        total = plex_total_bytes()
        _PLEX_CANCEL.clear()
        _PLEX_STATE.update({"running": True, "stage": "model", "error": "", "detail": "",
                            "done_bytes": 0, "total_bytes": total, "file": "",
                            "scope": "model", "started": time.time()})
    threading.Thread(target=_plex_download_worker, daemon=True, name="plex-download").start()
    return plex_snapshot(), ""


def _plex_download_worker():
    folder = plex_model_dir()
    folder.mkdir(parents=True, exist_ok=True)
    token = plex_token()

    def fail(message):
        with _PLEX_LOCK:
            _PLEX_STATE.update({"running": False, "stage": "error", "file": "", "detail": "",
                                "error": message})
        log("personaplex : echec du telechargement : " + message[:300])

    try:
        if not plex_source_ready():
            with _PLEX_LOCK:
                _PLEX_STATE["file"] = "code source"
                _PLEX_STATE["detail"] = "code source PersonaPlex"
            plex_ensure_source(lambda detail: None)
        for repo, name, size in PLEX_FILES:
            target = folder / name
            if target.is_file() and (not size or target.stat().st_size == size):
                with _PLEX_LOCK:
                    _PLEX_STATE["done_bytes"] += target.stat().st_size
                continue
            with _PLEX_LOCK:
                _PLEX_STATE["file"] = name
                _PLEX_STATE["detail"] = name
            part = target.with_name(target.name + ".part")
            url = HF_RESOLVE.format(repo=repo, path=up.quote(name))
            headers = {"User-Agent": f"DebridAI/{APP_VERSION}"}
            if token:
                headers["Authorization"] = "Bearer " + token
            if size > 50_000_000:
                log("personaplex : telechargement de " + name)
            try:
                with requests.get(url, stream=True, timeout=(15, 120), headers=headers) as resp:
                    if resp.status_code in (401, 403):
                        raise RuntimeError("acces refuse par Hugging Face (401/403) : accepte la licence "
                                           "sur huggingface.co/nvidia/personaplex-7b-v1 et verifie le jeton")
                    resp.raise_for_status()
                    with open(part, "wb") as handle:
                        for chunk in resp.iter_content(1024 * 1024):
                            if _PLEX_CANCEL.is_set():
                                raise _PlexCancelled()
                            if not chunk:
                                continue
                            handle.write(chunk)
                            with _PLEX_LOCK:
                                _PLEX_STATE["done_bytes"] += len(chunk)
            except requests.RequestException as exc:
                raise RuntimeError("telechargement de " + name + " impossible : " + str(exc))
            part.replace(target)
            if name == "voices.tgz":
                with tarfile.open(target, "r:gz") as tar:
                    members = [m for m in tar.getmembers()
                               if not m.issym() and not m.islnk() and ".." not in m.name.replace("\\", "/").split("/")]
                    try:
                        tar.extractall(folder, members=members, filter="data")
                    except TypeError:
                        tar.extractall(folder, members=members)
        if not plex_source_ready():
            raise RuntimeError("code source PersonaPlex absent apres preparation")
        if not plex_model_installed():
            raise RuntimeError("fichiers PersonaPlex absents apres telechargement")
        with _PLEX_LOCK:
            _PLEX_STATE.update({"running": False, "stage": "done", "file": "", "detail": ""})
        log("personaplex : modele telecharge dans " + str(folder))
    except _PlexCancelled:
        for _repo, name, _size in PLEX_FILES:
            try:
                (folder / (name + ".part")).unlink()
            except OSError:
                pass
        with _PLEX_LOCK:
            _PLEX_STATE.update({"running": False, "stage": "cancelled", "file": "", "detail": ""})
        log("personaplex : telechargement du modele annule")
    except Exception as exc:
        fail(str(exc) or exc.__class__.__name__)


# --------------------------------------------------------------------------- #
# Dictee vocale (faster-whisper, CPU)
# --------------------------------------------------------------------------- #

_stt = {"recognizer": None, "lock": threading.RLock(),
        "progress": {"stage": "idle", "done_bytes": 0,
                     "total_bytes": sum(size for _, size in STT_FILES), "error": ""}}


def stt_python():
    """Python du venv, ou faster-whisper est installe (cas du .exe)."""
    env = os.environ.get("DEBRIDAI_STT_PYTHON")
    if env and Path(env).is_file():
        return Path(env)
    for rel in ("Scripts/python.exe", "bin/python3"):
        candidate = APP_DIR / ".venv" / rel
        if candidate.is_file():
            return candidate
    return None


def stt_model_dir():
    return MODELS_DIR / "stt" / "parakeet-tdt-0.6b-v3-int8"


def stt_installed():
    folder = stt_model_dir()
    return all((folder / name).is_file()
               and (not size or (folder / name).stat().st_size == size)
               for name, size in STT_FILES)


def stt_snapshot():
    with _stt["lock"]:
        return dict(_stt["progress"])


def stt_status():
    parakeet_avail = importlib.util.find_spec("sherpa_onnx") is not None
    selected = STT_MODEL
    return {"available": True if selected in (CANARY_ENGINE, DIAR_ENGINE) else parakeet_avail,
            "engine": selected, "model": selected,
            "lang": STT_LANG, "silence": STT_SILENCE, "autosend": STT_AUTOSEND,
            "installed": (canary_installed() if selected == CANARY_ENGINE else
                          diar_installed() if selected == DIAR_ENGINE else stt_installed()),
            "loaded": (_stt["recognizer"] is not None) or canary_worker_alive() or diar_worker_alive(),
            "progress": stt_snapshot(),
            "models": {
                STT_ENGINE: {"label": "Parakeet TDT 0.6B v3 (int8, CPU)", "installed": stt_installed(),
                             "mb": 671, "languages": "25", "loaded": _stt["recognizer"] is not None},
                CANARY_ENGINE: {"label": "Canary-Qwen-2.5B (English, GPU)", "installed": canary_installed(),
                               "mb": 4377, "languages": "en", "runtime": canary_python().is_file(),
                               "loaded": canary_worker_alive(), "progress": canary_snapshot()},
                DIAR_ENGINE: {"label": "MOSS-Transcribe-Diarize 0.9B (50+ langues, GPU)",
                              "installed": diar_installed(), "mb": 1836, "languages": "50+",
                              "runtime": diar_runtime_ok(), "loaded": diar_worker_alive(),
                              "progress": diar_snapshot()},
            }}


def stt_download_model():
    """Telecharge le modele Parakeet (int8, ~670 Mo) au premier usage."""
    folder = stt_model_dir()
    folder.mkdir(parents=True, exist_ok=True)
    total = sum(size for _, size in STT_FILES)
    with _stt["lock"]:
        _stt["progress"].update({"stage": "download", "done_bytes": 0,
                                 "total_bytes": total, "error": ""})
    try:
        for name, size in STT_FILES:
            target = folder / name
            if target.is_file() and (not size or target.stat().st_size == size):
                with _stt["lock"]:
                    _stt["progress"]["done_bytes"] += target.stat().st_size
                continue
            part = target.with_name(target.name + ".part")
            url = HF_RESOLVE.format(repo=STT_REPO, path=up.quote(name))
            log("dictee : telechargement de " + name)
            with requests.get(url, stream=True, timeout=(15, 120),
                              headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
                resp.raise_for_status()
                with open(part, "wb") as handle:
                    for chunk in resp.iter_content(1024 * 1024):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        with _stt["lock"]:
                            _stt["progress"]["done_bytes"] += len(chunk)
            part.replace(target)
        with _stt["lock"]:
            _stt["progress"].update({"stage": "done"})
        log("dictee : modele Parakeet telecharge dans " + str(folder))
    except Exception as exc:
        with _stt["lock"]:
            _stt["progress"].update({"stage": "error", "error": str(exc) or exc.__class__.__name__})
        for name, _size in STT_FILES:
            try:
                (folder / (name + ".part")).unlink()
            except OSError:
                pass
        raise


def get_stt_model():
    with _stt["lock"]:
        if _stt["recognizer"] is not None:
            return _stt["recognizer"]
        import sherpa_onnx
        if not stt_installed():
            stt_download_model()
        folder = stt_model_dir()
        _stt["recognizer"] = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(folder / "encoder.int8.onnx"),
            decoder=str(folder / "decoder.int8.onnx"),
            joiner=str(folder / "joiner.int8.onnx"),
            tokens=str(folder / "tokens.txt"),
            model_type="nemo_transducer",
            num_threads=max(1, min(4, os.cpu_count() or 4)),
            provider="cpu",
            decoding_method="greedy_search")
        return _stt["recognizer"]


def _decode_audio_16k(data):
    """Decode n'importe quel audio (webm/opus, wav, m4a...) en mono 16 kHz."""
    import av
    import numpy as np
    container = av.open(io.BytesIO(data))
    chunks = []
    try:
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
        for frame in container.decode(stream):
            frame.pts = None
            for out in resampler.resample(frame):
                chunks.append(np.asarray(out.to_ndarray(), dtype="float32").reshape(-1))
        try:
            for out in resampler.resample(None):
                chunks.append(np.asarray(out.to_ndarray(), dtype="float32").reshape(-1))
        except Exception:
            pass
    finally:
        container.close()
    if not chunks:
        return np.zeros(0, dtype="float32")
    audio = np.concatenate(chunks).astype("float32")
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if 1e-4 < peak < 0.25:
        audio = audio * (0.5 / peak)
    return audio


def _split_at_silences(audio, sr=16000, max_s=15.0, min_s=4.0):
    """Parakeet doit recevoir des morceaux de 15 s max, coupes dans un silence."""
    import numpy as np
    limit = int(max_s * sr)
    if len(audio) <= limit:
        return [audio]
    pieces = []
    start = 0
    total = len(audio)
    win = int(0.03 * sr)
    while total - start > limit:
        lo = start + int(min_s * sr)
        hi = min(total, start + limit)
        best_pos, best_rms = None, None
        pos = lo
        while pos + win <= hi:
            seg = audio[pos:pos + win]
            rms = float(np.sqrt(np.mean(seg * seg))) if seg.size else 0.0
            if best_rms is None or rms < best_rms:
                best_rms = rms
                best_pos = pos + win // 2
            pos += win
        cut = best_pos if best_pos is not None else hi
        pieces.append(audio[start:cut])
        start = cut
    if start < total:
        pieces.append(audio[start:])
    return pieces


def transcribe_audio(data, content_type):
    import numpy as np
    audio = _decode_audio_16k(data)
    if audio.size == 0:
        raise RuntimeError("audio vide")
    duration = len(audio) / 16000.0
    if STT_MODEL == CANARY_ENGINE:
        return transcribe_canary(audio), duration
    if STT_MODEL == DIAR_ENGINE:
        return transcribe_diar(audio), duration
    recognizer = get_stt_model()
    parts = []
    for chunk in _split_at_silences(audio):
        if chunk.size < 800:
            continue
        stream = recognizer.create_stream()
        stream.accept_waveform(16000, np.ascontiguousarray(chunk, dtype=np.float32))
        recognizer.decode_stream(stream)
        text = (stream.result.text or "").strip()
        if text:
            parts.append(text)
    return " ".join(parts).strip(), duration


# --------------------------------------------------------------------------- #
# Dictee Canary-Qwen-2.5B (optionnel, CrispASR CUDA, GPU, anglais)
# --------------------------------------------------------------------------- #

_CANARY = {"proc": None, "loaded": False, "progress": {"stage": "idle", "detail": "",
                                                        "done_bytes": 0, "total_bytes": CANARY_SIZE,
                                                        "error": ""}}
_CANARY_START_LOCK = threading.Lock()
_CANARY_INSTALL_LOCK = threading.Lock()
_CANARY_PROGRESS_LOCK = threading.Lock()


def canary_dir():
    return MODELS_DIR / "stt" / "canary-qwen-2.5b"


def canary_model_path():
    return canary_dir() / CANARY_FILE


def canary_runtime_dir():
    return canary_dir() / "runtime"


def canary_python():
    py = canary_runtime_dir() / "venv" / "Scripts" / "python.exe"
    return py if py.is_file() else None


def canary_snapshot():
    with _CANARY_PROGRESS_LOCK:
        return dict(_CANARY["progress"])


def _canary_progress(**patch):
    with _CANARY_PROGRESS_LOCK:
        _CANARY["progress"].update(patch)


def canary_model_ok():
    path = canary_model_path()
    try:
        return path.is_file() and path.stat().st_size == CANARY_SIZE
    except OSError:
        return False


def canary_installed():
    return canary_python() is not None and canary_model_ok()


def _canary_uv():
    runtime = canary_runtime_dir()
    runtime.mkdir(parents=True, exist_ok=True)
    uv_exe = runtime / "uv.exe"
    if uv_exe.is_file():
        return uv_exe
    donor = qwen_runtime_dir() / "uv.exe"
    if donor.is_file():
        try:
            uv_exe.write_bytes(donor.read_bytes())
            return uv_exe
        except OSError:
            pass
    _canary_progress(stage="runtime", detail="telechargement de l'outil d'installation")
    url = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
    archive = runtime / "uv.zip"
    with requests.get(url, stream=True, timeout=(10, 120),
                      headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
        resp.raise_for_status()
        with open(archive, "wb") as handle:
            for chunk in resp.iter_content(262144):
                if chunk:
                    handle.write(chunk)
    with zipfile.ZipFile(archive) as zf:
        member = next((name for name in zf.namelist() if name.lower().endswith("uv.exe")), None)
        if not member:
            raise RuntimeError("uv.exe absent de l'archive")
        uv_exe.write_bytes(zf.read(member))
    try:
        archive.unlink()
    except OSError:
        pass
    return uv_exe


def canary_install_runtime():
    """Installe Python 3.12 + crispasr (CUDA) dans models\\stt\\canary-qwen-2.5b\\runtime."""
    runtime = canary_runtime_dir()
    py = runtime / "venv" / "Scripts" / "python.exe"
    if py.is_file():
        return py
    uv_exe = _canary_uv()
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["UV_PYTHON_INSTALL_DIR"] = str(runtime / "python")
    _canary_progress(stage="runtime", detail="Python 3.12")
    log("canary-qwen : installation du runtime (Python 3.12)")
    _qwen_run([uv_exe, "venv", "--python", "3.12", runtime / "venv"], env, 900)
    _canary_progress(stage="runtime", detail="moteur CrispASR CUDA (plusieurs centaines de Mo)")
    log("canary-qwen : installation de crispasr (CUDA)")
    _qwen_run([uv_exe, "pip", "install", "--python", py, "numpy"], env, 600)
    _qwen_run([uv_exe, "pip", "install", "--python", py,
               "--extra-index-url", "https://crispstrobe.github.io/CrispASR/whl/cuda/",
               "--index-strategy", "unsafe-best-match", "crispasr"], env, 1800)
    if not py.is_file():
        raise RuntimeError("python du runtime introuvable apres installation")
    log("canary-qwen : runtime installe")
    return py


def canary_download_model():
    """Telecharge le GGUF q8_0 de Canary-Qwen-2.5B (~4,4 Go) depuis Hugging Face."""
    folder = canary_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = canary_model_path()
    if canary_model_ok():
        return target
    part = target.with_name(target.name + ".part")
    url = HF_RESOLVE.format(repo=CANARY_REPO, path=up.quote(CANARY_FILE))
    _canary_progress(stage="model", detail="Canary-Qwen-2.5B q8_0 (~4,4 Go)",
                     done_bytes=0, total_bytes=CANARY_SIZE)
    log("canary-qwen : telechargement de " + CANARY_FILE)
    done = 0
    try:
        with requests.get(url, stream=True, timeout=(15, 120),
                          headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
            resp.raise_for_status()
            with open(part, "wb") as handle:
                for chunk in resp.iter_content(4 * 1024 * 1024):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    done += len(chunk)
                    _canary_progress(done_bytes=done)
        if done != CANARY_SIZE:
            raise RuntimeError(f"taille inattendue ({done} octets au lieu de {CANARY_SIZE})")
        part.replace(target)
    except Exception:
        try:
            part.unlink()
        except OSError:
            pass
        raise
    log("canary-qwen : modele telecharge dans " + str(folder))
    return target


def canary_ensure():
    """Installe le runtime et telecharge le modele au premier usage."""
    if canary_installed():
        return
    with _CANARY_INSTALL_LOCK:
        try:
            if canary_python() is None:
                canary_install_runtime()
            if not canary_model_ok():
                canary_download_model()
            _canary_progress(stage="done", detail="", error="")
        except Exception as exc:
            _canary_progress(stage="error", error=str(exc) or exc.__class__.__name__)
            raise


def canary_worker_script():
    for folder in (BUNDLE_DIR, APP_DIR, Path(__file__).resolve().parent):
        path = folder / "canary_worker.py"
        if path.is_file():
            return path
    return None


def canary_worker_alive():
    proc = _CANARY["proc"]
    return bool(proc is not None and proc.poll() is None)


def canary_worker_stop():
    proc = _CANARY["proc"]
    _CANARY["proc"] = None
    _CANARY["loaded"] = False
    if not proc:
        return
    try:
        proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
        proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def canary_worker_start():
    with _CANARY_START_LOCK:
        return _canary_worker_start()


def _canary_worker_start():
    script = canary_worker_script()
    if not script:
        return None, "Fichier du moteur Canary-Qwen absent de cette version : reinstalle DebridAI."
    try:
        canary_ensure()
    except Exception as exc:
        return None, ("Installation de Canary-Qwen impossible : " + str(exc) +
                      " (verifie la connexion Internet).")
    if canary_worker_alive():
        return _CANARY["proc"], None
    canary_worker_stop()
    py = canary_python()
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_path = DATA / "canary_stt.log"
    try:
        err_handle = open(log_path, "w", encoding="utf-8", errors="replace")
    except OSError:
        err_handle = subprocess.DEVNULL
    try:
        # -P : retire le dossier du script (_MEI PyInstaller, avec python311.dll)
        # de sys.path, sinon le Python 3.12 du runtime echoue a l'import.
        proc = subprocess.Popen([str(py), "-P", str(script), str(canary_model_path())],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=err_handle, text=True, encoding="utf-8",
                                errors="replace", env=env, creationflags=flags,
                                cwd=str(canary_dir()))
    except Exception as exc:
        return None, "Lancement du moteur Canary-Qwen impossible : " + str(exc)
    finally:
        if err_handle is not subprocess.DEVNULL:
            try:
                err_handle.close()
            except OSError:
                pass
    first = _qwen_read(proc, 300)
    if not first or not first.get("ready"):
        try:
            proc.kill()
        except Exception:
            pass
        try:
            lines = [line.strip() for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                     if line.strip()]
            if lines:
                log("canary-qwen : echec du moteur : " + " | ".join(lines[-5:])[:1200])
        except OSError:
            pass
        return None, "Canary-Qwen n'a pas pu demarrer : " + ((first or {}).get("error") or "delai depasse")
    _CANARY["proc"] = proc
    _CANARY["loaded"] = True
    log("canary-qwen : moteur charge sur le GPU")
    return proc, None


def transcribe_canary(audio):
    import base64
    import numpy as np
    chunks = [c for c in _split_at_silences(audio, sr=16000, max_s=30.0, min_s=8.0) if c.size >= 800]
    if not chunks:
        return ""
    proc, error = canary_worker_start()
    if not proc:
        raise RuntimeError(error)
    payload = {"op": "transcribe", "chunks": [
        base64.b64encode(np.ascontiguousarray(c, dtype=np.float32).tobytes()).decode("ascii")
        for c in chunks]}
    try:
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()
    except Exception as exc:
        canary_worker_stop()
        raise RuntimeError("moteur Canary-Qwen arrete : " + str(exc)) from exc
    resp = _qwen_read(proc, 240)
    if not resp:
        canary_worker_stop()
        raise RuntimeError("Canary-Qwen n'a pas repondu a temps")
    if not resp.get("ok"):
        raise RuntimeError("Canary-Qwen : " + str(resp.get("error") or "echec"))
    return str(resp.get("text") or "").strip()


# --------------------------------------------------------------------------- #
# Dictee MOSS-Transcribe-Diarize 0.9B (optionnel, GPU, 50+ langues, locuteurs)
# --------------------------------------------------------------------------- #

DIAR_REPO = "OpenMOSS-Team/MOSS-Transcribe-Diarize"
DIAR_SHA = "79c675f0670cc2f824bcbcdd98263704f40f1f7e"
DIAR_SRC_URL = "https://codeload.github.com/OpenMOSS/MOSS-Transcribe-Diarize/tar.gz/" + DIAR_SHA
DIAR_FILES = [
    ("added_tokens.json", 707), ("chat_template.jinja", 4762), ("config.json", 2335),
    ("configuration_moss_transcribe_diarize.py", 2663), ("generation_config.json", 107),
    ("merges.txt", 1671853), ("model-00000-of-00001.safetensors", 1817113576),
    ("model.safetensors.index.json", 65401), ("modeling_moss_transcribe_diarize.py", 15101),
    ("preprocessor_config.json", 315), ("processing_moss_transcribe_diarize.py", 10975),
    ("processor_config.json", 292), ("special_tokens_map.json", 613),
    ("tokenizer.json", 11423222), ("tokenizer_config.json", 503), ("vocab.json", 2776833),
]
DIAR_TOTAL = sum(size for _, size in DIAR_FILES)
_DIAR = {"proc": None, "loaded": False,
         "progress": {"stage": "idle", "detail": "", "done_bytes": 0,
                      "total_bytes": DIAR_TOTAL, "error": ""}}
_DIAR_LOCK = threading.Lock()
_DIAR_START_LOCK = threading.Lock()


def diar_root():
    return MODELS_DIR / "stt" / "moss-transcribe-diarize"


def diar_runtime_dir():
    return diar_root() / "runtime"


def diar_code_dir():
    return diar_root() / "code"


def diar_model_dir():
    return diar_root() / "model"


def diar_python():
    py = diar_runtime_dir() / "venv" / "Scripts" / "python.exe"
    return py if py.is_file() else None


def diar_snapshot():
    with _DIAR_LOCK:
        return dict(_DIAR["progress"])


def _diar_progress(**patch):
    with _DIAR_LOCK:
        _DIAR["progress"].update(patch)


# Marqueur de runtime complet (teste avant de creer ready.txt).
def diar_runtime_ok():
    return bool((diar_runtime_dir() / "ready.txt").is_file() and diar_python())


def diar_installed():
    return (diar_runtime_ok()
            and (diar_code_dir() / "moss_transcribe_diarize" / "__init__.py").is_file()
            and all((diar_model_dir() / name).is_file() for name, _ in DIAR_FILES))


def diar_install_runtime():
    runtime = diar_runtime_dir()
    runtime.mkdir(parents=True, exist_ok=True)
    uv = runtime / "uv.exe"
    moss_uv = moss_runtime_dir() / "uv.exe"
    if not uv.is_file() and moss_uv.is_file():
        shutil.copyfile(moss_uv, uv)
    if not uv.is_file():
        _diar_progress(stage="runtime", detail="telechargement de l'outil d'installation")
        url = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
        archive = runtime / "uv.zip"
        with requests.get(url, stream=True, timeout=(10, 120),
                          headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
            resp.raise_for_status()
            with open(archive, "wb") as handle:
                for chunk in resp.iter_content(262144):
                    if chunk:
                        handle.write(chunk)
        with zipfile.ZipFile(archive) as zf:
            member = next((name for name in zf.namelist() if name.lower().endswith("uv.exe")), None)
            if not member:
                raise RuntimeError("uv.exe absent de l'archive")
            uv.write_bytes(zf.read(member))
        try:
            archive.unlink()
        except OSError:
            pass
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    moss_py_dir = moss_runtime_dir() / "python"
    env["UV_PYTHON_INSTALL_DIR"] = str(moss_py_dir if moss_py_dir.is_dir() else runtime / "python")
    env["UV_CACHE_DIR"] = str(moss_data_dir() / "uvcache")
    py = runtime / "venv" / "Scripts" / "python.exe"
    _diar_progress(stage="runtime", detail="Python 3.12")
    if not py.is_file():
        _qwen_run([uv, "venv", "--python", "3.12", runtime / "venv"], env, 900)
    _diar_progress(stage="runtime", detail="PyTorch CUDA (plusieurs Go)")
    _qwen_run([uv, "pip", "install", "--python", py, "torch==2.9.1+cu128", "torchaudio==2.9.1+cu128",
               "--index-url", "https://download.pytorch.org/whl/cu128"], env, 5400)
    _diar_progress(stage="runtime", detail="dependances MOSS-Transcribe-Diarize")
    _qwen_run([uv, "pip", "install", "--python", py, "transformers==5.27.1", "safetensors>=0.6.2",
               "numpy>=1.26,<3", "librosa>=0.11.0", "soundfile>=0.12", "soxr>=0.5", "accelerate",
               "huggingface_hub", "packaging", "tqdm", "pyyaml"], env, 3600)
    _diar_progress(stage="runtime", detail="code du modele MOSS-Transcribe-Diarize")
    code = diar_code_dir()
    code.mkdir(parents=True, exist_ok=True)
    archive = runtime / "moss-transcribe-diarize.tar.gz"
    with requests.get(DIAR_SRC_URL, stream=True, timeout=(15, 120),
                      headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
        resp.raise_for_status()
        with open(archive, "wb") as handle:
            for chunk in resp.iter_content(262144):
                if chunk:
                    handle.write(chunk)
    prefix = "MOSS-Transcribe-Diarize-" + DIAR_SHA + "/moss_transcribe_diarize/"
    extracted = False
    with tarfile.open(archive, "r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile() or not member.name.startswith(prefix):
                continue
            rel = member.name[len("MOSS-Transcribe-Diarize-" + DIAR_SHA + "/"):]
            target = code / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            data = tf.extractfile(member)
            if data is not None:
                target.write_bytes(data.read())
                extracted = True
    try:
        archive.unlink()
    except OSError:
        pass
    if not extracted or not (code / "moss_transcribe_diarize" / "__init__.py").is_file():
        raise RuntimeError("code moss_transcribe_diarize absent de l'archive")
    if not py.is_file():
        raise RuntimeError("python du runtime MOSS-Transcribe-Diarize introuvable")
    _diar_progress(stage="runtime", detail="verification de la carte graphique")
    check = subprocess.run([str(py), "-c", "import torch; print(torch.cuda.is_available())"],
                           capture_output=True, text=True, timeout=240, env=env)
    if "True" not in (check.stdout or ""):
        raise RuntimeError("PyTorch CUDA indisponible dans le runtime MOSS-Transcribe-Diarize")
    (runtime / "ready.txt").write_text(APP_VERSION, encoding="utf-8")


def diar_download_model():
    folder = diar_model_dir()
    folder.mkdir(parents=True, exist_ok=True)
    done = 0
    for name, size in DIAR_FILES:
        target = folder / name
        if target.is_file() and (not size or target.stat().st_size == size):
            done += target.stat().st_size
            _diar_progress(stage="model", detail=name, done_bytes=done)
            continue
        _diar_progress(stage="model", detail=name, done_bytes=done)
        part = target.with_name(target.name + ".part")
        url = HF_RESOLVE.format(repo=DIAR_REPO, path=up.quote(name))
        with requests.get(url, stream=True, timeout=(15, 120),
                          headers={"User-Agent": f"DebridAI/{APP_VERSION}"}) as resp:
            resp.raise_for_status()
            with open(part, "wb") as handle:
                for chunk in resp.iter_content(1024 * 1024):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    done += len(chunk)
                    _diar_progress(done_bytes=min(done, DIAR_TOTAL))
        part.replace(target)


def diar_ensure():
    """Installe le moteur et telecharge le modele au premier usage."""
    if diar_installed():
        return
    with _DIAR_START_LOCK:
        try:
            if not diar_runtime_ok() or not (diar_code_dir() / "moss_transcribe_diarize" / "__init__.py").is_file():
                diar_install_runtime()
            _diar_progress(stage="model", done_bytes=0)
            diar_download_model()
            _diar_progress(stage="done", detail="", error="")
        except Exception as exc:
            _diar_progress(stage="error", error=str(exc) or exc.__class__.__name__)
            raise


def diar_worker_script():
    for folder in (BUNDLE_DIR, APP_DIR, Path(__file__).resolve().parent):
        path = folder / "diar_worker.py"
        if path.is_file():
            return path
    return None


def diar_worker_alive():
    proc = _DIAR["proc"]
    return bool(proc is not None and proc.poll() is None)


def diar_worker_stop():
    proc = _DIAR["proc"]
    _DIAR["proc"] = None
    _DIAR["loaded"] = False
    if not proc:
        return
    try:
        proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
        proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def diar_worker_start():
    if diar_worker_alive() and _DIAR["loaded"]:
        return _DIAR["proc"], None
    script = diar_worker_script()
    if not script:
        return None, "Fichier du moteur de dictee MOSS absent de cette version : reinstalle DebridAI."
    try:
        diar_ensure()
    except Exception as exc:
        return None, "Installation de MOSS-Transcribe-Diarize impossible : " + (str(exc) or exc.__class__.__name__)
    diar_worker_stop()
    env = external_python_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_path = DATA / "diar_worker.log"
    try:
        err_handle = open(log_path, "w", encoding="utf-8", errors="replace")
    except OSError:
        err_handle = subprocess.DEVNULL
    try:
        proc = subprocess.Popen([str(diar_python()), "-P", str(script), str(diar_model_dir()), str(diar_code_dir())],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=err_handle, text=True, encoding="utf-8",
                                errors="replace", env=env, creationflags=flags,
                                cwd=str(diar_root()))
    except Exception as exc:
        return None, "Lancement du moteur de dictee MOSS impossible : " + str(exc)
    finally:
        if err_handle is not subprocess.DEVNULL:
            try:
                err_handle.close()
            except OSError:
                pass
    first = _qwen_read(proc, 420)
    if not first or not first.get("ready"):
        try:
            proc.kill()
        except Exception:
            pass
        return None, "MOSS-Transcribe-Diarize n'a pas pu demarrer : " + ((first or {}).get("error") or "delai depasse")
    _DIAR["proc"] = proc
    _DIAR["loaded"] = True
    return proc, None


def transcribe_diar(audio):
    import wave
    import numpy as np
    proc, error = diar_worker_start()
    if not proc:
        raise RuntimeError(error)
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="debridai-diar-")
    os.close(fd)
    try:
        pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2")
        with wave.open(path, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(pcm.tobytes())
        try:
            proc.stdin.write(json.dumps({"op": "transcribe", "audio": path}) + "\n")
            proc.stdin.flush()
        except Exception as exc:
            diar_worker_stop()
            raise RuntimeError("moteur MOSS-Transcribe-Diarize arrete : " + str(exc)) from exc
        resp = _qwen_read(proc, 600)
        if not resp:
            diar_worker_stop()
            raise RuntimeError("MOSS-Transcribe-Diarize n'a pas repondu a temps")
        if not resp.get("ok"):
            raise RuntimeError("MOSS-Transcribe-Diarize : " + str(resp.get("error") or "echec"))
        raw = str(resp.get("raw") or "").strip()
        if raw:
            log("dictee MOSS : " + raw.replace("\n", " | ")[:400])
        return str(resp.get("text") or "").strip()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# Dossier de travail
# --------------------------------------------------------------------------- #

WORKSPACE_FILE = DATA / "workspace.json"
_ws_lock = threading.Lock()


def get_workspace():
    try:
        data = json.loads(WORKSPACE_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    path = data.get("path")
    if path and not Path(path).is_dir():
        path = None
    return {"path": path, "allow_run": bool(data.get("allow_run"))}


def set_workspace(path, allow_run=None):
    current = get_workspace()
    if path:
        raw = str(path).strip().strip('"').strip("'")
        raw = os.path.expandvars(os.path.expanduser(raw))
        try:
            target = Path(raw).resolve()
        except OSError as exc:
            return {"ok": False, "error": f"chemin invalide : {exc}"}
        if not target.is_dir():
            return {"ok": False, "error": f"Dossier introuvable : {target}"}
        path = str(target)
    else:
        # allow_run seul (case cochee) ne doit pas fermer le dossier ouvert.
        path = current["path"] if allow_run is not None else None
    allow = current["allow_run"] if allow_run is None else bool(allow_run)
    with _ws_lock:
        WORKSPACE_FILE.write_text(json.dumps({"path": path, "allow_run": allow},
                                             ensure_ascii=False, indent=2),
                                  encoding="utf-8")
    return {"ok": True, "path": path, "allow_run": allow}


def safe_path(rel):
    ws = get_workspace()
    if not ws["path"]:
        raise ValueError("aucun dossier n'est ouvert")
    root = Path(ws["path"]).resolve()
    raw = str(rel or ".").strip().strip('"').strip("'")
    target = (root / raw).resolve()
    if target != root and root not in target.parents:
        raise ValueError("chemin en dehors du dossier ouvert : " + raw)
    return target


def decode_file(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def tool_list(rel=".", limit=120):
    target = safe_path(rel)
    if target.is_file():
        return f"{target.name} est un fichier : utilise read."
    entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    if not entries:
        return f"Le dossier {rel} est vide."
    lines = []
    for entry in entries[:limit]:
        try:
            if entry.is_dir():
                lines.append(f"[dossier] {entry.name}/  ({sum(1 for _ in entry.iterdir())} elements)")
            else:
                lines.append(f"[fichier] {entry.name}  ({human_size(entry.stat().st_size)})")
        except OSError:
            lines.append(f"[illisible] {entry.name}")
    if len(entries) > limit:
        lines.append(f"... et {len(entries) - limit} autres entrees")
    return "\n".join(lines)


def tool_read(rel, start=1, count=160):
    target = safe_path(rel)
    if target.is_dir():
        return "C'est un dossier : utilise list."
    size = target.stat().st_size
    if size > MAX_FILE_BYTES:
        return f"Fichier trop gros ({human_size(size)}), limite {human_size(MAX_FILE_BYTES)}."
    raw = target.read_bytes()
    if b"\x00" in raw[:4096]:
        return f"Fichier binaire ({human_size(size)}), non lisible en texte."
    rows = decode_file(raw).splitlines()
    start = max(1, int(start or 1))
    count = max(1, min(400, int(count or 160)))
    chunk = rows[start - 1:start - 1 + count]
    if not chunk:
        return f"{rel} ne contient que {len(rows)} lignes : rien a partir de la ligne {start}."
    body = "\n".join(f"{index + start:>5}| {line}" for index, line in enumerate(chunk))
    return f"{rel} : lignes {start} a {start + len(chunk) - 1} sur {len(rows)}\n{body}"


def tool_search(pattern, glob="*", limit=60):
    root = safe_path(".")
    pattern = str(pattern or "").strip()
    if not pattern:
        return "Motif vide."
    try:
        regex = re.compile(pattern, re.I)
    except re.error:
        regex = re.compile(re.escape(pattern), re.I)
    hits, scanned = [], 0
    for path in root.rglob(glob or "*"):
        if len(hits) >= limit or scanned >= 800:
            break
        if any(part in SKIP_DIRS for part in path.parts) or not path.is_file():
            continue
        scanned += 1
        try:
            if path.stat().st_size > 1_000_000:
                continue
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:4096]:
            continue
        for number, line in enumerate(decode_file(raw).splitlines(), 1):
            if regex.search(line):
                hits.append(f"{path.relative_to(root)}:{number}: {line.strip()[:200]}")
                if len(hits) >= limit:
                    break
    if not hits:
        return f"Aucune ligne ne contient \"{pattern}\" (glob {glob}, {scanned} fichiers examines)."
    return "\n".join(hits)


def tool_write(rel, content):
    target = safe_path(rel)
    if target.is_dir():
        return "C'est un dossier : indique un nom de fichier."
    if len(content) > MAX_WRITE_CHARS:
        return f"Contenu trop long ({len(content)} caracteres, limite {MAX_WRITE_CHARS})."
    target.parent.mkdir(parents=True, exist_ok=True)
    existed = target.exists()
    data = content.encode("utf-8")
    target.write_bytes(data)
    return (f"{'Remplace' if existed else 'Cree'} : {rel} ({human_size(len(data))}, "
            f"{len(content.splitlines())} lignes)")


def tool_run(command):
    ws = get_workspace()
    if not ws["allow_run"]:
        return "Les commandes ne sont pas autorisees : coche la case dans le panneau du dossier."
    if not ws["path"]:
        return "Aucun dossier ouvert."
    try:
        proc = subprocess.run(command, shell=True, cwd=ws["path"], timeout=RUN_TIMEOUT,
                              capture_output=True)
    except subprocess.TimeoutExpired:
        return f"Commande interrompue apres {RUN_TIMEOUT} s."
    except Exception as exc:
        return f"Echec : {type(exc).__name__} : {exc}"
    out = decode_file(proc.stdout + proc.stderr).strip()[:MAX_TOOL_CHARS]
    return f"code de sortie {proc.returncode}\n{out or '(aucune sortie)'}"


APPROVALS = {}
APPROVAL_LOCK = threading.Lock()


def request_approval(emit, kind, title, detail, cancelled, timeout=300):
    token = f"ap-{int(time.time() * 1000)}-{threading.get_ident()}"
    box = {"event": threading.Event(), "ok": False}
    with APPROVAL_LOCK:
        APPROVALS[token] = box
    emit("approval", id=token, kind=kind, title=title, detail=detail)
    deadline = time.time() + timeout
    last_ping = 0.0
    while time.time() < deadline:
        if cancelled.is_set() or box["event"].wait(0.3):
            break
        # Un ping regulier detecte un client parti (l'ecriture echoue -> annulation),
        # sinon l'agent attendrait l'accord jusqu'au bout du delai.
        if time.time() - last_ping > 2:
            last_ping = time.time()
            emit("ping")
    with APPROVAL_LOCK:
        APPROVALS.pop(token, None)
    return box["ok"]


# --------------------------------------------------------------------------- #
# Prompts
# --------------------------------------------------------------------------- #

CHAT_SYSTEM = """Tu es DebridAI, un assistant local qui tourne sur l'ordinateur de l'utilisateur.
Tu reponds dans la langue de l'utilisateur (anglais par defaut), en markdown, de facon directe et concrete.
- Va droit au but : la reponse d'abord, les details ensuite.
- Utilise des listes courtes, du gras et des blocs de code quand c'est utile.
- Si un contexte web est fourni, appuie-toi dessus et cite les sources sous la forme [1], [2].
- Si une information manque, dis-le ; n'invente ni chiffre ni source.
- Recopie les noms propres, les organismes et les adresses tels quels : ne les reformule pas et n'invente jamais une URL.
- Respecte la quantite demandee : si on demande trois elements, donne-en trois.
- Ne termine pas par une liste de sources : l'interface les affiche.
- Reponds a la question posee, pas a cote : donne des noms et des faits concrets avant toute analyse.
- Ne commente pas la qualite des sources ni les classements eux-memes, sauf si on te le demande.
- Jamais de tableau sans ligne d'en-tetes : utilise une liste a la place."""


def chat_system_prompt():
    """Message systeme du mode Chat, avec le role choisi par l'utilisateur."""
    text = (SYSTEM_PROMPT or "").strip()
    if not text:
        return CHAT_SYSTEM
    if SYSTEM_PROMPT_MODE == "replace":
        return text
    first, _, rest = CHAT_SYSTEM.partition("\n")
    match = re.match(r"Tu es\s+(.+)$", text)
    if match and "\n" not in text:
        role = (f"Tu es {match.group(1)} Tu travailles dans le cadre de DebridAI, "
                "sur l'ordinateur de l'utilisateur.")
    else:
        role = text
    return role + (("\n" + rest) if rest else "")


QUERY_SYSTEM = """Tu prepares une recherche web. Reponds uniquement par un objet JSON :
{"queries": ["requete 1", "requete 2"]}
1 a 3 requetes courtes, precises, ecrites comme dans Google. Aucun autre texte."""

WORK_SYSTEM = """Tu es un agent qui travaille dans un dossier de l'ordinateur de l'utilisateur.
Tu ne discutes pas : tu decides de la prochaine action.
Tu reponds TOUJOURS par un unique objet JSON, sans texte avant ni apres, sans balise de code.

Actions disponibles :
{"action": "list", "path": ".", "why": "..."}
{"action": "read", "path": "notes.txt", "start": 1, "lines": 160, "why": "..."}
{"action": "search", "pattern": "texte", "glob": "*.txt", "why": "..."}
{"action": "write", "path": "resultat.md", "content": "...", "why": "..."}
{"action": "run", "command": "commande", "why": "..."}
{"action": "final", "answer": "..."}

Regles :
- Chemins relatifs au dossier ouvert, jamais absolus, jamais en dehors (pas de "..").
- Avant d'ecrire : list puis read pour connaitre l'existant. N'invente jamais le contenu d'un fichier.
- "content" d'un write remplace tout le fichier : mets le contenu complet et definitif.
- write et run demandent l'accord de l'utilisateur : une seule action a la fois, et "why" explique en une phrase.
- N'execute une commande que si c'est necessaire, et jamais destructive.
- Termine par "final" des que la demande est satisfaite : reponse courte en francais, avec les chemins concernes.
- Une seule action "final" repond a l'utilisateur : le champ "why" est une intention courte, jamais une reponse.
- Ne refais jamais deux fois la meme action avec le meme argument (meme commande, meme fichier, meme URL, meme recherche) : si elle n'a rien donne, change d'approche.
- Des qu'une commande reussit (code de sortie 0) et que le resultat attendu est la, la demande est satisfaite : ne recommence pas, verifie avec "list" si besoin, puis termine par "final".
- Aucun texte hors du JSON."""

WORK_WEB_ADDON = """
Recherche web (activee par l'utilisateur avec le bouton Web) :
{"action": "web", "query": "mots cles pour une recherche Internet", "why": "..."}
{"action": "web", "url": "https://adresse-directe", "why": "..."}
- "web" avec "query" : cherche sur Internet (1 a 3 resultats retenus, pages luent tronquees).
- "web" avec "url" : lit une page precise (adresse http ou https complete).
- N'invente jamais une URL ni une version : cherche d'abord, puis utilise l'URL trouvee.
- Ne lis jamais deux fois la meme URL et ne relance pas deux fois la meme recherche : si une page ne donne pas ce que tu cherches, essaie une autre URL ou tire la conclusion avec ce que tu as.
- Si une commande "run" a deja telecharge le fichier (code de sortie 0), ne la relance pas : verifie avec "list" puis termine par "final".
- Cite les sources [1], [2] dans le champ "answer" de "final" quand tu t'appuies sur une page.
"""


def work_system(web=False):
    if web:
        return WORK_SYSTEM + WORK_WEB_ADDON
    return WORK_SYSTEM + "\nAucune action web n'est disponible pour ce tour (bouton Web desactive)."


def parse_json_obj(text):
    if not text:
        return None
    raw = re.sub(r"```(?:json)?", "", text, flags=re.I)
    decoder = json.JSONDecoder()
    index = raw.find("{")
    while index != -1:
        try:
            obj, _ = decoder.raw_decode(raw[index:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        index = raw.find("{", index + 1)
    return None


# --------------------------------------------------------------------------- #
# Pieces jointes : documents (texte, PDF, DOCX) et images (vision du modele)
# --------------------------------------------------------------------------- #

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
IMAGE_MIMES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp"}
TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".py",
             ".js", ".ts", ".html", ".htm", ".css", ".xml", ".yaml", ".yml",
             ".ini", ".bat", ".ps1", ".sh", ".sql", ".c", ".h", ".cpp",
             ".java", ".rs", ".go"}
DOC_EXTS = {".pdf", ".docx"}
ATTACH_MAX_FILES = 6
ATTACH_IMAGE_BYTES = 8 * 1024 * 1024
ATTACH_DOC_BYTES = 16 * 1024 * 1024
ATTACH_DOC_CHARS = 20000
ATTACH_TOTAL_CHARS = 36000


def _unpack_attachment(item):
    if not isinstance(item, dict):
        return None, "piece jointe invalide"
    name = clean_text(Path(str(item.get("name") or "fichier")).name, 120) or "fichier"
    mime = clean_text(item.get("mime"), 80).lower()
    raw = str(item.get("data") or "").strip()
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        blob = base64.b64decode(raw, validate=False)
    except Exception:
        return None, f"{name} : contenu illisible"
    if not blob:
        return None, f"{name} : fichier vide"
    return {"name": name, "mime": mime, "blob": blob}, None


def pdf_text(blob):
    try:
        from pypdf import PdfReader
    except ImportError:
        raise RuntimeError("lecture PDF indisponible : pip install pypdf")
    reader = PdfReader(io.BytesIO(blob))
    pages = []
    for page in reader.pages:
        try:
            pages.append((page.extract_text() or "").strip())
        except Exception:
            pages.append("")
    return "\n\n".join(page for page in pages if page)


def docx_text(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8", "replace")
    xml = re.sub(r"</w:p\s*>", "\n", xml)
    xml = re.sub(r"</w:tab\s*>", "\t", xml)
    return htmllib.unescape(re.sub(r"<[^>]+>", "", xml))


def prepare_attachments(items):
    """Verifie les fichiers joints et renvoie (documents, images, erreurs)."""
    docs, images, errors = [], [], []
    for item in (items or [])[:ATTACH_MAX_FILES]:
        packed, error = _unpack_attachment(item)
        if error:
            errors.append(error)
            continue
        name, mime, blob = packed["name"], packed["mime"], packed["blob"]
        ext = Path(name).suffix.lower()
        if mime.startswith("image/") or ext in IMAGE_EXTS:
            if len(blob) > ATTACH_IMAGE_BYTES:
                errors.append(f"{name} : image trop lourde (8 Mo max)")
                continue
            if not mime.startswith("image/"):
                mime = IMAGE_MIMES.get(ext, "image/png")
            images.append({"name": name, "kind": "image", "mime": mime,
                           "b64": base64.b64encode(blob).decode("ascii")})
            continue
        if ext not in TEXT_EXTS and ext not in DOC_EXTS:
            errors.append(f"{name} : format non pris en charge")
            continue
        if len(blob) > ATTACH_DOC_BYTES:
            errors.append(f"{name} : fichier trop lourd (16 Mo max)")
            continue
        try:
            if ext == ".pdf":
                text = pdf_text(blob)
            elif ext == ".docx":
                text = docx_text(blob)
            else:
                try:
                    text = blob.decode("utf-8")
                except UnicodeDecodeError:
                    text = blob.decode("cp1252", "replace")
        except Exception as exc:
            errors.append(f"{name} : {clean_text(exc, 140)}")
            continue
        text = re.sub(r"\f", "\n", text).strip()
        if not text:
            errors.append(f"{name} : aucun texte extrait")
            continue
        docs.append({"name": name, "kind": "document", "chars": len(text),
                     "text": text[:ATTACH_DOC_CHARS], "cut": len(text) > ATTACH_DOC_CHARS})

    budget, kept = ATTACH_TOTAL_CHARS, []
    for doc in docs:
        if budget <= 0:
            errors.append("document(s) ignore(s) : limite de contexte atteinte")
            break
        if len(doc["text"]) > budget:
            doc["text"] = doc["text"][:budget]
            doc["cut"] = True
        budget -= len(doc["text"])
        kept.append(doc)
    return kept, images, errors


def attachment_block(docs):
    if not docs:
        return ""
    parts = ["PIECES JOINTES FOURNIES PAR L'UTILISATEUR :"]
    for doc in docs:
        note = " (extrait tronque)" if doc.get("cut") else ""
        parts.append(f"=== {doc['name']} - {doc['chars']} caracteres{note} ===\n{doc['text']}")
    parts.append("Appuie-toi sur ces documents pour repondre, et cite le nom du "
                 "fichier quand tu t'en sers.")
    return "\n\n".join(parts)


def user_message(content, images):
    """Message utilisateur au format OpenAI (texte + images pour la vision)."""
    if not images:
        return {"role": "user", "content": content}
    parts = [{"type": "text", "text": content}]
    for image in images:
        parts.append({"type": "image_url",
                      "image_url": {"url": f"data:{image['mime']};base64,{image['b64']}"}})
    return {"role": "user", "content": parts}


def model_vision():
    model = get_model()
    return bool(model and find_mmproj(Path(model["path"])))


# --------------------------------------------------------------------------- #
# Tours de conversation
# --------------------------------------------------------------------------- #

CANCEL = {}
CANCEL_LOCK = threading.Lock()


# Question d'actualite : la recherche web s'active toute seule.
# Volontairement etroit : « aujourd'hui » ou « recemment » seuls declenchaient la
# recherche pour des questions hors sujet (et faisaient attendre pour rien).
NEWS_HINT = re.compile(
    r"\b(?:actualit[ée]s?|actu|infos? du jour|derni[èe]res? (?:nouvelles|infos|actualit[ée]s)|"
    r"cette semaine|ce mois[- ]ci|ces derniers jours|quoi de neuf|news|infos? r[ée]centes)\b",
    re.I)


def auto_web_wanted(text):
    return bool(NEWS_HINT.search(str(text or "")))


def history_content(message):
    """Texte d'un tour precedent, pieces jointes comprises."""
    content = str(message.get("content") or "")
    for attachment in message.get("attachments") or []:
        if attachment.get("text"):
            content += f"\n\n[PIECE JOINTE : {attachment.get('name')}]\n{attachment['text']}"
        elif attachment.get("kind") == "image":
            content += f"\n[image jointe : {attachment.get('name')}]"
    return content


def trim_history(messages, limit=14, chars=60000):
    kept, total = [], 0
    for message in reversed(messages):
        content = history_content(message)
        if len(content) > 8000:
            content = content[:8000] + "\n[...]"
        total += len(content)
        if len(kept) >= limit or total > chars:
            break
        kept.append({"role": message["role"], "content": content})
    return list(reversed(kept))


def chat_turn(text, conv, mode, web, emit, cancelled, docs=None, images=None):
    """Chat : reponse directe, avec recherche web facultative."""
    load_step = None
    if not (LLM.get("state") == "ready" and llm_ready()):
        load_step = emit_step(emit, "Chargement du modele local", "server")
    if not ensure_model():
        if load_step:
            end_step(emit, load_step, "echec", "failed")
        emit("error", message="Le modele n'a pas pu demarrer. " +
             (LLM.get("error") or "Voir la console."))
        return
    if load_step:
        end_step(emit, load_step, "modele pret")

    if images and not model_vision():
        emit("notice", message="Aucun fichier mmproj a cote de ce modele : "
                               "l'image jointe ne sera pas analysee.")
        images = []
    attached = attachment_block(docs or [])

    history = trim_history(conv["messages"][:-1])
    sources = []
    if web:
        step = emit_step(emit, "Preparation de la recherche", "think")
        queries = [clean_query(text)[:120] or text[:120]]
        try:
            reply, _ = llm_complete(
                [{"role": "system", "content": QUERY_SYSTEM + "\nNous sommes le " + today_fr()
                  + " : vise l'actualite la plus recente, pas les annees passees."},
                 {"role": "user", "content": text}], temperature=0.2, max_tokens=200)
            parsed = parse_json_obj(reply) or {}
            found = [clean_query(q)[:140] for q in (parsed.get("queries") or [])
                     if isinstance(q, str)]
            queries = [q for q in found if len(q) > 2][:3] or queries
        except Exception:
            pass
        base_q = keyword_query(text, 6)
        if len(base_q) > 2:
            extras = [base_q]
            if NEWS_HINT.search(text):
                extras.insert(0, f"{base_q} {today_fr()}")
            for extra in extras:
                if not any(extra.lower() == q.lower() for q in queries):
                    queries.append(extra)
        queries = scoped_queries(text, queries)[:3]
        terms = search_terms(text)
        end_step(emit, step, " | ".join(queries))

        step = emit_step(emit, "Recherche : " + " | ".join(queries), "search")
        log("recherche web : " + " | ".join(queries))
        rows, per_engine = run_search(queries, DEFAULT_ENGINES)
        end_step(emit, step, f"{len(rows)} resultats" +
                 (" · " + ", ".join(f"{engine_label(k)} {v}" for k, v in per_engine.items())
                  if per_engine else ""))

        queue_rows = list(rows)
        seen_urls, read_count = set(), 0

        def read_from_queue(max_read, target):
            nonlocal read_count
            while queue_rows and len(sources) < target and read_count < max_read:
                if cancelled.is_set():
                    emit("cancelled")
                    return
                row = queue_rows.pop(0)
                key = norm_url(row["url"])
                if key in seen_urls or bad_result_url(row["url"]):
                    continue
                seen_urls.add(key)
                read_count += 1
                domain = up.urlsplit(row["url"]).netloc
                step = emit_step(emit, "Lecture : " + (domain or row["url"]), "read")
                page = fetch_page(row["url"])
                if page and page["chars"] >= MIN_PAGE_CHARS:
                    if page_relevant(page.get("title") or row["title"], page["text"], terms):
                        sources.append({"id": len(sources) + 1, "title": row["title"],
                                        "url": row["url"], "domain": domain,
                                        "engines": row["engines"], "snippet": row["snippet"],
                                        "read": True, "text": page["text"]})
                        end_step(emit, step, f"{page['chars']} caracteres extraits")
                        emit("sources", sources=sources)
                    else:
                        end_step(emit, step, "page hors sujet, ignoree", "failed")
                else:
                    end_step(emit, step, FETCH_ERROR or
                             ("page illisible" if not page else "page trop courte"), "failed")

        read_from_queue(8, MAX_SOURCES)
        if len(sources) < 2 and not cancelled.is_set():
            # Deuxieme passe : autres formulations et autres moteurs.
            extra = []
            for q in ([base_q, f"{base_q} {today_fr()}"] if base_q else []) + list(queries):
                if q and q not in extra:
                    extra.append(q)
            extra = extra[:2] or queries[:2]
            step = emit_step(emit, "Nouvelle recherche : " + " | ".join(extra), "search")
            try:
                rows2, _ = run_search(extra, ["yahoo", "duckduckgo", "google", "bing"])
            except Exception:
                rows2 = []
            end_step(emit, step, f"{len(rows2)} resultats")
            queue_rows.extend(rows2)
            read_from_queue(6, MAX_SOURCES)
        emit("sources", sources=sources)
        if not sources:
            emit("notice", message="Aucun resultat web exploitable : reponse avec les connaissances du modele.")

    user_content = text
    if web and sources:
        blocks = []
        for source in sources:
            body = (source.get("text") or source.get("snippet") or "")[:SOURCE_CHARS]
            if not body:
                continue
            note = "" if source.get("text") else \
                "(extrait de resultat de recherche : page non lue)\n"
            blocks.append(f"[{source['id']}] {source['title']}\nURL : {source['url']}\n{note}{body}")
        context = "\n\n---\n\n".join(blocks)
        user_content = (
            f"QUESTION :\n{text}\n\nSOURCES (nous sommes le {today_fr()}) :\n{context[:24000]}\n\n"
            "Reponds maintenant. Commence par les elements concrets directement en rapport "
            "avec la question (nom + une ligne chacun), puis les details. Cite les sources [n]. "
            "Respecte le nombre demande par la question (trois si on demande trois) et n'ajoute "
            "pas de liste bonus. Date l'evenement raconte, pas la date de publication de "
            "l'article : la liste doit rester coherente avec les dates du texte. Recopie les noms "
            "propres et les organismes exactement comme dans les sources, sans reformuler. "
            "N'affirme un chiffre que si une source LUE le contient ; sinon ecris (non confirme). "
            "Pas de tableau sans en-tetes, pas de commentaire sur les classements eux-memes.")
    elif web:
        user_content = (f"QUESTION :\n{text}\n\nAucune source exploitable n'a ete trouvee. "
                        "Dis-le en une phrase, puis reponds avec tes connaissances.")

    if attached:
        user_content = (user_content + "\n\n" + attached).strip()

    messages = [{"role": "system", "content": chat_system_prompt()}] + history + \
               [user_message(user_content, images or [])]
    step = emit_step(emit, "Redaction de la reponse", "write")
    emit("answer_start")
    reasoning = []
    finish = {}
    answer = llm_stream(messages, lambda piece: emit("delta", text=piece),
                        on_reasoning=lambda piece: reasoning.append(piece),
                        temperature=0.6, max_tokens=MAX_ANSWER_TOKENS, cancelled=cancelled,
                        finish=finish)
    end_step(emit, step, f"{len(answer)} caracteres")
    if finish.get("reason") == "length":
        emit("notice", message="Reponse coupee par la limite de tokens : elle est incomplete.")
    emit("done", answer=answer, sources=take_sources(sources),
         reasoning=clean_text("".join(reasoning), 600) or None)


def work_state(question, transcript, remaining, ws, web=False):
    lines = [f"DOSSIER OUVERT : {ws['path']}",
             f"COMMANDES AUTORISEES : {'oui' if ws['allow_run'] else 'non'}",
             f"RECHERCHE WEB AUTORISEE : {'oui' if web else 'non'}", "",
             "CONTENU DU DOSSIER :"]
    try:
        lines.append(tool_list("."))
    except Exception as exc:
        lines.append(f"(illisible : {exc})")
    lines += ["", "DEMANDE DE L'UTILISATEUR :", question]
    if (SYSTEM_PROMPT or "").strip():
        lines += ["", "ROLE ET TON DEMANDES PAR L'UTILISATEUR (pour le champ answer de final) :",
                  SYSTEM_PROMPT.strip()]
    if transcript:
        lines += ["", "CE QUE TU AS DEJA FAIT :"] + transcript
    lines += ["", f"ACTIONS RESTANTES : {remaining}. Decide. Reponds en JSON."]
    return "\n".join(lines)


def code_turn(text, conv, emit, cancelled, docs=None, images=None, web=False):
    """Code : l'agent lit, ecrit et execute dans le dossier ouvert (avec accords).
    Avec web=True (bouton Web), il peut aussi chercher sur Internet et lire des pages."""
    if images:
        emit("notice", message="Les images ne sont analysees qu'en mode Chat ; "
                               "le mode Code travaille sur le texte des documents.")
    if docs:
        text = (text + "\n\n" + attachment_block(docs)).strip()
    ws = get_workspace()
    if not ws["path"]:
        emit("error", message="Aucun dossier ouvert : indique un chemin puis clique sur Ouvrir.")
        return
    load_step = None
    if not (LLM.get("state") == "ready" and llm_ready()):
        load_step = emit_step(emit, "Chargement du modele local", "server")
    if not ensure_model():
        if load_step:
            end_step(emit, load_step, "echec", "failed")
        emit("error", message="Le modele n'a pas pu demarrer. " +
             (LLM.get("error") or "Voir la console."))
        return
    if load_step:
        end_step(emit, load_step, "modele pret")

    emit("workspace", **ws)
    transcript = []
    sources = []
    seen_actions = set()
    for round_index in range(MAX_STEPS):
        if cancelled.is_set():
            emit("cancelled")
            return
        step = emit_step(emit, "L'agent choisit la prochaine action", "think")
        try:
            decision, _ = llm_complete(
                [{"role": "system", "content": work_system(web)},
                 {"role": "user", "content": work_state(text, transcript,
                                                       MAX_STEPS - round_index, ws, web=web)}],
                temperature=0.15, max_tokens=2400)
        except Exception as exc:
            end_step(emit, step, str(exc)[:140], "failed")
            raise
        parsed = parse_json_obj(decision) or {}
        action = str(parsed.get("action") or "").strip().lower()
        why = clean_text(parsed.get("why"), 200)
        end_step(emit, step, ("Intention : " + why) if why else None)
        log(f"[code] {action or 'aucune action'} " +
            clean_text(parsed.get("path") or parsed.get("command") or "", 100))
        signature = action + "|" + json.dumps(
            {key: value for key, value in parsed.items() if key not in ("why", "action")},
            ensure_ascii=False, sort_keys=True)[:500]
        repeat_block = (action in ("run", "write", "web") and signature in seen_actions)

        if action in ("final", "answer", ""):
            answer = strip_think(str(parsed.get("answer") or "")).strip() or "Termine."
            step = emit_step(emit, "Redaction de la reponse", "write")
            emit("answer_start")
            for piece in re.findall(r".{1,90}\s*|\.{90,}", answer, re.S):
                emit("delta", text=piece)
            end_step(emit, step, f"{len(answer)} caracteres")
            emit("done", answer=answer, sources=take_sources(sources), reasoning=None)
            return

        out = ""
        if repeat_block:
            step = emit_step(emit, "Action deja faite", "tool")
            end_step(emit, step, "deja fait", "failed")
            out = ("Tu as deja fait exactement cette action pendant ce tour, avec le meme resultat. "
                   "Ne la refais pas : utilise ce que tu as deja, change d'approche, ou termine "
                   "par {\"action\": \"final\", \"answer\": \"...\"}.")
        elif action == "list":
            rel = str(parsed.get("path") or ".")
            step = emit_step(emit, "Liste : " + rel, "tool")
            try:
                out = tool_list(rel)
                end_step(emit, step, f"{len(out.splitlines())} entrees")
            except Exception as exc:
                out = f"Erreur : {exc}"
                end_step(emit, step, str(exc)[:140], "failed")

        elif action == "read":
            rel = str(parsed.get("path") or "")
            step = emit_step(emit, "Lecture : " + (rel or "(vide)"), "read")
            if not rel:
                out = "Indique un chemin de fichier."
                end_step(emit, step, "chemin manquant", "failed")
            else:
                try:
                    out = tool_read(rel, parsed.get("start") or 1, parsed.get("lines") or 160)
                    end_step(emit, step, f"{len(out)} caracteres")
                except Exception as exc:
                    out = f"Erreur : {exc}"
                    end_step(emit, step, str(exc)[:140], "failed")

        elif action == "search":
            motif = str(parsed.get("pattern") or "")
            step = emit_step(emit, "Recherche : " + (motif or "(vide)"), "search")
            try:
                out = tool_search(motif, str(parsed.get("glob") or "*"))
                end_step(emit, step, f"{len(out.splitlines())} ligne(s)")
            except Exception as exc:
                out = f"Erreur : {exc}"
                end_step(emit, step, str(exc)[:140], "failed")

        elif action == "web":
            seen_actions.add(signature)
            query = str(parsed.get("query") or "").strip()
            url = str(parsed.get("url") or "").strip()
            already_read = next((item for item in sources
                                 if item["url"].rstrip("/").lower() == url.rstrip("/").lower()
                                 and item.get("read")), None) if url else None
            if already_read:
                step = emit_step(emit, "Lecture web : " + clean_text(url, 70), "read")
                out = (f"Deja lu : la source [{already_read['id']}] ({url}) a deja ete lue pendant ce tour. "
                       "Utilise son contenu, essaie une autre URL, ou termine par "
                       "{\"action\": \"final\", \"answer\": \"...\"}.")
                end_step(emit, step, "deja lu", "failed")
            elif not web:
                step = emit_step(emit, "Recherche web", "search")
                out = ("Recherche web non activee pour ce tour. Demande a l'utilisateur "
                       "d'activer le bouton Web puis de renvoyer sa demande.")
                end_step(emit, step, "web desactive", "failed")
            elif url:
                step = emit_step(emit, "Lecture web : " + clean_text(url, 70), "read")
                page = fetch_page(url) if url.lower().startswith(("http://", "https://")) else None
                if page and page.get("chars", 0) >= MIN_PAGE_CHARS:
                    source = {"id": len(sources) + 1, "title": page.get("title") or url,
                              "url": url, "domain": up.urlsplit(url).netloc,
                              "engines": ["page"], "snippet": "", "read": True}
                    sources.append(source)
                    emit("sources", sources=sources)
                    out = (f"SOURCE [{source['id']}] {source['title']}\nURL : {url}\n"
                           f"{page['text'][:SOURCE_CHARS]}")
                    end_step(emit, step, f"{page['chars']} caracteres extraits")
                else:
                    out = ("Page illisible ou trop courte" +
                           (" : " + FETCH_ERROR if FETCH_ERROR else "") +
                           ". Essaie une autre URL ou une recherche (query).")
                    end_step(emit, step, FETCH_ERROR or "page illisible", "failed")
            elif query:
                query = clean_query(query)[:160] or query[:160]
                step = emit_step(emit, "Recherche web : " + query, "search")
                log("recherche web [code] : " + query)
                try:
                    rows, per_engine = run_search([query], DEFAULT_ENGINES)
                except Exception as exc:
                    rows, per_engine = [], {}
                    log("recherche web impossible : " + repr(exc))
                wanted = [row for row in rows
                          if not any(host in up.urlsplit(row["url"]).netloc.lower()
                                     for host in SKIP_HOSTS)] or rows
                fresh = []
                for row in wanted:
                    if len(sources) >= MAX_SOURCES or len(fresh) >= 3:
                        break
                    if any(item["url"] == row["url"] for item in sources):
                        continue
                    source = {"id": len(sources) + 1, "title": row["title"], "url": row["url"],
                              "domain": up.urlsplit(row["url"]).netloc,
                              "engines": row["engines"], "snippet": row["snippet"], "read": False}
                    sources.append(source)
                    fresh.append(source)
                end_step(emit, step, f"{len(wanted)} resultats, {len(fresh)} retenus")
                for source in fresh:
                    if cancelled.is_set():
                        emit("cancelled")
                        return
                    read_step = emit_step(emit, "Lecture : " + (source["domain"] or source["url"]), "read")
                    page = fetch_page(source["url"])
                    if page and page.get("chars", 0) >= MIN_PAGE_CHARS:
                        source["read"] = True
                        source["text"] = page["text"]
                        end_step(emit, read_step, f"{page['chars']} caracteres extraits")
                    else:
                        end_step(emit, read_step, FETCH_ERROR or
                                 ("page illisible" if not page else "page trop courte"), "failed")
                    emit("sources", sources=sources)
                emit("sources", sources=sources)
                if not fresh:
                    out = f"Aucun resultat web pour « {query} ». Essaie une autre requete."
                else:
                    lines = [f"RESULTATS WEB pour « {query} » (nous sommes le {today_fr()}) :"]
                    for source in fresh:
                        body = (source.get("text") or source.get("snippet") or "")[:SOURCE_CHARS]
                        note = "" if source.get("text") else "(extrait de resultat : page non lue)\n"
                        lines.append(f"[{source['id']}] {source['title']}\nURL : {source['url']}\n{note}{body}")
                    out = "\n\n".join(lines)[: MAX_TOOL_CHARS * 2]
            else:
                step = emit_step(emit, "Recherche web", "search")
                out = "Indique 'query' (recherche) ou 'url' (page a lire)."
                end_step(emit, step, "requete vide", "failed")

        elif action == "write":
            seen_actions.add(signature)
            rel = str(parsed.get("path") or "")
            content = str(parsed.get("content") or "")
            step = emit_step(emit, "Ecriture : " + (rel or "(vide)"), "write")
            if not rel:
                out = "Indique un chemin de fichier."
                end_step(emit, step, "chemin manquant", "failed")
            else:
                preview = content[:800] + ("\n…" if len(content) > 800 else "")
                if not request_approval(emit, "write", f"Ecrire {rel} ?",
                                        f"{len(content)} caracteres\n\n{preview}", cancelled):
                    out = "L'utilisateur a refuse cette ecriture. Propose autre chose."
                    end_step(emit, step, "refuse", "failed")
                else:
                    try:
                        out = tool_write(rel, content)
                        out += ("\n\nFichier ecrit. S'il n'y a rien d'autre a faire, termine maintenant "
                                "par {\"action\": \"final\", \"answer\": \"...\"}.")
                        end_step(emit, step, out.splitlines()[0][:140])
                        emit("files", workspace=get_workspace())
                    except Exception as exc:
                        out = f"Erreur : {exc}"
                        end_step(emit, step, str(exc)[:140], "failed")

        elif action == "run":
            seen_actions.add(signature)
            command = str(parsed.get("command") or "").strip()
            step = emit_step(emit, "Commande : " + (command[:60] or "(vide)"), "tool")
            if not command:
                out = "Commande vide."
                end_step(emit, step, "vide", "failed")
            elif not ws["allow_run"]:
                out = ("Les commandes ne sont pas autorisees : demande a l'utilisateur de cocher "
                       "\"Autoriser les commandes\".")
                end_step(emit, step, "non autorise", "failed")
            elif not request_approval(emit, "run", "Executer cette commande ?", command, cancelled):
                out = "L'utilisateur a refuse la commande."
                end_step(emit, step, "refuse", "failed")
            else:
                out = tool_run(command)
                if out.startswith("code de sortie 0"):
                    out += ("\n\nCommande reussie. Si cela suffit pour la demande, ne la relance pas : "
                            "verifie avec \"list\" si besoin, puis termine par "
                            "{\"action\": \"final\", \"answer\": \"...\"}.")
                end_step(emit, step, (out.splitlines() or ["execute"])[0][:140])

        else:
            step = emit_step(emit, "Action invalide : " + (action or "?"), "tool")
            out = (f"Action inconnue : {action}. Actions valides : list, read, search, "
                   "write, run, web, final.")
            end_step(emit, step, action[:60], "failed")

        limit = MAX_TOOL_CHARS * 2 if action == "web" else MAX_TOOL_CHARS
        transcript.append(f"[{action}] {clean_text(out, limit)}")
        transcript = transcript[-6:]

    emit("notice", message="Limite d'actions atteinte : l'agent s'arrete la.")
    emit("done", answer="Limite d'actions atteinte.", sources=take_sources(sources), reasoning=None)


def emit_step(emit, label, kind="tool"):
    token = f"st-{time.time_ns()}"
    emit("step", id=token, label=label, state="run", kind=kind)
    return token


def end_step(emit, token, detail=None, state="done"):
    emit("step", id=token, state=state, detail=detail)


def take_sources(sources):
    return [{"id": s["id"], "title": s["title"], "url": s["url"], "domain": s["domain"],
             "engines": s["engines"], "read": s.get("read", False)} for s in sources]


# --------------------------------------------------------------------------- #
# Serveur HTTP
# --------------------------------------------------------------------------- #

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "DebridAI/1.0"

    def log_message(self, fmt, *args):
        status = args[1] if len(args) > 1 else ""
        if isinstance(status, str) and status.startswith(("4", "5")):
            log("[http] " + (fmt % args))

    # -- helpers ---------------------------------------------------------- #
    def client_local(self):
        return (self.client_address[0] or "") in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def origin_allowed(self):
        """Refuse les requetes venues d'une autre page (CSRF local, DNS rebinding).

        Le Host doit etre celui du Studio ; si un Origin est present, il doit
        etre le Studio ; et Sec-Fetch-Site (Chromium, WebView2) doit valoir
        same-origin ou none. Les appels sans Origin ni Sec-Fetch-Site (curl,
        scripts locaux) restent acceptes. Depuis le Wi-Fi, seul un appareil du
        reseau local est accepte, et seulement si l'acces est active.
        """
        if self.client_local():
            hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}", f"[::1]:{PORT}"}
        else:
            with _LAN_LOCK:
                on = _LAN["enabled"]
            if not on:
                return False
            hosts = {f"{ip}:{PORT}" for ip in lan_private_ips()}
        host = (self.headers.get("Host") or "").strip().lower()
        if host and host not in hosts:
            return False
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin and origin not in {"http://" + name for name in hosts}:
            return False
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site and site not in ("same-origin", "none"):
            return False
        return True

    def deny_origin(self):
        log(f"[http] requete refusee (origine) : {self.path}")
        self.send_json({"error": "Requete refusee : origine non autorisee."}, 403)

    def lan_key_ok(self):
        with _LAN_LOCK:
            key = _LAN["key"] if _LAN["enabled"] else ""
        if not key:
            return False
        given = ""
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "debridai_key":
                given = value.strip()
        if not given:
            given = (self.headers.get("X-DebridAI-Key") or "").strip()
        return bool(given) and secrets.compare_digest(given.encode("utf-8"), key.encode("utf-8"))

    def lan_guard(self, path, public=False):
        """Requete du Wi-Fi : page d'accueil et connexion libres, le reste
        demande le code d'acces."""
        if self.client_local():
            return False
        with _LAN_LOCK:
            on = _LAN["enabled"]
        if not on:
            self.send_json({"error": "Acces Wi-Fi desactive dans Reglages."}, 403)
            return True
        if public or path in ("/", "/index.html", "/favicon.ico") or self.lan_key_ok():
            return False
        self.send_json({"error": "Code d'acces requis.", "need_key": True}, 401)
        return True

    def send_json(self, data, status=200, headers=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or []):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_audio(self, data, content_type="audio/wav"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return {}

    def sse_open(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.end_headers()

    def sse(self, event, data):
        frame = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        self.wfile.write(frame.encode("utf-8"))
        self.wfile.flush()

    # -- GET -------------------------------------------------------------- #
    def do_GET(self):
        if not self.origin_allowed():
            self.deny_origin()
            return
        path = up.urlsplit(self.path).path
        if self.lan_guard(path):
            return
        if path in ("/", "/index.html"):
            try:
                body = UI_FILE.read_bytes()
            except OSError:
                self.send_json({"error": "ui.html introuvable"}, 500)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/lan":
            self.send_json(lan_snapshot(local=self.client_local()))
            return

        if path == "/api/status":
            model = get_model()
            self.send_json({
                "version": VERSION,
                "closing": CLOSING,
                "models": [{k: v for k, v in m.items()} for m in find_models()],
                "model": model["name"] if model else None,
                "label": model["label"] if model else None,
                "llm": llm_state(),
                "workspace": get_workspace(),
                "stt": stt_status(),
                "bin": str(server_binary(model) or ""),
                "ctx": CTX,
                "external": EXTERNAL_LLM,
            })
            return

        if path == "/api/logs":
            query = up.parse_qs(up.urlsplit(self.path).query)
            try:
                after = int((query.get("after") or ["0"])[0])
            except ValueError:
                after = 0
            with LOG_LOCK:
                rows = [row for row in LOG_LINES if row["seq"] > after]
                last = LOG_LINES[-1]["seq"] if LOG_LINES else after
            payload = {"lines": rows, "last": last}
            if (query.get("llama") or ["0"])[0] == "1":
                payload["llama"] = llama_log_text()
            self.send_json(payload)
            return

        if path == "/api/models/suggested":
            self.send_json(suggested_models())
            return
        if path == "/api/portable":
            self.send_json(portable_payload())
            return
        if path == "/api/profile":
            params = up.parse_qs(up.urlsplit(self.path).query)
            if (params.get("refresh") or ["0"])[0] == "1":
                _HW_CACHE["data"] = None
                _GPU_CACHE["data"] = None
            self.send_json(profile_payload())
            return
        if path == "/api/settings":
            self.send_json({
                "values": current_settings(),
                "defaults": SETTING_DEFAULTS,
                "choices": {"ctx": CTX_CHOICES, "stt_model": STT_CHOICES,
                            "stt_lang": STT_LANG_CHOICES, "engines": engine_choices(),
                            "tts_voice": ["auto", *TTS_VOICES],
                            "qwen_voice": ["auto", *QWEN_VOICE_NAMES],
                            "magpie_voice": ["auto", *MAGPIE_VOICES],
                            "zonos_voice": ["auto", *ZONOS_VOICES]},
                "runtime": {
                    "version": VERSION,
                    "port": PORT,
                    "llm_port": LLM_PORT,
                    "external": EXTERNAL_LLM,
                    "data_dir": str(DATA),
                    "bin": str(server_binary(get_model()) or ""),
                    "models": [m["label"] for m in find_models()],
                    "model": (get_model() or {}).get("name"),
                    "workspace": get_workspace(),
                    "stt": stt_status(),
                },
            })
            return

        if path == "/api/update":
            query = up.parse_qs(up.urlsplit(self.path).query)
            force = (query.get("force") or ["0"])[0] == "1"
            self.send_json(check_update(force=force))
            return

        if path == "/api/update/progress":
            self.send_json(update_job_snapshot())
            return

        if path == "/api/models/download/progress":
            self.send_json(hf_snapshot())
            return

        if path == "/api/tts/status":
            self.send_json(tts_status())
            return

        if path == "/api/tts/progress":
            self.send_json(tts_snapshot())
            return

        if path == "/api/moss/status":
            self.send_json(moss_status())
            return

        if path == "/api/se/status":
            self.send_json(se_status())
            return

        if path == "/api/plex/status":
            self.send_json(plex_status())
            return

        if path == "/api/plex/history":
            self.send_json({"history": plex_history_read()})
            return

        if path.startswith("/api/plex/audio/"):
            hid = re.sub(r"[^0-9A-Za-z_-]", "", path.rsplit("/", 1)[-1])
            target = plex_outputs_dir() / (hid + ".wav")
            if hid and target.is_file():
                self.send_audio(target.read_bytes())
            else:
                self.send_json({"error": "audio introuvable"}, 404)
            return

        if path == "/api/moss/history":
            self.send_json({"history": moss_history_read()})
            return

        if path.startswith("/api/moss/audio/"):
            hid = re.sub(r"[^0-9A-Za-z_-]", "", path.rsplit("/", 1)[-1])
            target = moss_outputs_dir() / (hid + ".wav")
            if hid and target.is_file():
                self.send_audio(target.read_bytes())
            else:
                self.send_json({"error": "audio introuvable"}, 404)
            return

        if path == "/api/tts/qwen/progress":
            self.send_json(qwen_snapshot())
            return

        if path == "/api/llama":
            self.send_json(llama_catalog())
            return

        if path == "/api/llama/gpu":
            self.send_json(detect_gpu())
            return

        if path == "/api/llama/progress":
            self.send_json(llama_snapshot())
            return

        if path == "/api/chats":
            self.send_json({"chats": list_chats()})
            return

        if path.startswith("/api/chats/"):
            chat_id = path.rsplit("/", 1)[-1]
            conv = load_chat(chat_id)
            if not conv:
                self.send_json({"error": "conversation introuvable"}, 404)
                return
            self.send_json(conv)
            return

        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        self.send_json({"error": "not found"}, 404)

    # -- POST ------------------------------------------------------------- #
    def do_POST(self):
        if not self.origin_allowed():
            self.deny_origin()
            return
        path = up.urlsplit(self.path).path
        if self.lan_guard(path, public=(path == "/api/lan/login")):
            return
        if path == "/api/client-log":
            body = self.read_json()
            message = str(body.get("message") or "").strip()[:300]
            if message:
                log("[ui] " + message)
            self.send_json({"ok": True})
            return
        if path == "/api/lan/login":
            body = self.read_json()
            given = str(body.get("key") or "").strip()
            with _LAN_LOCK:
                on, key = _LAN["enabled"], _LAN["key"]
            if not on or not key:
                self.send_json({"error": "Acces Wi-Fi desactive."}, 403)
                return
            if not given or not secrets.compare_digest(given.encode("utf-8"), key.encode("utf-8")):
                time.sleep(0.6)
                log("[http] code d'acces Wi-Fi refuse")
                self.send_json({"error": "Code incorrect.", "need_key": True}, 401)
                return
            log("[http] telephone connecte : " + str(self.client_address[0]))
            self.send_json({"ok": True}, headers=[(
                "Set-Cookie",
                f"debridai_key={key}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict")])
            return
        if path == "/api/lan":
            if not self.client_local():
                self.send_json({"error": "Reserve a l'ordinateur."}, 403)
                return
            body = self.read_json()
            snapshot = lan_update(enabled=body.get("enabled") if "enabled" in body else None,
                                  regenerate=bool(body.get("regenerate")))
            log("acces Wi-Fi : " + ("active" if snapshot["enabled"] else "desactive"))
            self.send_json(snapshot)
            return
        if path == "/api/open-folder":
            body = self.read_json()
            target = str(body.get("target") or "")
            folders = {"app": ROOT, "models": ROOT / "models"}
            folder = folders.get(target)
            if folder is None:
                self.send_json({"error": "dossier inconnu"}, 400)
                return
            try:
                open_folder(folder)
            except Exception as exc:
                self.send_json({"error": str(exc)}, 500)
                return
            self.send_json({"ok": True, "path": str(folder)})
            return
        if path == "/api/donate":
            try:
                self.read_json()
            except Exception:
                pass
            try:
                webbrowser.open(DONATE_URL)
            except Exception:
                pass
            self.send_json({"ok": True, "url": DONATE_URL})
            return
        if path == "/api/update/install":
            try:
                self.read_json()
            except Exception:
                pass
            progress, error = start_update_install()
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "progress": progress})
            return
        if path == "/api/models/inspect":
            body = self.read_json()
            data, error = inspect_hf_repo(body.get("repo") or body.get("url") or "")
            if error:
                self.send_json({"error": error}, 400)
                return
            self.send_json({"ok": True, **hf_catalog(data), "recommend": hf_recommend(data)})
            return
        if path == "/api/models/download":
            body = self.read_json()
            progress, error = start_hf_download(body.get("repo") or "", body.get("model") or "",
                                                body.get("mmproj") or "")
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "progress": progress})
            return
        if path == "/api/models/download/cancel":
            try:
                self.read_json()
            except Exception:
                pass
            _HF_CANCEL.set()
            self.send_json({"ok": True})
            return
        if path == "/api/llama/install":
            body = self.read_json()
            package = str(body.get("package") or "")
            if package not in LLAMA_PACKAGES:
                self.send_json({"error": "paquet inconnu"}, 400)
                return
            progress = start_llama_install(package)
            if progress is None:
                self.send_json({"error": "installation deja en cours"}, 409)
                return
            self.send_json({"ok": True, "progress": progress})
            return
        if path == "/api/llama/cancel":
            try:
                self.read_json()
            except Exception:
                pass
            _LLAMA_CANCEL.set()
            self.send_json({"ok": True})
            return
        if path == "/api/update/open":
            try:
                self.read_json()
            except Exception:
                pass
            info = check_update()
            url = info.get("url") or UPDATE_PAGE
            if not url.startswith(f"https://github.com/{UPDATE_REPO}/"):
                url = UPDATE_PAGE
            try:
                webbrowser.open(url)
            except Exception:
                pass
            self.send_json({"ok": True, "url": url})
            return
        if path == "/api/chat":
            self.handle_chat()
            return
        if path == "/api/model":
            body = self.read_json()
            if _MOSS["active"] or _PLEX["active"]:
                self.send_json({"error": "Un studio audio est actif : quittez l'onglet MOSS-TTS ou PersonaPlex pour charger un modele de chat."}, 409)
                return
            name = body.get("model")
            if not name:
                self.send_json({"error": "modele manquant"}, 400)
                return
            model = get_model(name)
            if not model:
                self.send_json({"error": "modele inconnu"}, 404)
                return
            write_settings({"model": model["name"]})
            threading.Thread(target=start_model, args=(model["name"], "interface"),
                             daemon=True).start()
            self.send_json({"ok": True, "model": model["name"]})
            return
        if path == "/api/unload":
            self.handle_unload()
            return
        if path == "/api/stop":
            body = self.read_json()
            with CANCEL_LOCK:
                event = CANCEL.get(body.get("chat_id"))
            if event:
                event.set()
            self.send_json({"ok": bool(event)})
            return
        if path == "/api/benchmark":
            body = self.read_json()
            if not llm_ready():
                self.send_json({"error": "Aucun modele charge : charge un modele avant le test."}, 409)
                return
            try:
                max_tokens = _clamp_int(int(body.get("max_tokens") or 64), 16, 256)
            except (TypeError, ValueError):
                max_tokens = 64
            try:
                result = llm_benchmark(max_tokens)
            except Exception as exc:
                self.send_json({"error": "Test impossible : " + str(exc)}, 502)
                return
            log(f"test de vitesse : {result.get('reply_tps')} tok/s en generation, "
                f"{result.get('prompt_tps')} tok/s en lecture")
            self.send_json(result)
            return
        if path == "/api/reddit/test":
            body = self.read_json()
            result = reddit_probe(
                str(body.get("reddit_client_id") or "").strip(),
                str(body.get("reddit_secret") or "").strip(),
                str(body.get("reddit_user") or "").strip(),
                str(body.get("reddit_password") or ""))
            self.send_json(result, 200 if result.get("ok") else 400)
            return
        if path == "/api/portable/dirs":
            body = self.read_json()
            result = set_portable_dirs(body.get("prism_dir"), body.get("models_dir"))
            self.send_json(result, 200 if result.get("ok") else 400)
            return
        if path == "/api/portable/browse":
            body = self.read_json()
            which = "models" if str(body.get("which") or "").lower() == "models" else "prism"
            start = str(body.get("start") or "") or str(BUNDLED_BIN if which == "prism" else MODELS_DIR)
            title = str(body.get("title") or "")
            self.send_json({"ok": True, "path": browse_folder(start, title)})
            return
        if path == "/api/profile":
            body = self.read_json()
            result = profile_apply(bool(body.get("apply", True)))
            self.send_json(result, 200 if result.get("ok") else 400)
            return
        if path == "/api/settings":
            body = self.read_json()
            before = current_settings()
            values, error = clean_settings(body)
            if error:
                self.send_json({"error": error}, 400)
                return
            write_settings(values)
            apply_settings(values)
            workspace = get_workspace()
            if "allow_run" in body:
                workspace = set_workspace(None, bool(body["allow_run"]))
            restart = (before["ctx"] != values["ctx"] or before["ngl"] != values["ngl"]
                       or before["qwen4_ncmoe"] != values["qwen4_ncmoe"]
                       or before["reasoning_effort"] != values["reasoning_effort"])
            self.send_json({"ok": True, "values": values, "workspace": workspace,
                            "restart_model": restart,
                            "reload_stt": before["stt_model"] != values["stt_model"]})
            return
        if path == "/api/workspace":
            body = self.read_json()
            if "path" in body or "allow_run" in body:
                result = set_workspace(body.get("path"), body.get("allow_run"))
                self.send_json(result, 200 if result.get("ok") else 400)
            else:
                self.send_json(get_workspace())
            return
        if path == "/api/approve":
            body = self.read_json()
            with APPROVAL_LOCK:
                box = APPROVALS.get(body.get("id"))
            if box:
                box["ok"] = bool(body.get("ok"))
                box["event"].set()
            self.send_json({"ok": bool(box)})
            return
        if path == "/api/chats":
            body = self.read_json()
            conv = load_chat(body.get("id"))
            if not conv:
                self.send_json({"error": "conversation introuvable"}, 404)
                return
            conv["title"] = clean_text(body.get("title") or conv.get("title"), 80)
            save_chat(conv)
            self.send_json({"ok": True, "title": conv["title"]})
            return
        if path == "/api/export/pdf":
            body = self.read_json()
            try:
                target = export_chat_pdf(body.get("chat") or body.get("chat_id"))
            except Exception as exc:
                self.send_json({"error": "export impossible : " + str(exc)}, 400)
                return
            self.send_json({"ok": True, "path": str(target), "name": target.name})
            return
        if path == "/api/transcribe":
            self.handle_transcribe()
            return
        if path == "/api/tts/download":
            try:
                self.read_json()
            except Exception:
                pass
            snapshot = start_tts_download()
            if snapshot is None:
                if tts_installed():
                    self.send_json({"ok": True, "progress": tts_snapshot()})
                else:
                    self.send_json({"error": "telechargement deja en cours"}, 409)
                return
            self.send_json({"ok": True, "progress": snapshot})
            return
        if path == "/api/tts/qwen/load":
            try:
                self.read_json()
            except Exception:
                pass
            if _MOSS["active"] or _PLEX["active"]:
                self.send_json({"error": "Un studio audio est actif : quittez l'onglet MOSS-TTS ou PersonaPlex pour utiliser la voix du chat."}, 409)
                return
            if not TTS_ENABLED or TTS_ENGINE != "qwen3":
                self.send_json({"error": "La lecture vocale naturelle (Qwen3-TTS) n'est pas activee."}, 409)
                return
            if not any(qwen_installed(s) for s in QWEN_REPOS):
                self.send_json({"error": "Le modele Qwen3-TTS n'est pas encore telecharge."}, 409)
                return
            if not qwen_python():
                self.send_json({"error": "Moteur Qwen3-TTS absent : ouvre Reglages > Lecture vocale "
                                         "et installe le moteur (ou telecharge Qwen3-TTS), puis reessaie."}, 409)
                return
            proc = _QWEN["proc"]
            already = bool(_QWEN.get("starting") or (proc is not None and proc.poll() is None))
            if not already:
                qwen_load_async()
            self.send_json({"ok": True, "already": already})
            return
        if path == "/api/tts/qwen/unload":
            try:
                self.read_json()
            except Exception:
                pass
            already = _QWEN["proc"] is None and not _QWEN.get("starting")
            # Le choix est garde : le moteur ne se rechargera pas seul avec le modele de chat.
            _QWEN["manual_off"] = True
            qwen_worker_stop()
            self.send_json({"ok": True, "already": already, "qwen": qwen_status()})
            return
        if path == "/api/tts/qwen/download":
            body = self.read_json()
            snapshot, error = start_qwen_download(body.get("size") or "")
            if error:
                self.send_json({"error": error}, 409 if "cours" in error else 400)
                return
            self.send_json({"ok": True, "progress": snapshot})
            return
        if path == "/api/tts/magpie/load":
            try:
                body = self.read_json()
            except Exception:
                body = {}
            # force : l'onglet Voix charge Magpie meme si la voix du chat est sur un autre moteur.
            force = bool(isinstance(body, dict) and body.get("force"))
            if _MOSS["active"] or _PLEX["active"]:
                self.send_json({"error": "Un studio audio est actif : quittez l'onglet MOSS-TTS ou PersonaPlex pour utiliser la voix du chat."}, 409)
                return
            if not force and (not TTS_ENABLED or TTS_ENGINE != "magpie"):
                self.send_json({"error": "La lecture vocale MagpieTTS n'est pas activee."}, 409)
                return
            if magpie_worker_alive() or _MAGPIE["starting"]:
                self.send_json({"ok": True, "already": True})
                return
            _MAGPIE["starting"] = True

            def run():
                try:
                    _proc, error = magpie_worker_start()
                    if error:
                        log("magpie-tts : chargement impossible : " + str(error)[:200])
                except Exception as exc:
                    log("magpie-tts : chargement impossible : " + repr(exc))
                finally:
                    _MAGPIE["starting"] = False
            threading.Thread(target=run, daemon=True, name="magpie-load").start()
            self.send_json({"ok": True, "already": False})
            return
        if path == "/api/tts/magpie/unload":
            try:
                self.read_json()
            except Exception:
                pass
            already = not magpie_worker_alive()
            magpie_worker_stop()
            self.send_json({"ok": True, "already": already, "magpie": magpie_status()})
            return
        if path == "/api/tts/speak":
            body = self.read_json()
            text = str(body.get("text") or "").strip()
            lang = str(body.get("lang") or "en").lower()[:2]
            voice = str(body.get("voice") or "") or None
            # Conversation vocale : elle choisit MagpieTTS (GPU) ou MOSS-TTS-Nano (CPU).
            engine = str(body.get("engine") or "").strip().lower()
            force_magpie = engine == "magpie"
            force_nano = engine == "nano"
            force_pocket = engine == "pocket"
            force_zonos = engine == "zonos3"
            forced = force_magpie or force_nano or force_pocket or force_zonos
            speed = body.get("speed")
            try:
                speed = float(speed) if speed not in (None, "") else None
            except (TypeError, ValueError):
                speed = None
            if not text:
                self.send_json({"error": "texte vide"}, 400)
                return
            if _MOSS["active"] or _PLEX["active"]:
                self.send_json({"error": "Un studio audio est actif : quittez l'onglet MOSS-TTS ou PersonaPlex pour utiliser la voix du chat."}, 409)
                return
            if force_nano and not (nano_runtime_installed() and nano_model_installed()):
                self.send_json({"error": "Le moteur MOSS-TTS-Nano n'est pas installe : onglet Voix, installe le moteur et le modele."}, 409)
                return
            nano_ref_path = None
            if force_nano:
                ref_id = str(body.get("ref") or "").strip() or NANO_REF
                if ref_id:
                    nano_ref_path, _ref_name = moss_ref_resolve(ref_id)
                    if not nano_ref_path:
                        self.send_json({"error": "Audio de reference introuvable : choisis-le a nouveau dans l'onglet Voix."}, 400)
                        return
            pocket_ref_path = zonos_ref_path = None
            if force_pocket or (not forced and TTS_ENGINE == "pocket"):
                if not pocket_installed():
                    self.send_json({"error": "Pocket TTS n'est pas installe : onglet Voix, installe le moteur et telecharge le modele."}, 409)
                    return
                ref_id = str(body.get("ref") or "").strip() or POCKET_REF
                if ref_id:
                    pocket_ref_path, _ref_name = moss_ref_resolve(ref_id)
                    if not pocket_ref_path:
                        self.send_json({"error": "Audio de reference introuvable : choisis-le a nouveau dans l'onglet Voix."}, 400)
                        return
            if force_zonos or (not forced and TTS_ENGINE == "zonos3"):
                if not zonos_installed():
                    self.send_json({"error": "ZONOS3-Mini n'est pas installe : onglet Voix, installe le moteur et telecharge le modele."}, 409)
                    return
                ref_id = str(body.get("ref") or "").strip() or ZONOS_REF
                if ref_id:
                    zonos_ref_path, _ref_name = moss_ref_resolve(ref_id)
                    if not zonos_ref_path:
                        self.send_json({"error": "Audio de reference introuvable : choisis-le a nouveau dans l'onglet Voix."}, 400)
                        return
            if not forced and TTS_ENGINE == "qwen3" and not qwen_python():
                self.send_json({"error": "Moteur Qwen3-TTS absent : ouvre Reglages > Lecture vocale "
                                         "et installe le moteur (ou telecharge Qwen3-TTS)."}, 409)
                return
            if not forced and TTS_ENGINE == "qwen3" and not any(qwen_installed(s) for s in QWEN_REPOS):
                self.send_json({"error": "Le modele Qwen3-TTS n'est pas encore telecharge."}, 409)
                return
            if not forced and TTS_ENGINE == "kokoro" and not tts_installed():
                self.send_json({"error": "La voix n'est pas encore telechargee."}, 409)
                return
            if not forced and TTS_ENGINE == "kokoro" and importlib.util.find_spec("kokoro_onnx") is None:
                self.send_json({"error": "Moteur de voix indisponible dans cette version."}, 503)
                return
            try:
                if force_nano:
                    result, error = nano_synthesize(text, voice=voice or NANO_VOICE, ref_path=nano_ref_path)
                    audio = result["wav"] if result else None
                elif force_pocket or (not forced and TTS_ENGINE == "pocket"):
                    audio, error = pocket_synthesize(text, lang=lang, ref_path=pocket_ref_path)
                elif force_zonos or (not forced and TTS_ENGINE == "zonos3"):
                    audio, error = zonos_synthesize(text, lang=lang, voice=voice, ref_path=zonos_ref_path)
                elif force_magpie or TTS_ENGINE == "magpie":
                    audio, error = magpie_synthesize(text, lang=lang, voice=voice)
                elif TTS_ENGINE == "qwen3":
                    audio, error = qwen_synthesize(text, lang=lang, voice=voice)
                else:
                    audio, error = tts_synthesize(text, lang=lang, voice=voice, speed=speed)
            except Exception as exc:
                log("lecture vocale impossible : " + repr(exc))
                self.send_json({"error": "Lecture vocale impossible : " + str(exc)}, 500)
                return
            if error:
                self.send_json({"error": error}, 400)
                return
            self.send_audio(audio)
            return
        if path == "/api/plex/enter":
            try:
                self.read_json()
            except Exception:
                pass
            self.send_json({"ok": True, **plex_enter()})
            return
        if path == "/api/plex/leave":
            try:
                self.read_json()
            except Exception:
                pass
            self.send_json({"ok": True, **plex_leave()})
            return
        if path == "/api/plex/token":
            body = self.read_json()
            token = str(body.get("token") or "").strip()
            if not token.startswith("hf_") or len(token) < 20:
                self.send_json({"error": "Jeton invalide : un jeton Hugging Face commence par hf_."}, 400)
                return
            try:
                DATA.mkdir(parents=True, exist_ok=True)
                plex_token_path().write_text(token, encoding="utf-8")
            except OSError as exc:
                self.send_json({"error": "Enregistrement du jeton impossible : " + str(exc)}, 500)
                return
            log("personaplex : jeton Hugging Face enregistre")
            self.send_json({"ok": True, "status": plex_status()})
            return
        if path == "/api/plex/install":
            try:
                self.read_json()
            except Exception:
                pass
            if plex_runtime_installed():
                self.send_json({"ok": True, "status": plex_status()})
                return
            _snapshot, error = start_plex_install()
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "status": plex_status()})
            return
        if path == "/api/plex/download":
            try:
                self.read_json()
            except Exception:
                pass
            if plex_model_installed() and plex_source_ready():
                self.send_json({"ok": True, "status": plex_status()})
                return
            if not plex_token():
                self.send_json({"error": "Jeton Hugging Face manquant : accepte la licence sur "
                                         "huggingface.co/nvidia/personaplex-7b-v1 puis enregistre un jeton."}, 409)
                return
            _snapshot, error = start_plex_download()
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "status": plex_status()})
            return
        if path == "/api/plex/load":
            try:
                self.read_json()
            except Exception:
                pass
            if not plex_runtime_installed():
                self.send_json({"error": "Le moteur PersonaPlex n'est pas installe."}, 409)
                return
            if not plex_model_installed():
                self.send_json({"error": "Le modele PersonaPlex n'est pas telecharge."}, 409)
                return
            _ok, error = plex_load_async()
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "status": plex_status()})
            return
        if path == "/api/plex/unload":
            try:
                self.read_json()
            except Exception:
                pass
            already = _PLEX["proc"] is None and not _PLEX["starting"]
            plex_worker_stop()
            _PLEX["starting"] = False
            self.send_json({"ok": True, "already": already, "status": plex_status()})
            return
        if path == "/api/plex/speak":
            body = self.read_json()
            if not plex_runtime_installed():
                self.send_json({"error": "Le moteur PersonaPlex n'est pas installe."}, 409)
                return
            if not plex_model_installed():
                self.send_json({"error": "Le modele PersonaPlex n'est pas telecharge."}, 409)
                return
            audio_b64 = str(body.get("audio") or "")
            if audio_b64.startswith("data:") and "," in audio_b64:
                audio_b64 = audio_b64.split(",", 1)[1]
            try:
                raw = base64.b64decode(audio_b64, validate=False)
            except Exception:
                self.send_json({"error": "Audio invalide."}, 400)
                return
            if not raw:
                self.send_json({"error": "Audio vide : enregistre ta voix ou choisis un fichier audio."}, 400)
                return
            if len(raw) > PLEX_MAX_AUDIO:
                self.send_json({"error": "Audio trop lourd (40 Mo maximum)."}, 400)
                return
            pcm, audio_seconds, derr = _plex_decode_audio(raw)
            if derr:
                self.send_json({"error": derr}, 400)
                return
            try:
                silence = float(body.get("silence") if body.get("silence") not in (None, "") else 4)
            except (TypeError, ValueError):
                silence = 4.0
            silence = max(0.0, min(PLEX_MAX_SILENCE, silence))
            try:
                seed = int(body.get("seed")) if body.get("seed") not in (None, "") else None
            except (TypeError, ValueError):
                seed = None
            voice = str(body.get("voice") or PLEX_VOICE_DEFAULT).strip()
            if voice not in PLEX_VOICES:
                voice = PLEX_VOICE_DEFAULT
            prompt = str(body.get("text_prompt") or "").strip() or PLEX_PROMPT_DEFAULT
            if len(prompt) > PLEX_MAX_PROMPT:
                self.send_json({"error": "Consigne trop longue (2000 caracteres max)."}, 400)
                return
            wav_in, total_seconds = _plex_wav_bytes(pcm, silence)
            fd, in_path = tempfile.mkstemp(suffix=".wav", prefix="debridai-plex-in-")
            os.close(fd)
            try:
                Path(in_path).write_bytes(wav_in)
                result, error = plex_synthesize(in_path, prompt, plex_voice_path(voice),
                                                seed=seed)
            finally:
                try:
                    os.unlink(in_path)
                except OSError:
                    pass
            if error:
                self.send_json({"error": error}, 400)
                return
            entry = plex_add_history(result["wav"], {
                "prompt": prompt, "voice": voice, "answer": result.get("text") or "",
                "elapsed": result.get("elapsed") or 0}, result["seconds"])
            log(f"personaplex : {round(audio_seconds, 1)} s de voix -> {entry['seconds']} s de reponse")
            self.send_json({"ok": True, "entry": entry, "input_seconds": round(audio_seconds, 2),
                            "total_seconds": round(total_seconds, 2)})
            return
        if path == "/api/plex/history/clear":
            try:
                self.read_json()
            except Exception:
                pass
            plex_clear_history()
            self.send_json({"ok": True})
            return
        if path == "/api/se/install":
            try:
                self.read_json()
            except Exception:
                pass
            if se_runtime_installed():
                self.send_json({"ok": True, "status": se_status()})
                return
            _snapshot, error = start_se_install()
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "status": se_status()})
            return
        if path == "/api/se/download":
            try:
                self.read_json()
            except Exception:
                pass
            if se_model_installed():
                self.send_json({"ok": True, "status": se_status()})
                return
            _snapshot, error = start_se_download()
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "status": se_status()})
            return
        if path == "/api/se/load":
            try:
                self.read_json()
            except Exception:
                pass
            if not se_runtime_installed():
                self.send_json({"error": "Le moteur MOSS-SoundEffect n'est pas installe."}, 409)
                return
            if not se_model_installed():
                self.send_json({"error": "Le modele MOSS-SoundEffect n'est pas telecharge."}, 409)
                return
            _ok, error = se_load_async()
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "status": se_status()})
            return
        if path == "/api/se/unload":
            try:
                self.read_json()
            except Exception:
                pass
            already = _SE["proc"] is None and not _SE["starting"]
            se_worker_stop()
            _SE["starting"] = False
            self.send_json({"ok": True, "already": already, "status": se_status()})
            return
        if path == "/api/se/translate":
            body = self.read_json()
            text = str(body.get("text") or "").strip()
            if not text:
                self.send_json({"error": "Texte vide."}, 400)
                return
            if not _MOSS["active"]:
                self.send_json({"error": "Onglet MOSS-TTS inactif."}, 409)
                return
            translated, error = se_translate(text[:1000])
            if error:
                self.send_json({"error": error}, 409 if "telecharge" in error or "installe" in error else 500)
                return
            self.send_json({"ok": True, "text": translated})
            return
        if path == "/api/se/generate":
            body = self.read_json()
            prompt = str(body.get("prompt") or "").strip()
            if not prompt:
                self.send_json({"error": "Description vide."}, 400)
                return
            if len(prompt) > SE_MAX_PROMPT:
                self.send_json({"error": f"Description trop longue ({SE_MAX_PROMPT} caracteres max)."}, 400)
                return
            if not se_runtime_installed():
                self.send_json({"error": "Le moteur MOSS-SoundEffect n'est pas installe."}, 409)
                return
            if not se_model_installed():
                self.send_json({"error": "Le modele MOSS-SoundEffect n'est pas telecharge."}, 409)
                return
            try:
                seconds = float(body.get("seconds") or SE_DEFAULT_SECONDS)
            except (TypeError, ValueError):
                seconds = SE_DEFAULT_SECONDS
            seconds = min(SE_MAX_SECONDS, max(0.5, round(seconds, 1)))
            try:
                steps = int(body.get("steps") or SE_DEFAULT_STEPS)
            except (TypeError, ValueError):
                steps = SE_DEFAULT_STEPS
            steps = min(200, max(5, steps))
            try:
                cfg = float(body.get("cfg") if body.get("cfg") is not None else SE_DEFAULT_CFG)
            except (TypeError, ValueError):
                cfg = SE_DEFAULT_CFG
            cfg = min(10.0, max(1.0, cfg))
            result, error = se_synthesize(prompt, seconds=seconds, steps=steps, cfg=cfg)
            if error:
                self.send_json({"error": error}, 400)
                return
            entry = moss_add_history(result["wav"], {
                "text": prompt, "kind": "se", "steps": steps}, result["seconds"])
            log(f"moss-soundeffect : {len(prompt)} caracteres, {seconds} s -> {entry['seconds']} s")
            self.send_json({"ok": True, "entry": entry})
            return
        if path == "/api/nano/install":
            try:
                self.read_json()
            except Exception:
                pass
            snapshot, error = start_nano_install()
            if error:
                self.send_json({"error": error}, 409 if "cours" in error else 400)
                return
            self.send_json({"ok": True, "nano": nano_status()})
            return
        if path == "/api/nano/download":
            try:
                self.read_json()
            except Exception:
                pass
            snapshot, error = start_nano_download()
            if error:
                self.send_json({"error": error}, 409 if "cours" in error else 400)
                return
            self.send_json({"ok": True, "nano": nano_status()})
            return
        if path in ("/api/tts/pocket/install", "/api/tts/zonos3/install"):
            engine = "pocket" if path.startswith("/api/tts/pocket") else "zonos3"
            try:
                self.read_json()
            except Exception:
                pass
            _snapshot, error = start_ttsllama_install(engine)
            if error:
                self.send_json({"error": error}, 409 if "cours" in error else 400)
                return
            self.send_json({"ok": True, "status": pocket_status() if engine == "pocket" else zonos_status()})
            return
        if path in ("/api/tts/pocket/download", "/api/tts/zonos3/download"):
            engine = "pocket" if path.startswith("/api/tts/pocket") else "zonos3"
            try:
                self.read_json()
            except Exception:
                pass
            _snapshot, error = start_ttsllama_download(engine)
            if error:
                self.send_json({"error": error}, 409 if "cours" in error else 400)
                return
            self.send_json({"ok": True, "status": pocket_status() if engine == "pocket" else zonos_status()})
            return
        if path == "/api/moss/enter":
            try:
                self.read_json()
            except Exception:
                pass
            self.send_json({"ok": True, **moss_enter()})
            return
        if path == "/api/moss/leave":
            try:
                self.read_json()
            except Exception:
                pass
            self.send_json({"ok": True, **moss_leave()})
            return
        if path == "/api/moss/install":
            try:
                self.read_json()
            except Exception:
                pass
            if moss_runtime_installed():
                self.send_json({"ok": True, "status": moss_status()})
                return
            _snapshot, error = start_moss_install()
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "status": moss_status()})
            return
        if path == "/api/moss/download":
            try:
                self.read_json()
            except Exception:
                pass
            if moss_model_installed():
                self.send_json({"ok": True, "status": moss_status()})
                return
            _snapshot, error = start_moss_download()
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "status": moss_status()})
            return
        if path == "/api/moss/load":
            try:
                self.read_json()
            except Exception:
                pass
            if not moss_runtime_installed():
                self.send_json({"error": "Le moteur MOSS-TTS n'est pas installe."}, 409)
                return
            if not moss_model_installed():
                self.send_json({"error": "Le modele MOSS-TTS n'est pas telecharge."}, 409)
                return
            _ok, error = moss_load_async()
            if error:
                self.send_json({"error": error}, 409)
                return
            self.send_json({"ok": True, "status": moss_status()})
            return
        if path == "/api/moss/unload":
            try:
                self.read_json()
            except Exception:
                pass
            already = _MOSS["proc"] is None and not _MOSS["starting"]
            moss_worker_stop()
            _MOSS["starting"] = False
            self.send_json({"ok": True, "already": already, "status": moss_status()})
            return
        if path == "/api/moss/ref":
            body = self.read_json()
            result, error = moss_save_ref(body.get("name") or "voix.wav", body.get("data") or "")
            if error:
                self.send_json({"error": error}, 400)
                return
            self.send_json({"ok": True, **(result or {})})
            return
        if path == "/api/moss/speak":
            body = self.read_json()
            text = str(body.get("text") or "").strip()
            if not text:
                self.send_json({"error": "Texte vide."}, 400)
                return
            if len(text) > MOSS_MAX_TEXT:
                self.send_json({"error": "Texte trop long (5000 caracteres max)."}, 400)
                return
            if not moss_runtime_installed():
                self.send_json({"error": "Le moteur MOSS-TTS n'est pas installe."}, 409)
                return
            if not moss_model_installed():
                self.send_json({"error": "Le modele MOSS-TTS n'est pas telecharge."}, 409)
                return
            language = str(body.get("language") or "").strip().lower()
            if language not in MOSS_LANGS:
                language = ""
            ref_path, ref_name = None, ""
            rid = str(body.get("ref") or "").strip()
            if rid:
                ref_path, ref_name = moss_ref_resolve(rid)
                if not ref_path:
                    self.send_json({"error": "Audio de reference introuvable : choisis-le a nouveau."}, 400)
                    return
            n_vq = 12
            tokens = body.get("tokens")
            try:
                tokens = int(tokens) if tokens not in (None, "", 0, "0") else None
            except (TypeError, ValueError):
                tokens = None
            result, error = moss_synthesize(text, language, ref_path=ref_path,
                                            tokens=tokens, n_vq=n_vq)
            if error:
                self.send_json({"error": error}, 400)
                return
            entry = moss_add_history(result["wav"], {
                "text": text, "language": language, "clone": bool(ref_path),
                "ref_name": ref_name}, result["seconds"])
            log(f"moss-tts : {len(text)} caracteres -> {entry['seconds']} s")
            self.send_json({"ok": True, "entry": entry})
            return
        if path == "/api/moss/dialogue":
            body = self.read_json()
            script = str(body.get("script") or "").strip()
            if not script:
                self.send_json({"error": "Dialogue vide."}, 400)
                return
            if len(script) > MOSS_MAX_TEXT:
                self.send_json({"error": "Dialogue trop long (5000 caracteres max)."}, 400)
                return
            if not moss_runtime_installed():
                self.send_json({"error": "Le moteur MOSS-TTS n'est pas installe."}, 409)
                return
            if not moss_model_installed():
                self.send_json({"error": "Le modele MOSS-TTS n'est pas telecharge."}, 409)
                return
            lines = []
            for raw_line in script.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                match = re.match(r"^([A-Za-z])\s*[:：]\s*(.+)$", line)
                if match:
                    lines.append({"speaker": match.group(1).upper(), "text": match.group(2).strip()})
                elif lines:
                    lines[-1]["text"] = (lines[-1]["text"] + " " + line).strip()
                else:
                    lines.append({"speaker": "A", "text": line})
            lines = [item for item in lines if item["text"]]
            if not lines:
                self.send_json({"error": "Aucune replique dans le dialogue."}, 400)
                return
            if len(lines) > 80:
                self.send_json({"error": "Trop de repliques (80 maximum)."}, 400)
                return
            refs = {}
            for who in ("A", "B"):
                rid = str(body.get("ref" + who) or "").strip()
                if rid:
                    ref_path, _ref_name = moss_ref_resolve(rid)
                    if not ref_path:
                        self.send_json({"error": f"Voix {who} : audio de reference introuvable, choisis-le a nouveau."}, 400)
                        return
                    refs[who] = str(ref_path)
            language = str(body.get("language") or "").strip().lower()
            if language not in MOSS_LANGS:
                language = ""
            result, error = moss_synthesize(script, language, lines=lines, refs=refs,
                                            timeout=min(3600, 180 + int(len(script) * 0.6)))
            if error:
                self.send_json({"error": error}, 400)
                return
            entry = moss_add_history(result["wav"], {
                "text": script, "language": language, "kind": "dialogue",
                "lines": len(lines), "clone": bool(refs)}, result["seconds"])
            log(f"moss-tts : dialogue {len(lines)} repliques -> {entry['seconds']} s")
            self.send_json({"ok": True, "entry": entry})
            return
        if path == "/api/moss/history/clear":
            try:
                self.read_json()
            except Exception:
                pass
            moss_clear_history()
            self.send_json({"ok": True})
            return
        self.send_json({"error": "not found"}, 404)

    def do_DELETE(self):
        if not self.origin_allowed():
            self.deny_origin()
            return
        path = up.urlsplit(self.path).path
        if self.lan_guard(path):
            return
        if path.startswith("/api/chats/"):
            chat_id = path.rsplit("/", 1)[-1]
            target = chat_file(chat_id)
            if target.exists():
                target.unlink()
            self.send_json({"ok": True})
            return
        if path.startswith("/api/moss/history/"):
            hid = path.rsplit("/", 1)[-1]
            self.send_json({"ok": True, "deleted": moss_delete_history(hid)})
            return
        if path.startswith("/api/plex/history/"):
            hid = path.rsplit("/", 1)[-1]
            self.send_json({"ok": True, "deleted": plex_delete_history(hid)})
            return
        self.send_json({"error": "not found"}, 404)

    # -- modele ----------------------------------------------------------- #
    def handle_unload(self):
        self.read_json()
        if EXTERNAL_LLM:
            self.send_json({"error": "Le modele est servi par un autre programme "
                                     f"({LLM_URL}) : decharge-le depuis son interface."}, 409)
            return
        with LLM_LOCK:
            state = LLM["state"]
            proc = LLM["proc"]
        if state == "loading":
            self.send_json({"error": "Chargement en cours : attends que le modele "
                                     "soit pret avant de le decharger."}, 409)
            return
        if proc is None and state == "idle":
            self.send_json({"ok": True, "already": True, "llm": llm_state()})
            return
        stop_llm()
        log("modele decharge (memoire liberee)")
        self.send_json({"ok": True, "llm": llm_state()})

    # -- dictee ----------------------------------------------------------- #
    def handle_transcribe(self):
        # Parakeet tourne sur CPU : la dictee reste disponible meme quand
        # MOSS-TTS occupe le GPU. Canary-Qwen, lui, a besoin du GPU.
        gpu_stt = STT_MODEL in (CANARY_ENGINE, DIAR_ENGINE)
        if (_MOSS["active"] or _PLEX["active"]) and gpu_stt:
            if _MOSS["active"] and not _PLEX["active"]:
                # Dans l'onglet MOSS-TTS, on libere le GPU le temps de la dictee GPU ;
                # MOSS-TTS se recharge tout seul au prochain clic sur Generer.
                if _MOSS["proc"] is not None or _MOSS["loaded"]:
                    log("dictee : moteur MOSS-TTS decharge pour laisser le GPU a la dictee")
                    moss_worker_stop()
            else:
                self.send_json({"error": "Un studio audio est actif : cette dictee utilise le GPU. "
                                         "Quittez l'onglet PersonaPlex ou choisissez Parakeet dans les reglages."}, 409)
                return
        if not gpu_stt and not stt_status()["available"]:
            self.send_json({"error": "Dictee indisponible : sherpa-onnx n'est pas installe "
                                     "dans cette version de DebridAI."}, 503)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self.send_json({"error": "audio vide"}, 400)
            return
        if length > 25 * 1024 * 1024:
            self.send_json({"error": "audio trop long (25 Mo max)"}, 413)
            return
        data = self.rfile.read(length)
        try:
            text, duration = transcribe_audio(data, self.headers.get("Content-Type"))
        except Exception as exc:
            self.send_json({"error": f"{type(exc).__name__} : {exc}"}, 500)
            return
        log(f"dictee : {round(duration, 1)} s -> {len(text)} caracteres")
        self.send_json({"text": text, "duration": round(duration, 2)})

    # -- chat ------------------------------------------------------------- #
    def handle_chat(self):
        if _MOSS["active"] or _PLEX["active"]:
            self.send_json({"error": "Un studio audio est actif : quittez l'onglet MOSS-TTS ou PersonaPlex pour discuter."}, 409)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > 60 * 1024 * 1024:
            self.send_json({"error": "pieces jointes trop volumineuses (60 Mo max)"}, 413)
            return
        body = self.read_json()
        text = (body.get("text") or "").strip()
        raw_attachments = body.get("attachments")
        docs, images, errors = prepare_attachments(
            raw_attachments if isinstance(raw_attachments, list) else [])
        if not text and not docs and not images:
            self.send_json({"error": "; ".join(errors) or "message vide"}, 400)
            return
        if not text:
            text = "Analyse la piece jointe." if docs else "Decris cette image."
        mode = "code" if body.get("mode") == "code" else "chat"
        web = bool(body.get("web"))
        auto_web = False
        if not web and mode == "chat" and auto_web_wanted(text):
            web, auto_web = True, True
        log(f"message [{mode}{' + web' if web else ''}] {len(text)} caracteres"
            + (f", {len(docs)} document(s)" if docs else "")
            + (f", {len(images)} image(s)" if images else ""))
        stored = [{"name": doc["name"], "kind": "document", "chars": doc["chars"],
                   "text": doc["text"]} for doc in docs] + \
                 [{"name": image["name"], "kind": "image"} for image in images]

        conv = load_chat(body.get("chat_id")) or {
            "id": new_chat_id(), "title": clean_text(text, 70), "mode": mode,
            "created": time.time(), "messages": [],
        }
        if body.get("regenerate") and conv["messages"]:
            # Relance la derniere demande : la reponse precedente est remplacee.
            msgs = conv["messages"]
            if msgs and msgs[-1].get("role") == "assistant":
                msgs.pop()
            if msgs and msgs[-1].get("role") == "user":
                prev = msgs.pop()
                if not text:
                    text = str(prev.get("content") or "")
                if not stored:
                    stored = prev.get("attachments") or []
                    docs = [{"name": a.get("name") or "document", "kind": "document",
                             "chars": a.get("chars") or len(a.get("text") or ""),
                             "text": a.get("text") or ""}
                            for a in stored if a.get("kind") == "document" and a.get("text")]
        conv["messages"].append({"role": "user", "content": text, "attachments": stored})
        conv["mode"] = mode
        if len(conv["messages"]) == 1:
            conv["title"] = clean_text(text, 70)
        save_chat(conv)

        chat_id = conv["id"]
        cancelled = threading.Event()
        with CANCEL_LOCK:
            CANCEL[chat_id] = cancelled

        steps, sources, answer_parts, reasoning_parts = [], [], [], []

        def emit(event, **data):
            try:
                if event == "step":
                    if data.get("state") == "run":
                        steps.append({"id": data.get("id"), "label": data.get("label"),
                                      "kind": data.get("kind"), "state": "run", "detail": ""})
                    else:
                        for item in steps:
                            if item["id"] == data.get("id"):
                                item["state"] = data.get("state") or "done"
                                item["detail"] = data.get("detail") or ""
                                break
                elif event == "sources":
                    sources[:] = data.get("sources") or []
                elif event == "delta":
                    answer_parts.append(data.get("text") or "")
                self.sse(event, data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                cancelled.set()

        try:
            self.sse_open()
            emit("chat", id=chat_id, title=conv["title"], mode=mode)
            for message in errors:
                emit("notice", message=message)
            if auto_web:
                emit("notice", message="Question d'actualite : recherche web lancee "
                                       "automatiquement.")
            if mode == "code":
                code_turn(text, conv, emit, cancelled, docs=docs, images=images, web=web)
            else:
                chat_turn(text, conv, mode, web, emit, cancelled, docs=docs, images=images)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            cancelled.set()
        except requests.exceptions.ConnectionError:
            try:
                emit("error", message="Serveur LLM injoignable. Le modele est-il toujours charge ?")
            except Exception:
                pass
        except Exception as exc:
            try:
                emit("error", message=f"{type(exc).__name__} : {exc}")
            except Exception:
                pass
        finally:
            with CANCEL_LOCK:
                CANCEL.pop(chat_id, None)
            answer = "".join(answer_parts).strip()
            if answer:
                conv["messages"].append({
                    "role": "assistant", "content": answer, "steps": steps,
                    "sources": take_sources(sources),
                    "reasoning": clean_text("".join(reasoning_parts), 700) or None,
                })
                save_chat(conv)
            self.close_connection = True


class StudioServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def existing_app(url):
    try:
        resp = requests.get(url + "/api/status", timeout=(2, 3))
        if resp.status_code != 200:
            return False
        data = resp.json()
        return "version" in data and not data.get("closing")
    except Exception:
        return False


def main():
    global CLOSING
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ensure_portable_folders()

    url = f"http://127.0.0.1:{PORT}"
    try:
        httpd = StudioServer((BIND_HOST, PORT), Handler)
        cleanup_orphans()
    except OSError:
        if existing_app(url):
            print("DebridAI tourne deja : " + url)
            if OPEN_BROWSER:
                webbrowser.open(url)
                time.sleep(2)
            return
        print(f"[erreur] Port {PORT} deja utilise. Ferme l'autre programme ou change DEBRIDAI_PORT.")
        input("\nEntree pour fermer...")
        return

    binary = find_llama_bin()
    qwen4_binary = server_binary({"arch": "qwen4exp"})
    models = find_models()
    print("=" * 68)
    print("  DebridAI - chat et code avec des modeles locaux")
    print("=" * 68)
    print(f"  Interface   : {url}")
    print(f"  Modeles     : {len(models)} trouve(s)")
    print(f"  llama-server: {binary or 'INTROUVABLE'}")
    if qwen4_binary and qwen4_binary != binary:
        print(f"  Qwen4       : {qwen4_binary}")
    print(f"  Port LLM    : {LLM_PORT}")
    print("  Ctrl+C pour arreter (le modele charge est decharge).")
    print("=" * 68)
    log(f"DebridAI {VERSION} demarre sur {url}")
    log(f"{len(models)} modele(s) trouve(s), llama-server : {binary or 'introuvable'}")

    model = get_model()
    if model and server_binary(model) and should_autoload():
        print(f"  Chargement de {model['label']} en arriere-plan...")
        threading.Thread(target=start_model, args=(model["name"], "demarrage"),
                         daemon=True).start()

    if OPEN_BROWSER:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nArret de DebridAI.")
    finally:
        CLOSING = True
        try:
            httpd.server_close()
        except Exception:
            pass
        try:
            moss_worker_stop()
        except Exception:
            pass
        try:
            plex_worker_stop()
        except Exception:
            pass
        stop_llm()


if __name__ == "__main__":
    main()
