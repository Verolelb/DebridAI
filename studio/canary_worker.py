#!/usr/bin/env python3
"""Worker Canary-Qwen-2.5B (reconnaissance vocale anglaise, GPU) via CrispASR.

Lance par le serveur avec le Python du runtime (crispasr + CUDA). Garde le
modele GGUF charge sur le GPU. Lit des demandes JSON sur stdin, repond en JSON
sur stdout (le reste de la sortie part sur stderr).
"""
import base64
import json
import sys

OUT = sys.stdout
sys.stdout = sys.stderr


def emit(obj):
    OUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    OUT.flush()


def main():
    if len(sys.argv) < 2:
        emit({"ready": False, "error": "chemin du modele manquant"})
        return
    model_path = sys.argv[1]
    try:
        import numpy as np
        from crispasr import Session

        session = Session(model_path, use_gpu=True, n_gpu_layers=99, n_threads=4)
    except Exception as exc:
        emit({"ready": False, "error": repr(exc)})
        return
    emit({"ready": True, "backend": getattr(session, "backend", "canary-qwen")})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        op = req.get("op")
        if op == "quit":
            break
        if op != "transcribe":
            continue
        try:
            parts = []
            for b64 in req.get("chunks") or []:
                pcm = np.frombuffer(base64.b64decode(b64), dtype=np.float32).copy()
                if pcm.size == 0:
                    continue
                text = " ".join((seg.text or "").strip()
                                for seg in session.transcribe(pcm, sample_rate=16000)).strip()
                if text:
                    parts.append(text)
            emit({"ok": True, "text": " ".join(parts).strip()})
        except Exception as exc:
            emit({"ok": False, "error": str(exc) or exc.__class__.__name__})
    try:
        session.close()
    except Exception:
        pass


if __name__ == "__main__":
    main()
