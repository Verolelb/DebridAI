#!/usr/bin/env python3
"""Worker MOSS-TTS (studio audio) : garde le modele charge sur le GPU.

Lance par le serveur avec le Python du runtime MOSS (torch CUDA + transformers).
Lit des demandes JSON sur stdin, ecrit un WAV et repond en JSON sur stdout.
Protocole :
  {"op": "speak", "text": "...", "language": "French"|null, "ref": "chemin"|null,
   "tokens": null|int, "n_vq": 32, "out": "chemin.wav"}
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


def patch_torchaudio_load():
    """torchaudio.load passe par torchcodec/FFmpeg : souvent absent sur Windows.
    On lit les fichiers audio avec soundfile (wav, flac, ogg, mp3) et on garde
    l'ancienne fonction en secours."""
    try:
        import torch
        import torchaudio
        import soundfile as sf

        original = torchaudio.load

        def soundfile_load(path, *args, **kwargs):
            try:
                data, sr = sf.read(str(path), dtype="float32", always_2d=True)
                return torch.from_numpy(data.T.copy()), int(sr)
            except Exception:
                return original(path, *args, **kwargs)

        torchaudio.load = soundfile_load
    except Exception as exc:
        print("lecture audio : soundfile indisponible : " + repr(exc), file=sys.stderr)


def load_engine(model_dir, codec_dir):
    import torch
    from transformers import AutoModel, AutoProcessor

    torch.backends.cuda.enable_cudnn_sdp(False)
    torch.backends.cuda.enable_flash_sdp(True)
    torch.backends.cuda.enable_mem_efficient_sdp(True)
    torch.backends.cuda.enable_math_sdp(True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device != "cuda":
        raise RuntimeError("carte graphique NVIDIA (CUDA) non detectee")
    dtype = torch.bfloat16
    print("chargement du processeur MOSS-TTS...", file=sys.stderr)
    processor = AutoProcessor.from_pretrained(model_dir, trust_remote_code=True,
                                              codec_path=codec_dir,
                                              codec_attention_implementation="sdpa")
    processor.audio_tokenizer = processor.audio_tokenizer.to(device)
    print("chargement du modele MOSS-TTS...", file=sys.stderr)
    try:
        model = AutoModel.from_pretrained(model_dir, trust_remote_code=True,
                                          attn_implementation="sdpa",
                                          torch_dtype=dtype).to(device)
    except TypeError:
        model = AutoModel.from_pretrained(model_dir, trust_remote_code=True,
                                          attn_implementation="sdpa",
                                          dtype=dtype).to(device)
    model.eval()
    try:
        torch.cuda.empty_cache()
    except Exception:
        pass
    return processor, model, device


def speak(processor, model, req):
    import torch
    import soundfile as sf

    text = str(req.get("text") or "").strip()
    if not text:
        raise ValueError("texte vide")
    out = str(req.get("out") or "")
    if not out:
        raise ValueError("sortie manquante")
    language = req.get("language") or None
    ref = req.get("ref") or None
    tokens = req.get("tokens")
    try:
        tokens = int(tokens) if tokens not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        tokens = None
    # v1.5 (codec v2, 12 codebooks) impose n_vq = config.n_vq ; on suit le modele.
    config_nq = int(getattr(processor.model_config, "n_vq", 12) or 12)
    n_vq = config_nq
    kwargs = {"text": text}
    if language:
        kwargs["language"] = language
    if ref:
        if not os.path.isfile(ref):
            raise RuntimeError("audio de reference introuvable")
        kwargs["reference"] = [ref]
    if tokens:
        kwargs["tokens"] = tokens
    messages = [[processor.build_user_message(**kwargs)]]
    batch = processor(messages, mode="generation")
    input_ids = batch["input_ids"].to(model.device)
    attention_mask = batch["attention_mask"].to(model.device)
    if tokens:
        max_new = min(4096, max(32, tokens + 32))
    else:
        # Environ 12,5 trames par seconde ; marge large mais bornee.
        max_new = min(4096, max(96, int(len(text) * 2.2) + 96))
    with torch.no_grad():
        outputs = model.generate(
            input_ids=input_ids,
            attention_mask=attention_mask,
            max_new_tokens=max_new,
            do_sample=True,
            audio_temperature=1.7,
            audio_top_p=0.8,
            audio_top_k=25,
            audio_repetition_penalty=1.0,
            n_vq_for_inference=n_vq,
        )
    audio = None
    for message in processor.decode(outputs):
        if message is None:
            continue
        items = getattr(message, "audio_codes_list", None) or []
        if not items:
            continue
        first = items[0]
        audio = first.detach().to("cpu", dtype=torch.float32) if hasattr(first, "detach") else first
        break
    if audio is None:
        raise RuntimeError("aucun audio genere")
    sr = int(processor.model_config.sampling_rate)
    if audio.dim() == 1:
        data = audio.numpy()
    elif audio.dim() == 2:
        # (canaux, echantillons) -> (echantillons, canaux)
        data = audio.transpose(0, 1).contiguous().numpy()
    else:
        data = audio.reshape(-1).numpy()
    sf.write(out, data, sr, subtype="PCM_16")
    return {"ok": True, "out": out, "sr": sr, "seconds": round(len(data) / float(sr), 2)}


def main():
    if len(sys.argv) < 3:
        emit({"ready": False, "error": "arguments manquants (modele, codec)"})
        return
    model_dir, codec_dir = sys.argv[1], sys.argv[2]
    patch_torchaudio_load()
    try:
        processor, model, _device = load_engine(model_dir, codec_dir)
    except Exception as exc:
        print("echec du chargement : " + repr(exc), file=sys.stderr)
        emit({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    emit({"ready": True, "sr": int(getattr(processor.model_config, "sampling_rate", 24000))})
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
        try:
            emit(speak(processor, model, req))
        except Exception as exc:
            print("echec de synthese : " + repr(exc), file=sys.stderr)
            emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


main()
