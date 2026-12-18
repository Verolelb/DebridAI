#!/usr/bin/env python3
"""Dictee hors processus pour DebridAI.

Le .exe n'embarque pas faster-whisper (plusieurs centaines de Mo) : il confie
l'audio a ce script, execute par le Python du venv (studio\.venv) ou
faster-whisper est installe. Sortie : une ligne JSON sur stdout.

Usage : stt_worker.py <audio> <modele> <langue> <prompt>
"""

from __future__ import annotations

import json
import sys


def main(argv):
    if len(argv) < 5:
        print(json.dumps({"error": "usage: stt_worker.py <audio> <modele> <langue> <prompt>"}))
        return 2
    path, model_name, lang, prompt = argv[1:5]
    from faster_whisper import WhisperModel

    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, info = model.transcribe(path, language=lang, beam_size=1,
                                      vad_filter=True, initial_prompt=prompt,
                                      condition_on_previous_text=False)
    text = " ".join(segment.text.strip() for segment in segments).strip()
    print(json.dumps({"text": text, "duration": getattr(info, "duration", 0.0)}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
