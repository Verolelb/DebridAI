#!/usr/bin/env python3
"""Worker de traduction francais -> anglais (description des effets sonores MOSS).

Lance par le serveur avec le Python du runtime sound-effect (torch + transformers).
Tourne sur le processeur : le GPU reste au modele audio.
Lit des demandes JSON sur stdin, repond en JSON sur stdout.
Protocole :
  {"op": "translate", "text": "..."}  ->  {"ok": true, "text": "..."}
  {"op": "ping"}                      ->  {"ok": true, "pong": true}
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


def load_model(model_dir):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TORCHDYNAMO_DISABLE"] = "1"
    from transformers import MarianMTModel, MarianTokenizer

    print("chargement du modele de traduction fr -> en...", file=sys.stderr)
    tok = MarianTokenizer.from_pretrained(model_dir, local_files_only=True)
    model = MarianMTModel.from_pretrained(model_dir, local_files_only=True).eval()
    print("modele de traduction charge.", file=sys.stderr)
    return tok, model


def translate(tok, model, text):
    import torch

    text = " ".join(str(text or "").split())
    if not text:
        return ""
    batch = tok([text], return_tensors="pt", padding=True)
    with torch.no_grad():
        out = model.generate(**batch, max_new_tokens=256, num_beams=4)
    return (tok.batch_decode(out, skip_special_tokens=True)[0] or "").strip()


def main():
    if len(sys.argv) < 2:
        emit({"ready": False, "error": "argument manquant (modele)"})
        return
    model_dir = sys.argv[1]
    try:
        tok, model = load_model(model_dir)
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
        op = req.get("op") or "translate"
        if op == "quit":
            break
        if op == "ping":
            emit({"ok": True, "pong": True})
            continue
        try:
            emit({"ok": True, "text": translate(tok, model, req.get("text"))})
        except Exception as exc:
            print("echec de traduction : " + repr(exc), file=sys.stderr)
            emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


main()
