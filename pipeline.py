"""Resumable local transcript batches. Requires Python 3.10 or later."""

import argparse
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from media_io import PipelineError, audio_reader, read_transcript, save_clip, text_chunks


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")


def file_digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def commit(path, data):
    temp = path.with_suffix(path.suffix + ".part")
    with temp.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def save(path, value):
    commit(path, encode(value) + b"\n")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


@contextlib.contextmanager
def job_lock(folder):
    # Held by an open file descriptor. A process exit releases the lock.
    with (folder / "job.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise PipelineError("job is locked or locking is unavailable") from None
        yield


def validate(config):
    if not isinstance(config, dict) or not isinstance(config.get("jobs"), list) or not config["jobs"]:
        raise PipelineError("expected a nonempty jobs array")
    if set(config) - {"asr", "translate", "jobs", "chunk_seconds", "chunk_chars"}:
        raise PipelineError("unknown manifest setting")
    for key in ("asr", "translate"):
        command = config.get(key, [])
        if not isinstance(command, list) or not all(isinstance(x, str) and x for x in command):
            raise PipelineError("adapter commands must be arrays of nonempty strings")
    for key, default, maximum in (("chunk_seconds", 60, 600), ("chunk_chars", 1200, 20000)):
        size = config.setdefault(key, default)
        if type(size) is not int or not 1 <= size <= maximum:
            raise PipelineError(f"{key} must be an integer between 1 and {maximum}")
    seen = set()
    for number, job in enumerate(config["jobs"], 1):
        if not isinstance(job, dict) or not all(isinstance(x, str) and x for x in job.values()):
            raise PipelineError(f"job {number} needs nonempty string fields")
        if set(job) - {"id", "kind", "language", "target", "media", "transcript", "revision"}:
            raise PipelineError(f"unknown field in job {number}")
        name = job.get("id", "")
        if (not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name)
                or re.fullmatch(r"con|aux|prn|nul|com\d|lpt\d", name) or name in seen):
            raise PipelineError(f"unsafe or duplicate id in job {number}")
        seen.add(name)
        job.setdefault("target", "en")
        if (job.get("kind") not in {"voice", "podcast", "youtube"}
                or not (job.get("media") or job.get("transcript"))
                or not re.fullmatch("[a-z]{2,3}", job.get("language", ""))
                or not re.fullmatch("[a-z]{2,3}", job["target"])):
            raise PipelineError(f"check kind, local inputs and language codes in {name}")


def invoke(command, request, options):
    stage = request["task"]
    if not command:
        raise PipelineError(f"missing {stage} adapter")
    args = [sys.executable if item == "{python}" else item for item in command]
    for attempt in range(1, options.attempts + 1):
        try:
            result = subprocess.run(
                args, input=encode(request), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=options.timeout, cwd=options.base, check=True,
            )
            answer = json.loads(result.stdout.decode("utf-8"))
            if isinstance(answer, dict):
                value = answer.get("text")
                if isinstance(value, str) and value.strip():
                    return value.strip()
                if stage == "asr" and answer == {"silence": True}:
                    return ""
            reason = "empty or malformed response"
        except subprocess.TimeoutExpired:
            reason = "timed out"
        except subprocess.CalledProcessError as exc:
            reason = f"exit code {exc.returncode}"
        except (UnicodeError, ValueError):
            reason = "invalid UTF-8 JSON"
        except OSError:
            raise PipelineError(f"cannot start {stage} adapter") from None
        if attempt < options.attempts:
            time.sleep(min(2 ** (attempt - 1), 8))
    raise PipelineError(f"{stage} failed after {attempt} attempt(s) ({reason})")


def checkpoint(folder, stage, number, key, create):
    directory = folder / stage
    directory.mkdir(exist_ok=True)
    path = directory / f"{number:06d}.json"
    if path.exists():
        try:
            cached = read(path)
            text = cached["text"]
            if (isinstance(text, str) and (stage == "asr" or text.strip())
                    and cached["checksum"] == digest(encode([key, text]))):
                return text
        except (KeyError, TypeError, ValueError):
            pass
    text = create()
    save(path, {"text": text, "checksum": digest(encode([key, text]))})
    return text


