"""Example adapter for a pre-staged faster-whisper model and installed Argos pairs."""

import contextlib
import json
import os
from pathlib import Path
import sys


def run(request):
    if request["task"] == "asr":
        os.environ["HF_HUB_OFFLINE"] = "1"
        from faster_whisper import WhisperModel
        directory = Path(sys.argv[1]).resolve(strict=True)
        if not directory.is_dir() or not (directory / "tokenizer.json").is_file():
            raise ValueError("provide a complete local model directory")
        model = WhisperModel(str(directory), device="cpu", compute_type="int8", local_files_only=True)
        segments, _ = model.transcribe(request["wav"], language=request["language"])
        text = "".join(segment.text for segment in segments).strip()
    elif request["task"] == "translate":
        from argostranslate.translate import translate
        text = translate(request["text"], request["language"], request["target"])
    else:
        raise ValueError("unknown task")
    # Empty recognition is ambiguous. Fail safely instead of accepting dropped speech.
    if not text.strip():
        raise ValueError("empty response")
    return {"text": text}


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):
        response = run(json.loads(sys.stdin.buffer.read()))
    print(json.dumps(response))
