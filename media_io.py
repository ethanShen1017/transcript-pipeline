"""Read local transcripts and produce bounded, mono PCM clips from trusted media."""

import html
import re
import subprocess
import wave
from contextlib import contextmanager
from pathlib import Path


class PipelineError(Exception):
    """Only messages written here are safe to include in the batch report."""


def read_transcript(path: Path) -> str:
    raw = path.read_text(encoding="utf-8-sig").strip()
    if path.suffix.lower() == ".txt":
        result = raw
    elif path.suffix.lower() in {".vtt", ".srt"}:
        lines = []
        for block in re.split(r"\n[ \t]*\n+", raw):
            rows = block.strip().splitlines()
            if not rows or rows[0].startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
                continue
            cue = next((i for i, row in enumerate(rows[:2]) if "-->" in row), None)
            if cue is None:
                continue
            for row in rows[cue + 1:]:
                text = html.unescape(re.sub(r"<[^>]*>", "", row)).strip()
                if text and (not lines or text != lines[-1]):
                    lines.append(text)
        result = "\n".join(lines)
    else:
        raise PipelineError("transcript must be UTF-8 TXT, VTT or SRT")
    if not result:
        raise PipelineError("empty transcript or no readable captions")
    return result


@contextmanager
def audio_reader(path: Path, scratch: Path, timeout: float):
    reader = None
    if path.suffix.lower() == ".wav":
        try:
            reader = wave.open(str(path), "rb")
            if reader.getparams()[:3] != (1, 2, 16000):
                reader.close()
                reader = None
        except (EOFError, wave.Error):
            reader = None
    if reader is None:
        normalized = scratch / "decoded.wav"
        try:
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
                 "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-c:a",
                 "pcm_s16le", str(normalized)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                check=True, timeout=timeout,
            )
            reader = wave.open(str(normalized), "rb")
        except subprocess.TimeoutExpired:
            raise PipelineError("audio conversion timed out") from None
        except (OSError, subprocess.CalledProcessError, EOFError, wave.Error):
            raise PipelineError("cannot decode media, check file and ffmpeg") from None
    with reader:
        yield reader


def save_clip(path: Path, pcm: bytes):
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(pcm)


def text_chunks(text: str, limit: int):
    """Prefer paragraph and sentence boundaries. Keep unbroken text bounded too."""
    while len(text) > limit:
        cut = max(text.rfind(token, 0, limit) for token in ("\n", "。", "！", "？", ". ", "! ", "? "))
        if cut < limit // 3:
            cut = text.rfind(" ", 0, limit)
        cut = cut + 1 if cut > 0 else limit
        yield text[:cut].strip()
        text = text[cut:].lstrip()
    if text:
        yield text