def recognize(path, folder, job, config, options, report):
    parts = []
    frames = config["chunk_seconds"] * 16000
    report("decode")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        clip = Path(tmp) / "clip.wav"
        with audio_reader(path, Path(tmp), options.timeout) as reader:
            remaining = reader.getnframes()
            total = (remaining + frames - 1) // frames
            for index in range(1, total + 1):
                report("asr", index, total)
                count = min(remaining, frames)
                pcm = reader.readframes(count)
                if len(pcm) != count * 2:
                    raise PipelineError("truncated audio stream")
                remaining -= count

                def transcribe():
                    save_clip(clip, pcm)
                    return invoke(config.get("asr"), {
                        "task": "asr", "language": job["language"], "wav": str(clip),
                    }, options)

                part = checkpoint(folder, "asr", index, digest(pcm), transcribe)
                if part:
                    parts.append(part)
    if not parts:
        raise PipelineError("no speech detected")
    return "\n".join(parts)


def source_text(folder, job, config, options, report):
    # Bind a job ID to its declared inputs and settings, without storing raw paths.
    binding = folder / "input.json"
    spec = digest(encode([1, job, config["chunk_seconds"], config["chunk_chars"]]))
    if binding.exists():
        info = read(binding)
        if not isinstance(info, dict) or info.get("spec") != spec:
            raise PipelineError("job settings changed, choose a new id")
        field = info.get("selected")
        if field not in ("media", "transcript") or field not in job:
            raise PipelineError("invalid input record")
        path = options.base / job[field]
        if path.exists() and file_digest(path) != info.get("sha256"):
            raise PipelineError("input content changed, choose a new id")
    else:
        field = next((k for k in ("transcript", "media")
                      if k in job and (options.base / job[k]).is_file()), None)
        if not field:
            raise PipelineError("no readable local input")
        path = options.base / job[field]
        info = {"selected": field, "sha256": file_digest(path), "spec": spec}
        save(binding, info)

    source = folder / "source.txt"
    marker = folder / "source.json"
    if marker.exists():
        if not source.exists() or read(marker) != {"sha256": file_digest(source)}:
            raise PipelineError("saved source is missing or damaged, use a new id")
        return source.read_text(encoding="utf-8").strip()
    if not path.is_file():
        raise PipelineError("restore input to finish source transcript")
    text = (read_transcript(path) if field == "transcript"
            else recognize(path, folder, job, config, options, report))
    if file_digest(path) != info["sha256"]:
        raise PipelineError("input changed during processing")
    data = (text + "\n").encode("utf-8")
    commit(source, data)
    save(marker, {"sha256": digest(data)})
    return text


def process(job, config, options):
    folder = options.out / job["id"]
    folder.mkdir(parents=True, exist_ok=True)
    status = folder / "status.json"
    progress = {}

    def report(stage, part=0, total=0):
        progress.update(stage=stage, part=part, total=total)
        save(status, progress)

    with job_lock(folder):
        try:
            report("source")
            source = source_text(folder, job, config, options, report)
            target = job["target"]
            text = source
            if target != job["language"]:
                pieces = list(text_chunks(source, config["chunk_chars"]))
                translated = []
                for index, chunk in enumerate(pieces, 1):
                    report("translate", index, len(pieces))
                    request = {"task": "translate", "language": job["language"],
                               "target": target, "text": chunk}
                    translated.append(checkpoint(
                        folder, "translate", index, digest(encode(request)),
                        lambda: invoke(config.get("translate"), request, options),
                    ))
                text = "\n\n".join(translated)
            commit(folder / f"{target}.txt", (text + "\n").encode("utf-8"))
            report("complete")
        except (OSError, ValueError, PipelineError) as exc:
            reason = str(exc) if isinstance(exc, PipelineError) else "file or metadata error"
            save(status, dict(progress, error=reason))
            raise PipelineError(reason) from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--out", type=Path, default=Path("runs"))
    parser.add_argument("--attempts", type=int, default=3, help="attempts per adapter call")
    parser.add_argument("--timeout", type=float, default=300, help="seconds per subprocess")
    options = parser.parse_args()
    if not 1 <= options.attempts <= 10 or not math.isfinite(options.timeout) or options.timeout <= 0:
        parser.error("use 1–10 attempts and a positive finite timeout")
    options.base = options.manifest.resolve().parent
    options.out = options.out.resolve()
    try:
        config = read(options.manifest)
        validate(config)
    except (OSError, ValueError, PipelineError) as exc:
        print(str(exc) if isinstance(exc, PipelineError) else "cannot read manifest JSON", file=sys.stderr)
        return 2
    failed = 0
    for job in config["jobs"]:
        try:
            process(job, config, options)
            print(job["id"], "complete", flush=True)
        except (OSError, PipelineError) as exc:
            failed += 1
            print(job["id"], str(exc) if isinstance(exc, PipelineError) else "storage error",
                  file=sys.stderr, flush=True)
    print(f"{len(config['jobs']) - failed} complete, {failed} failed")
    return int(bool(failed))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("Interrupted. Run the same command to resume.", file=sys.stderr)
        sys.exit(130)
