#!/usr/bin/env python3
"""Worker MOSS-TTS-Nano (ONNX, CPU) : voix legere de l'onglet Voix.

Lance par le serveur avec le Python du runtime nano (onnxruntime + torch CPU).
Lit des demandes JSON sur stdin, ecrit un WAV et repond en JSON sur stdout.
Protocole :
  {"op": "voices"}
  {"op": "speak", "text": "...", "voice": "Ava", "ref": "chemin.wav"|null,
   "out": "chemin.wav", "seed": null}
  {"op": "ping"} / {"op": "quit"}
"""
import json
import os
import subprocess
import sys
import tempfile
import wave

OUT = sys.stdout
sys.stdout = sys.stderr


def emit(obj):
    OUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    OUT.flush()


def load_engine(code_dir, tts_dir, threads):
    if code_dir and code_dir not in sys.path:
        sys.path.insert(0, code_dir)
    # torchaudio 2.9 exige TorchCodec pour lire un fichier audio. On lit l'audio
    # de reference avec soundfile (wav, flac, ogg, mp3) et on rend un tenseur torch.
    import torch
    import torchaudio
    import soundfile as _sf

    def _sf_load(path, *args, **kwargs):
        data, sr = _sf.read(str(path), dtype="float32", always_2d=True)
        return torch.from_numpy(data.T.copy()), int(sr)

    torchaudio.load = _sf_load
    from onnx_tts_runtime import OnnxTtsRuntime
    print("chargement du modele MOSS-TTS-Nano (ONNX CPU)...", file=sys.stderr)
    runtime = OnnxTtsRuntime(
        model_dir=tts_dir,
        thread_count=max(1, int(threads)),
        max_new_frames=375,
        do_sample=True,
        sample_mode="fixed",
        execution_provider="cpu",
        output_dir=os.path.dirname(os.path.abspath(__file__)),
    )
    print("modele MOSS-TTS-Nano charge.", file=sys.stderr)
    return runtime


def list_voices(runtime):
    voices = []
    for item in runtime.list_builtin_voices():
        name = str(item.get("voice") or "").strip()
        if not name:
            continue
        voices.append({"voice": name, "group": str(item.get("group") or ""),
                       "display": str(item.get("display_name") or name)})
    return voices


def speak(runtime, req):
    text = str(req.get("text") or "").strip()
    if not text:
        raise ValueError("texte vide")
    out = str(req.get("out") or "")
    if not out:
        raise ValueError("sortie manquante")
    voice = str(req.get("voice") or "").strip() or "Ava"
    ref = req.get("ref") or None
    if ref and not os.path.isfile(ref):
        raise RuntimeError("audio de reference introuvable")
    seed = req.get("seed")
    try:
        seed = int(seed) if seed not in (None, "") else None
    except (TypeError, ValueError):
        seed = None
    result = runtime.synthesize(
        text=text,
        voice=None if ref else voice,
        prompt_audio_path=ref,
        output_audio_path=out,
        streaming=True,
        enable_wetext=False,
        enable_normalize_tts_text=True,
        seed=seed,
    )
    with wave.open(out, "rb") as handle:
        sr = handle.getframerate()
        frames = handle.getnframes()
    return {"ok": True, "out": out, "sr": int(sr), "seconds": round(frames / float(sr or 1), 2)}


def main():
    if len(sys.argv) < 3:
        emit({"ready": False, "error": "arguments manquants (code, modele)"})
        return
    code_dir, tts_dir = sys.argv[1], sys.argv[2]
    threads = 6
    if len(sys.argv) > 3:
        try:
            threads = int(sys.argv[3])
        except ValueError:
            threads = 6
    try:
        runtime = load_engine(code_dir, tts_dir, threads)
    except Exception as exc:
        print("echec du chargement : " + repr(exc), file=sys.stderr)
        emit({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    try:
        emit({"ready": True, "sr": 48000, "voices": list_voices(runtime)})
    except Exception as exc:
        emit({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        op = req.get("op") or "speak"
        if op == "quit":
            break
        if op == "ping":
            emit({"ok": True, "pong": True})
            continue
        if op == "voices":
            try:
                emit({"ok": True, "voices": list_voices(runtime)})
            except Exception as exc:
                emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            continue
        try:
            emit(speak(runtime, req))
        except Exception as exc:
            print("echec de synthese : " + repr(exc), file=sys.stderr)
            emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})

main()
