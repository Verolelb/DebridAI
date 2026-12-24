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


def _setup_cuda_dlls():
    """Ajoute les DLL CUDA/cuDNN installees par pip (paquets nvidia-*) dans le processus."""
    try:
        base = os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")
        if not os.path.isdir(base):
            return False
        found = False
        for sub in ("cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"):
            for leaf in (("bin",), ("bin", "x86_64"), ("lib",)):
                d = os.path.join(base, sub, *leaf)
                if os.path.isdir(d):
                    try:
                        os.add_dll_directory(d)
                    except OSError:
                        pass
                    os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
                    found = True
        return found
    except Exception:
        return False


def _gpu_free_mb():
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=flags)
        if out.returncode != 0:
            return None
        vals = [int(line.strip()) for line in out.stdout.splitlines() if line.strip().isdigit()]
        return max(vals) if vals else None
    except Exception:
        return None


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
    import ort_cpu_runtime as _ocr
    from onnx_tts_runtime import OnnxTtsRuntime

    # GPU CUDA si onnxruntime-gpu et les DLL nvidia-* sont installes et si la carte
    # a assez de memoire libre ; sinon CPU. DEBRIDAI_NANO_GPU=cpu force le CPU.
    use_cuda = False
    if os.environ.get("DEBRIDAI_NANO_GPU", "auto").strip().lower() != "cpu" and _setup_cuda_dlls():
        try:
            import onnxruntime as _ort
            if "CUDAExecutionProvider" in _ort.get_available_providers():
                free = _gpu_free_mb()
                if free is not None and free < 4800:
                    print(f"MOSS-TTS-Nano : GPU presque pleine ({free} Mo libres), reste sur le CPU.", file=sys.stderr)
                else:
                    use_cuda = True
        except Exception:
            use_cuda = False
    base_resolver = _ocr._resolve_ort_providers

    def build(cuda):
        if cuda:
            # Memoire GPU bornee (~4,5 Go au total, contexte CUDA compris) pour ne pas
            # affamer le modele de chat ni les autres apps qui utilisent la carte.
            cuda_opts = {"gpu_mem_limit": 2 * 1024 ** 3, "arena_extend_strategy": "kSameAsRequested",
                         "cudnn_conv_algo_search": "HEURISTIC"}
            _ocr._resolve_ort_providers = lambda ep: [("CUDAExecutionProvider", cuda_opts), "CPUExecutionProvider"]
        else:
            _ocr._resolve_ort_providers = base_resolver
        return OnnxTtsRuntime(
            model_dir=tts_dir,
            thread_count=max(1, int(threads)),
            max_new_frames=375,
            do_sample=True,
            sample_mode="fixed",
            execution_provider="cpu",
            output_dir=os.path.dirname(os.path.abspath(__file__)),
        )

    print("chargement du modele MOSS-TTS-Nano (ONNX " + ("GPU CUDA" if use_cuda else "CPU") + ")...", file=sys.stderr)
    runtime = None
    if use_cuda:
        try:
            runtime = build(True)
            # Premier appel a vide : compile les noeuds CUDA pour que la premiere phrase soit rapide.
            fd, warm = tempfile.mkstemp(suffix=".wav", prefix="nano-warmup-")
            os.close(fd)
            try:
                runtime.synthesize(text="Bonjour.", voice="Ava", output_audio_path=warm, streaming=True,
                                   enable_wetext=False, enable_normalize_tts_text=True)
            finally:
                try:
                    os.unlink(warm)
                except OSError:
                    pass
            runtime._debridai_device = "cuda"
        except Exception as exc:
            print("MOSS-TTS-Nano : CUDA indisponible, retour au CPU : " + repr(exc), file=sys.stderr)
            runtime = None
    if runtime is None:
        runtime = build(False)
        runtime._debridai_device = "cpu"
    runtime._debridai_rebuild_cpu = lambda: build(False)
    print("modele MOSS-TTS-Nano charge (" + runtime._debridai_device + ").", file=sys.stderr)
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
        emit({"ready": True, "sr": 48000, "device": getattr(runtime, "_debridai_device", "cpu"),
              "voices": list_voices(runtime)})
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
            if getattr(runtime, "_debridai_device", "cpu") == "cuda":
                try:
                    print("MOSS-TTS-Nano : echec GPU, bascule sur le CPU.", file=sys.stderr)
                    rebuild = getattr(runtime, "_debridai_rebuild_cpu")
                    runtime = rebuild()
                    runtime._debridai_device = "cpu"
                    runtime._debridai_rebuild_cpu = rebuild
                    emit(speak(runtime, req))
                    continue
                except Exception as exc2:
                    print("bascule CPU impossible : " + repr(exc2), file=sys.stderr)
                    exc = exc2
            emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


main()
