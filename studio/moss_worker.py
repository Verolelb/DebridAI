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


def synth_audio(processor, model, text, language=None, ref=None, tokens=None):
    """Genere un audio et renvoie (donnees numpy, sr)."""
    import torch

    if not text:
        raise ValueError("texte vide")
    tokens = tokens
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
    return data, sr


def speak(processor, model, req):
    import soundfile as sf

    text = str(req.get("text") or "").strip()
    if not text:
        raise ValueError("texte vide")
    out = str(req.get("out") or "")
    if not out:
        raise ValueError("sortie manquante")
    data, sr = synth_audio(processor, model, text, language=req.get("language") or None,
                           ref=req.get("ref") or None, tokens=req.get("tokens"))
    sf.write(out, data, sr, subtype="PCM_16")
    return {"ok": True, "out": out, "sr": sr, "seconds": round(len(data) / float(sr), 2)}


def dialogue(processor, model, req):
    """Dialogue a deux voix : chaque replique est lue avec la voix de son
    locuteur (audio de reference A ou B), puis les morceaux sont colles."""
    import numpy as np
    import soundfile as sf

    lines = req.get("lines") or []
    if not isinstance(lines, list) or not lines:
        raise ValueError("dialogue vide")
    out = str(req.get("out") or "")
    if not out:
        raise ValueError("sortie manquante")
    refs = req.get("refs") or {}
    language = req.get("language") or None
    pieces = []
    sr = None
    gap_done = False
    for line in lines:
        speaker = str(line.get("speaker") or "A").strip().upper()[:1]
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        ref = refs.get(speaker) or refs.get("A") or None
        data, line_sr = synth_audio(processor, model, text, language=language, ref=ref)
        if data.ndim == 1:
            data = data.reshape(-1, 1)
        if sr is None:
            sr = line_sr
        if pieces and not gap_done:
            gap = np.zeros((int(0.3 * sr), max(1, data.shape[1])), dtype=np.float32)
            pieces.append(gap)
        pieces.append(data.astype(np.float32))
        gap_done = False
    if not pieces or sr is None:
        raise RuntimeError("aucune replique generee")
    channels = max(p.shape[1] for p in pieces)
    fixed = []
    for p in pieces:
        if p.shape[1] < channels:
            p = np.repeat(p, channels, axis=1) if p.shape[1] == 1 else p
        fixed.append(p)
    audio = np.concatenate(fixed, axis=0)
    sf.write(out, audio, sr, subtype="PCM_16")
    return {"ok": True, "out": out, "sr": int(sr), "seconds": round(len(audio) / float(sr), 2),
            "lines": sum(1 for l in lines if str(l.get("text") or "").strip())}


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
            if op == "dialogue":
                emit(dialogue(processor, model, req))
            else:
                emit(speak(processor, model, req))
        except Exception as exc:
            print("echec de synthese : " + repr(exc), file=sys.stderr)
            emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


main()
