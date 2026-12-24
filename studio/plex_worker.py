#!/usr/bin/env python3
"""Worker PersonaPlex 7B INT8 (studio audio dedie) : garde le modele charge sur le GPU.

Lance par le serveur avec le Python du runtime PersonaPlex (torch CUDA + moshi).
Lit des demandes JSON sur stdin, ecrit un WAV et repond en JSON sur stdout.
Protocole :
  {"op": "run", "input": "question.wav", "out": "reponse.wav", "text_prompt": "...",
   "voice": "NATF2.pt", "seed": -1, "temp_audio": 0.8, "temp_text": 0.7,
   "topk_audio": 250, "topk_text": 25}
  {"op": "quit"}
"""
import json
import os
import sys
import time

os.environ.setdefault("NO_TORCH_COMPILE", "1")

OUT = sys.stdout
sys.stdout = sys.stderr


def emit(obj):
    OUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    OUT.flush()


def wrap_with_system_tags(text):
    cleaned = str(text or "").strip()
    if cleaned.startswith("<system>") and cleaned.endswith("<system>"):
        return cleaned
    return f"<system> {cleaned} <system>"


def seed_all(seed):
    import random
    import numpy as np
    import torch
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed(seed)
        torch.cuda.manual_seed_all(seed)
    random.seed(seed)
    np.random.seed(seed)
    torch.backends.cudnn.deterministic = False
    torch.backends.cudnn.benchmark = False


def load_engine(src_dir, model_dir):
    import torch
    import sentencepiece
    sys.path.insert(0, src_dir)
    from moshi.models import loaders, LMGen

    if not torch.cuda.is_available():
        raise RuntimeError("carte graphique NVIDIA (CUDA) non detectee")
    device = "cuda"
    mimi_w = os.path.join(model_dir, "tokenizer-e351c8d8-checkpoint125.safetensors")
    moshi_w = os.path.join(model_dir, "model_int8.safetensors")
    tok_p = os.path.join(model_dir, "tokenizer_spm_32k_3.model")
    for path in (mimi_w, moshi_w, tok_p):
        if not os.path.isfile(path):
            raise RuntimeError("fichier de modele absent : " + os.path.basename(path))
    print("chargement du codec audio Mimi...", file=sys.stderr)
    mimi = loaders.get_mimi(mimi_w, device)
    other_mimi = loaders.get_mimi(mimi_w, device)
    text_tokenizer = sentencepiece.SentencePieceProcessor(tok_p)
    print("chargement du modele PersonaPlex 7B INT8...", file=sys.stderr)
    lm = loaders.get_moshi_lm(moshi_w, device=device)
    lm.eval()
    lm_gen = LMGen(
        lm,
        audio_silence_frame_cnt=int(0.5 * mimi.frame_rate),
        sample_rate=mimi.sample_rate,
        device=device,
        frame_rate=mimi.frame_rate,
        save_voice_prompt_embeddings=False,
        use_sampling=True,
        temp=0.8,
        temp_text=0.7,
        top_k=250,
        top_k_text=25,
    )
    mimi.streaming_forever(1)
    other_mimi.streaming_forever(1)
    lm_gen.streaming_forever(1)
    print("chauffe du modele (graphes CUDA)...", file=sys.stderr)
    frame_size = int(mimi.sample_rate / mimi.frame_rate)
    with torch.no_grad():
        for _ in range(4):
            chunk = torch.zeros(1, 1, frame_size, dtype=torch.float32, device=device)
            codes = mimi.encode(chunk)
            _ = other_mimi.encode(chunk)
            for c in range(codes.shape[-1]):
                tokens = lm_gen.step(codes[:, :, c : c + 1])
                if tokens is None:
                    continue
                _ = mimi.decode(tokens[:, 1:9])
                _ = other_mimi.decode(tokens[:, 1:9])
    if torch.cuda.is_available():
        torch.cuda.synchronize()
    return {"device": device, "mimi": mimi, "other_mimi": other_mimi,
            "lm_gen": lm_gen, "tokenizer": text_tokenizer, "src_dir": src_dir}


