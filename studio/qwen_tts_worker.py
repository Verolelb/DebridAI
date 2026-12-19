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


def apply_speedups():
    """Rend l'attention et les normalisations du modele plus rapides.

    - Le talker a 16 tetes Q pour 8 tetes K/V (GQA). L'attention de
      transformers ne developpe pas K/V quand un masque est present : PyTorch
      tombe alors sur le calcul "math" (tres lent, ~2 fois plus long) au lieu
      du noyau efficace. On developpe K/V nous-memes avant l'appel.
    - Le RMSNorm en PyTorch pur (float32 + pow/mean/rsqrt) devient F.rms_norm.
    """
    import torch.nn.functional as F
    from transformers.modeling_utils import ALL_ATTENTION_FUNCTIONS
    import qwen_tts.core.models.modeling_qwen3_tts as modeling

    def sdpa_gqa(module, query, key, value, attention_mask, dropout=0.0, scaling=None,
                 is_causal=None, **kwargs):
        if key.shape[1] != query.shape[1]:
            reps = query.shape[1] // key.shape[1]
            if reps >= 1 and reps * key.shape[1] == query.shape[1]:
                key = key.repeat_interleave(reps, dim=1)
                value = value.repeat_interleave(reps, dim=1)
        if attention_mask is not None and attention_mask.ndim == 4:
            attention_mask = attention_mask[:, :, :, : key.shape[-2]]
        if is_causal is None:
            is_causal = query.shape[2] > 1 and attention_mask is None and getattr(module, "is_causal", True)
        out = F.scaled_dot_product_attention(query, key, value, attn_mask=attention_mask,
                                             dropout_p=dropout, scale=scaling, is_causal=is_causal)
        return out.transpose(1, 2).contiguous(), None

    def rms_norm_forward(self, hidden_states):
        weight = self.weight
        if weight.dtype != hidden_states.dtype:
            weight = weight.to(hidden_states.dtype)
        return F.rms_norm(hidden_states, (hidden_states.shape[-1],), weight, self.variance_epsilon)

    ALL_ATTENTION_FUNCTIONS["sdpa"] = sdpa_gqa
    modeling.Qwen3TTSRMSNorm.forward = rms_norm_forward


def main():
    model_dir = sys.argv[1]
    try:
        import torch
        if not torch.cuda.is_available():
            raise RuntimeError("carte graphique NVIDIA (CUDA) non detectee")
        model = None
        try:
            # Moteur rapide : graphes CUDA (plusieurs fois plus rapide que la lecture).
            from faster_qwen3_tts import FasterQwen3TTS
            model = FasterQwen3TTS.from_pretrained(model_dir)
            try:
                model.warmup(prefill_len=100)
            except Exception as exc:
                print("warmup du moteur rapide impossible : " + repr(exc), file=sys.stderr)
        except Exception as exc:
            print("moteur rapide indisponible (" + repr(exc) + "), retour au moteur standard",
                  file=sys.stderr)
            model = None
        if model is None:
            from qwen_tts import Qwen3TTSModel
            try:
                apply_speedups()
            except Exception as exc:
                print("accelerations non appliquees : " + repr(exc), file=sys.stderr)
            model = Qwen3TTSModel.from_pretrained(model_dir, device_map="cuda:0",
                                                  dtype=torch.bfloat16)
    except Exception as exc:
        emit({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    try:
        lister = getattr(model, "get_supported_speakers", None)
        if lister is None:
            lister = getattr(getattr(model, "model", None), "get_supported_speakers", None)
        speakers = list(lister() or []) if lister else []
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
