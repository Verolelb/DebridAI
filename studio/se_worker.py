#!/usr/bin/env python3
"""Worker MOSS-SoundEffect v2.0 (studio audio) : garde le modele charge sur le GPU.

Lance par le serveur avec le Python du runtime sound-effect (torch CUDA + diffusers).
Lit des demandes JSON sur stdin, ecrit un WAV et repond en JSON sur stdout.
Protocole :
  {"op": "generate", "prompt": "...", "seconds": 10.0, "steps": 50, "cfg": 4.0,
   "seed": 0, "out": "chemin.wav"}
  {"op": "quit"}
"""
import json
import os
import sys

OUT = sys.stdout
sys.stdout = sys.stderr


def emit(obj):
    OUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    OUT.flush()


def load_engine(model_dir, src_dir):
    # TorchDynamo/Triton compile : teste avec triton-windows, il echoue au
    # premier pas (OverflowError dans CUDA Graph). On garde le chemin sans compile.
    os.environ.setdefault("TORCHDYNAMO_DISABLE", "1")
    if src_dir and src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    import torch
    from moss_soundeffect_v2 import MossSoundEffectPipeline

    if not torch.cuda.is_available():
        raise RuntimeError("carte graphique NVIDIA (CUDA) non detectee")
    print("chargement du modele MOSS-SoundEffect v2.0...", file=sys.stderr)
    pipe = MossSoundEffectPipeline.from_pretrained(
        model_dir, torch_dtype=torch.bfloat16, device="cuda")
    # Le DiT est stocke en float32 dans le depot : on passe ses poids en
    # bfloat16 (moitie de memoire) sans toucher aux buffers RoPE complexes.
    try:
        for param in pipe.engine.dit.parameters():
            if param.is_floating_point():
                param.data = param.data.to(torch.bfloat16)
    except Exception:
        pass
    print("modele MOSS-SoundEffect charge.", file=sys.stderr)
    return pipe


def generate(pipe, req):
    import torch
    import soundfile as sf

    prompt = str(req.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("consigne vide")
    out = str(req.get("out") or "")
    if not out:
        raise ValueError("sortie manquante")
    try:
        seconds = float(req.get("seconds") or 10.0)
    except (TypeError, ValueError):
        seconds = 10.0
    seconds = min(30.0, max(0.5, seconds))
    try:
        steps = int(req.get("steps") or 50)
    except (TypeError, ValueError):
        steps = 50
    steps = min(200, max(5, steps))
    try:
        cfg = float(req.get("cfg") if req.get("cfg") is not None else 4.0)
    except (TypeError, ValueError):
        cfg = 4.0
    try:
        seed = int(req.get("seed") or 0)
    except (TypeError, ValueError):
        seed = 0
    # Comme dans le modele officiel : on denoise toujours le latent complet de
    # 30 s puis le pipeline coupe a la duree demandee (un latent plus court
    # peut produire du silence sur certaines consignes).
    audio = pipe(prompt=prompt, seconds=seconds, num_inference_steps=steps,
                 cfg_scale=cfg, seed=seed)
    wav = audio.detach().to("cpu", dtype=torch.float32)
    if wav.ndim == 3:
        wav = wav[0]
    if wav.ndim == 1:
        wav = wav.unsqueeze(0)
    data = wav.transpose(0, 1).contiguous().numpy()  # (echantillons, canaux)
    if data.shape[1] == 1:
        data = data[:, 0]
    sr = int(getattr(pipe, "sample_rate", 48000) or 48000)
    sf.write(out, data, sr, subtype="PCM_16")
    return {"ok": True, "out": out, "sr": sr,
            "seconds": round(data.shape[0] / float(sr), 2)}


def main():
    if len(sys.argv) < 3:
        emit({"ready": False, "error": "arguments manquants (modele, source)"})
        return
    model_dir, src_dir = sys.argv[1], sys.argv[2]
    try:
        pipe = load_engine(model_dir, src_dir)
    except Exception as exc:
        print("echec du chargement : " + repr(exc), file=sys.stderr)
        emit({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    emit({"ready": True, "sr": int(getattr(pipe, "sample_rate", 48000) or 48000)})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        op = req.get("op") or "generate"
        if op == "quit":
            break
        if op == "ping":
            emit({"ok": True, "pong": True})
            continue
        try:
            emit(generate(pipe, req))
        except Exception as exc:
            print("echec de generation : " + repr(exc), file=sys.stderr)
            emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


main()