def run_once(engine, req):
    import numpy as np
    import torch
    import sphn
    sys.path.insert(0, engine["src_dir"])
    from moshi.models.lm import load_audio as lm_load_audio
    from moshi.models.lm import _iterate_audio as lm_iterate_audio
    from moshi.models.lm import encode_from_sphn as lm_encode_from_sphn

    mimi = engine["mimi"]
    other_mimi = engine["other_mimi"]
    lm_gen = engine["lm_gen"]
    text_tokenizer = engine["tokenizer"]
    device = engine["device"]

    input_wav = str(req.get("input") or "")
    output_wav = str(req.get("out") or "")
    voice_path = str(req.get("voice") or "")
    if not input_wav or not os.path.isfile(input_wav):
        raise RuntimeError("audio d'entree introuvable")
    if not output_wav:
        raise RuntimeError("sortie manquante")
    if not voice_path or not os.path.isfile(voice_path):
        raise RuntimeError("voix introuvable")
    text_prompt = str(req.get("text_prompt") or "").strip()
    seed = req.get("seed")
    try:
        seed = int(seed) if seed not in (None, "", "-1") and int(seed) != -1 else None
    except (TypeError, ValueError):
        seed = None
    try:
        lm_gen.temp = max(0.1, min(1.5, float(req.get("temp_audio") or 0.8)))
        lm_gen.temp_text = max(0.1, min(1.5, float(req.get("temp_text") or 0.7)))
        lm_gen.top_k = max(1, int(req.get("topk_audio") or 250))
        lm_gen.top_k_text = max(1, int(req.get("topk_text") or 25))
    except (TypeError, ValueError):
        pass
    if seed is not None:
        seed_all(seed)

    t0 = time.time()
    with torch.no_grad():
        if voice_path.endswith(".pt"):
            lm_gen.load_voice_prompt_embeddings(voice_path)
        else:
            lm_gen.load_voice_prompt(voice_path)
        lm_gen.text_prompt_tokens = (
            text_tokenizer.encode(wrap_with_system_tags(text_prompt)) if text_prompt else None
        )
        mimi.reset_streaming()
        other_mimi.reset_streaming()
        lm_gen.reset_streaming()
        lm_gen.step_system_prompts(mimi)
        mimi.reset_streaming()

        sample_rate = mimi.sample_rate
        user_audio = lm_load_audio(input_wav, sample_rate)
        total_target_samples = user_audio.shape[-1]
        generated_frames = []
        pieces = []
        special = {0: "EPAD", 1: "BOS", 2: "EOS", 3: "PAD"}
        for user_encoded in lm_encode_from_sphn(
            mimi,
            lm_iterate_audio(user_audio, sample_interval_size=lm_gen._frame_size, pad=True),
            max_batch=1,
        ):
            steps = user_encoded.shape[-1]
            for c in range(steps):
                step_in = user_encoded[:, :, c : c + 1]
                tokens = lm_gen.step(step_in)
                if tokens is None:
                    continue
                pcm = mimi.decode(tokens[:, 1:9])
                _ = other_mimi.decode(tokens[:, 1:9])
                generated_frames.append(pcm.detach().cpu().numpy()[0, 0])
                text_token = int(tokens[0, 0, 0].item())
                if text_token not in special:
                    piece = text_tokenizer.id_to_piece(text_token)
                    pieces.append(piece.replace("\u2581", " "))
        if not generated_frames:
            raise RuntimeError("aucune audio generee")
        output_pcm = np.concatenate(generated_frames, axis=-1).astype("float32")
        if output_pcm.shape[-1] > total_target_samples:
            output_pcm = output_pcm[:total_target_samples]
        elif output_pcm.shape[-1] < total_target_samples:
            pad = np.zeros(total_target_samples - output_pcm.shape[-1], dtype=output_pcm.dtype)
            output_pcm = np.concatenate([output_pcm, pad], axis=-1)
        sphn.write_wav(output_wav, output_pcm, sample_rate)
    text = "".join(pieces).strip()
    text = " ".join(text.split())
    return {"ok": True, "out": output_wav, "sr": int(sample_rate),
            "seconds": round(len(output_pcm) / float(sample_rate), 2),
            "elapsed": round(time.time() - t0, 1), "text": text}


def main():
    if len(sys.argv) < 3:
        emit({"ready": False, "error": "arguments manquants (src, modeles)"})
        return
    src_dir, model_dir = sys.argv[1], sys.argv[2]
    try:
        engine = load_engine(src_dir, model_dir)
    except Exception as exc:
        print("echec du chargement : " + repr(exc), file=sys.stderr)
        traceback = __import__("traceback")
        traceback.print_exc()
        emit({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    emit({"ready": True, "sr": 24000})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        op = req.get("op") or "run"
        if op == "quit":
            break
        if op == "ping":
            emit({"ok": True, "pong": True})
            continue
        try:
            emit(run_once(engine, req))
        except Exception as exc:
            import traceback
            traceback.print_exc()
            print("echec de generation : " + repr(exc), file=sys.stderr)
            emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


main()
