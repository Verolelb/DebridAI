#!/usr/bin/env python3
"""Worker Qwen3-TTS (voix naturelle) : garde le modele charge sur le GPU.

Lance par le serveur avec le Python qui contient torch (CUDA) et qwen-tts.
Lit des demandes JSON sur stdin, ecrit un WAV et repond en JSON sur stdout.
"""
import json
import os
import sys

# Les bibliotheques (librosa, pydub, qwen_tts...) ecrivent parfois sur stdout :
# on garde le vrai stdout pour le protocole JSON et tout le reste part sur stderr.
OUT = sys.stdout
sys.stdout = sys.stderr


def emit(obj):
    OUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    OUT.flush()


def main():
    model_dir = sys.argv[1]
    try:
        import torch
        if not torch.cuda.is_available():
            raise RuntimeError("carte graphique NVIDIA (CUDA) non detectee")
        from qwen_tts import Qwen3TTSModel
        model = Qwen3TTSModel.from_pretrained(model_dir, device_map="cuda:0",
                                              dtype=torch.bfloat16)
    except Exception as exc:
        emit({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    try:
        speakers = list(model.get_supported_speakers() or [])
    except Exception:
        speakers = []
    emit({"ready": True, "speakers": speakers})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        if req.get("quit"):
            break
        path = req.get("out")
        try:
            import soundfile as sf
            text = req.get("text") or ""
            # Limite de securite : evite une generation qui boucle sans fin
            # (environ 2,5 fois la duree normale de lecture).
            max_new = min(2048, max(64, int(len(text) * 2) + 64))
            wavs, sr = model.generate_custom_voice(
                text=text,
                language=req.get("language") or "English",
                speaker=req.get("speaker") or "Aiden",
                max_new_tokens=max_new,
            )
            sf.write(path, wavs[0], sr)
            emit({"ok": True, "path": path, "sr": int(sr)})
        except Exception as exc:
            emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


main()
