#!/usr/bin/env python3
"""DebridAI - fenetre de bureau native (WebView2) autour du serveur local.

Le serveur de server.py tourne dans un fil et sert l'interface ; cette fenetre
affiche http://127.0.0.1:9950 comme une vraie application, sans navigateur ni
console. A la fermeture, le modele charge est decharge (memoire graphique
liberee).

Lancement normal : Start_DebridAI.bat (version Python).
Version .exe      : Build_DebridAI_EXE.bat -> "DebridAI-Portable-<version>.exe".
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if getattr(sys, "frozen", False):
    HERE = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

# Le serveur ne doit pas ouvrir le navigateur : la fenetre native s'en charge.
os.environ.setdefault("DEBRIDAI_NO_BROWSER", "1")

import server  # noqa: E402
import webview  # noqa: E402

TITLE = "DebridAI"
WINDOW_FILE = server.DATA / "window.json"
STORAGE_DIR = Path(os.environ.get("DEBRIDAI_WEBVIEW_DIR")
                   or (server.DATA / "webview"))
SELFTEST = os.environ.get("DEBRIDAI_SELFTEST") == "1"
SELFTEST_FILE = server.DATA / "selftest.txt"


def message_box(text, title=TITLE):
    """Boite de dialogue Windows (le .exe n'a pas de console)."""
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        pass


def load_window_size():
    try:
        data = json.loads(WINDOW_FILE.read_text(encoding="utf-8"))
        width = int(data.get("width") or 0)
        height = int(data.get("height") or 0)
        if width >= 1000 and height >= 660:
            return width, height
    except Exception:
        pass
    return 1360, 880


def save_window_size(window):
    try:
        width, height = int(window.width), int(window.height)
        if width >= 1000 and height >= 660:
            WINDOW_FILE.write_text(json.dumps({"width": width, "height": height}),
                                   encoding="utf-8")
    except Exception:
        pass


def start_server():
    """Serveur HTTP dans un fil.

    Renvoie (httpd, url). httpd vaut None si une instance tourne deja : on s'y
    connecte sans la posseder (elle garde son modele et ses conversations).
    Si le port est encore occupe par une instance en cours de fermeture, on
    attend un peu qu'elle libere le port au lieu d'echouer.
    """
    url = f"http://127.0.0.1:{server.PORT}"
    deadline = time.time() + 20
    while True:
        try:
            httpd = server.StudioServer((server.BIND_HOST, server.PORT), server.Handler)
        except OSError:
            if server.existing_app(url):
                server.log("instance deja active, connexion : " + url)
                return None, url
            if time.time() >= deadline:
                raise
            time.sleep(0.4)
            continue
        threading.Thread(target=httpd.serve_forever, daemon=True, name="studio-http").start()
        server.log("serveur pret : " + url)
        return httpd, url


def watch_existing(window, url, state):
    """Surveille l'instance a laquelle on s'est connecte. Si elle s'arrete
    (sa fenetre est fermee), on demarre notre propre serveur et on recharge
    l'interface, sinon la fenetre resterait sans serveur."""
    while not state["stop"]:
        time.sleep(1.0)
        if state["stop"]:
            return
        if server.existing_app(url):
            continue
        deadline = time.time() + 20
        while not state["stop"]:
            try:
                httpd = server.StudioServer((server.BIND_HOST, server.PORT), server.Handler)
            except OSError:
                if time.time() >= deadline:
                    return
                time.sleep(0.4)
                continue
            if state["stop"]:
                httpd.server_close()
                return
            threading.Thread(target=httpd.serve_forever, daemon=True,
                             name="studio-http").start()
            state["httpd"] = httpd
            server.log("instance existante fermee : serveur local demarre")
            try:
                window.load_url(url)
            except Exception as exc:
                server.log("rechargement impossible : " + repr(exc))
            autoload_model()
            return


def autoload_model():
    if not server.should_autoload():
        return
    model = server.get_model()
    if not model or not server.find_llama_bin():
        return
    server.log("chargement de " + model["label"])
    threading.Thread(target=server.start_model, args=(model["name"], "demarrage"),
                     daemon=True, name="studio-model").start()


def allow_microphone(window):
    """Autorise le micro pour l'interface locale (WebView2 demande sinon)."""

    def attach():
        try:
            from Microsoft.Web.WebView2.Core import (CoreWebView2PermissionKind,
                                                      CoreWebView2PermissionState)
            core = window.native.webview.CoreWebView2
            if core is None:
                return

            def on_permission(sender, args):
                try:
                    if args.PermissionKind == CoreWebView2PermissionKind.Microphone:
                        args.State = CoreWebView2PermissionState.Allow
                        args.Handled = True
                except Exception:
                    pass

            core.PermissionRequested += on_permission
            server.log("micro autorise pour l'interface")
        except Exception as exc:
            # Sans ce reglage, WebView2 affiche sa propre demande de permission.
            server.log("permission micro non geree : " + repr(exc))

    try:
        # CoreWebView2 n'est accessible que depuis le fil de l'interface.
        from System import Action
        form = window.native
        if form.InvokeRequired:
            form.Invoke(Action(attach))
        else:
            attach()
    except Exception as exc:
        server.log("permission micro : " + repr(exc))


def dark_title_bar(window):
    """Barre de titre sombre, assortie a l'interface."""
    try:
        handle = int(window.native.Handle.ToInt32())
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(value),
                                                   ctypes.sizeof(value))
    except Exception:
        pass


