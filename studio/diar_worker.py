#!/usr/bin/env python3
"""Worker MOSS-Transcribe-Diarize 0.9B : dictee enrichie (GPU).

Lance par le serveur avec le Python de son runtime (torch CUDA + transformers).
Lit des demandes JSON sur stdin, ecrit la reponse en JSON sur stdout.
Protocole :
  {"op": "transcribe", "audio": "chemin.wav"}
  {"op": "ping"} / {"op": "quit"}
La reponse contient le texte brut (horodatage + locuteurs) et le texte simple
sans repere, utilise pour la dictee.
"""
import json
import os
import re
import sys

OUT = sys.stdout
sys.stdout = sys.stderr


def emit(obj):
    OUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    OUT.flush()


def load_engine(model_dir, code_dir):
    if code_dir and code_dir not in sys.path:
        sys.path.insert(0, code_dir)
    import torch
    from transformers import AutoModelForCausalLM, AutoProcessor
    if not torch.cuda.is_available():
        raise RuntimeError("carte graphique NVIDIA (CUDA) non detectee")
    print("chargement du modele MOSS-Transcribe-Diarize...", file=sys.stderr)
    model = AutoModelForCausalLM.from_pretrained(
        model_dir, trust_remote_code=True, dtype="auto", attn_implementation="sdpa")
    model = model.to(dtype=torch.bfloat16).to("cuda").eval()
    processor = AutoProcessor.from_pretrained(model_dir, trust_remote_code=True)
    print("modele MOSS-Transcribe-Diarize charge.", file=sys.stderr)
    return model, processor, torch


def plain_from_segments(model, processor, torch, raw):
    try:
        from moss_transcribe_diarize import parse_transcript
        parts = []
        for seg in parse_transcript(raw):
            text = str(getattr(seg, "text", "") or "").strip()
            if text:
                parts.append(text)
        if parts:
            return " ".join(parts)
    except Exception:
        pass
    # Repli : retire les reperes [mm:ss] / locuteur.
    cleaned = re.sub(r"\[[^\]]*\]", " ", str(raw or ""))
    cleaned = re.sub(r"(?im)^\s*(speaker|locuteur)\s*\d+\s*:\s*", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def transcribe(model, processor, torch, req):
    audio = str(req.get("audio") or "")
    if not audio or not os.path.isfile(audio):
        raise RuntimeError("audio introuvable")
    from moss_transcribe_diarize.inference_utils import (
        build_transcription_messages, generate_transcription, resolve_device)
    device = resolve_device("auto")
    messages = build_transcription_messages(audio)
    result = generate_transcription(
        model, processor, messages, max_new_tokens=2048, do_sample=False,
        device=device, dtype=torch.bfloat16)
    raw = str(result.get("text") or "").strip()
    return {"ok": True, "raw": raw, "text": plain_from_segments(model, processor, torch, raw)}


def main():
    if len(sys.argv) < 3:
        emit({"ready": False, "error": "arguments manquants (modele, code)"})
        return
    model_dir, code_dir = sys.argv[1], sys.argv[2]
    try:
        model, processor, torch = load_engine(model_dir, code_dir)
    except Exception as exc:
        print("echec du chargement : " + repr(exc), file=sys.stderr)
        emit({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    emit({"ready": True})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        op = req.get("op") or "transcribe"
        if op == "quit":
            break
        if op == "ping":
            emit({"ok": True, "pong": True})
            continue
        try:
            emit(transcribe(model, processor, torch, req))
        except Exception as exc:
            print("echec de transcription : " + repr(exc), file=sys.stderr)
            emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


main()