def run_selftest(window):
    """Verification automatique (DEBRIDAI_SELFTEST=1) : l'interface est
    bien chargee dans la fenetre native, puis on ferme."""
    def check():
        try:
            time.sleep(1.5)
            ui = window.evaluate_js(
                "JSON.stringify({title: document.title,"
                " brand: !!document.querySelector('.brand'),"
                " input: !!document.getElementById('input'),"
                " unload: !!document.getElementById('modelUnloadTop'),"
                " settings: !!document.getElementById('settingsBtn'),"
                " terminal: !!document.getElementById('termBtn'),"
                " footer: !!document.querySelector('.footnote')})")
            try:
                import ctranslate2
                import faster_whisper
                stt_import = {"ok": True,
                              "faster_whisper": getattr(faster_whisper, "__version__", ""),
                              "ctranslate2": getattr(ctranslate2, "__version__", "")}
            except Exception as exc:
                stt_import = {"ok": False, "error": repr(exc)}
            try:
                from kokoro_onnx import Kokoro  # noqa: F401
                import espeakng_loader
                import phonemizer
                tts_import = {"ok": True,
                              "lib": str(espeakng_loader.get_library_path()),
                              "data": str(espeakng_loader.get_data_path()),
                              "phonemes": phonemizer.phonemize("bonjour", "fr-fr")}
            except Exception as exc:
                tts_import = {"ok": False, "error": repr(exc)}
            payload = {"ui": json.loads(ui or "{}"),
                       "root": str(server.ROOT), "app": str(server.APP_DIR),
                       "models": len(server.find_models()),
                       "llama": str(server.find_llama_bin()),
                       "stt": server.stt_status(), "stt_import": stt_import,
                       "tts": server.tts_status(), "tts_import": tts_import}
            SELFTEST_FILE.write_text(json.dumps(payload, ensure_ascii=False),
                                     encoding="utf-8")
        except Exception as exc:
            SELFTEST_FILE.write_text("erreur: " + repr(exc), encoding="utf-8")
        finally:
            time.sleep(0.5)
            try:
                window.destroy()
            except Exception:
                pass

    threading.Thread(target=check, daemon=True, name="studio-selftest").start()


def allow_audio_autoplay():
    """WebView2 bloque la lecture audio sans clic (NotAllowedError).
    On ajoute l'option Chromium qui autorise la lecture automatique."""
    try:
        from webview.platforms import edgechromium as ec
        real = ec.CoreWebView2CreationProperties
        if getattr(real, "_debridai_autoplay", False):
            return

        class _Props(real):
            _debridai_autoplay = True

            def __setattr__(self, name, value):
                if name == "AdditionalBrowserArguments":
                    extra = "--autoplay-policy=no-user-gesture-required"
                    if extra not in (value or ""):
                        value = ((value or "") + " " + extra).strip()
                super().__setattr__(name, value)

        ec.CoreWebView2CreationProperties = _Props
    except Exception as exc:
        server.log("autoplay audio non regle : " + repr(exc))


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    server.ensure_portable_folders()
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)

    try:
        httpd, url = start_server()
    except OSError as exc:
        message_box(f"Le port {server.PORT} est deja utilise par un autre programme.\n\n"
                    "Ferme-le, ou choisis un autre port avec la variable "
                    "DEBRIDAI_PORT, puis relance DebridAI.\n\n"
                    f"Detail : {exc}")
        return 1

    allow_audio_autoplay()
    width, height = load_window_size()
    window = webview.create_window(
        TITLE, url,
        width=width, height=height, min_size=(1000, 660),
        background_color="#0a0b0b", text_select=True, zoomable=False)
    window.events.shown += lambda: dark_title_bar(window)
    window.events.loaded += lambda: allow_microphone(window)
    # Fermeture demandee par le serveur (mise a jour) : on ferme la fenetre
    # normalement pour que le lanceur PyInstaller nettoie son dossier _MEI.
    server.EXIT_HOOK = window.destroy
    if SELFTEST:
        run_selftest(window)

    state = {"stop": False, "httpd": None}
    if httpd is not None:
        server.cleanup_orphans()
        autoload_model()
    else:
        threading.Thread(target=watch_existing, args=(window, url, state),
                         daemon=True, name="studio-watch").start()

    try:
        webview.start(private_mode=False, storage_path=str(STORAGE_DIR))
    except Exception as exc:
        server.log("fenetre impossible : " + repr(exc))
        message_box("Impossible d'ouvrir la fenetre de DebridAI.\n\n"
                    "Le composant WebView2 (Microsoft Edge) est peut-etre absent : "
                    "installe « Microsoft Edge WebView2 Runtime » puis relance.\n\n"
                    f"Detail : {exc}")
        raise
    finally:
        state["stop"] = True
        save_window_size(window)
        active = state["httpd"] or httpd
        if active is not None:
            # Fermer le port d'abord : une nouvelle instance demarrera tout
            # de suite, sans se connecter a une instance en train de mourir.
            server.CLOSING = True
            try:
                active.shutdown()
                active.server_close()
            except Exception:
                pass
            server.log("fermeture : dechargement du modele")
            try:
                server.moss_worker_stop()
            except Exception:
                pass
            try:
                server.se_worker_stop()
            except Exception:
                pass
            try:
                server.mt_worker_stop()
            except Exception:
                pass
            try:
                server.plex_worker_stop()
            except Exception:
                pass
            try:
                server.canary_worker_stop()
            except Exception:
                pass
            try:
                server.magpie_worker_stop()
            except Exception:
                pass
            try:
                server.ttsllama_stop_all()
            except Exception:
                pass
            try:
                server.stop_llm()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
