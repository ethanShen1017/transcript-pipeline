# Transcript pipeline

Turn local voice notes, podcast episodes and exported YouTube captions or media into a source transcript and a translated text file. English is the default target. A failed translation can resume even if the original recording is no longer mounted.

This is an independent reference implementation of a resumable workflow. It contains synthetic examples, a Python standard-library runner and optional local model adapters. It does not log into services, resolve links, download videos or ship recordings or models.

[中文快速上手](README.zh-CN.md)

## Run the offline demo

Use Python 3.10+ in this directory. On Windows, substitute `py -3` for `python` if needed.

```sh
python examples/make_demo.py
python pipeline.py examples/jobs.json --out runs/demo
python pipeline.py examples/jobs.json --out runs/demo
python -m unittest discover -s tests -v
```

The generator creates two one-second tones. The example adapter counts upward zero crossings, maps each frequency to a Spanish phrase and looks up the English translation in a small dictionary. These fixtures exercise file handling and recovery without pretending to recognize speech. A podcast text file and a short WebVTT file exercise the direct text path. Both runs should finish with `3 complete, 0 failed`.

Open `runs/demo/voice-demo/source.txt` and `runs/demo/voice-demo/en.txt`. The latter contains “The rain stopped.” and “Open the window.” The second run uses saved checkpoints. The tests inject failed clips, a timeout, invalid output and damaged state. They also remove an input before retrying translation and check that a second writer cannot acquire the same job lock.

## Process your own material

Create a UTF-8 JSON file such as `batch.json` in the project directory. Only use files you have permission to process. **Treat manifests as executable code.** They name local programs and pass arguments directly, without a shell. Review the entire manifest and its adapters before running it. Use trusted local paths and a private, dedicated output directory.

```json
{
  "asr": ["{python}", "adapters/local.py", "models/speech"],
  "translate": ["{python}", "adapters/local.py"],
  "chunk_seconds": 60,
  "chunk_chars": 1200,
  "jobs": [
    {"id": "memo", "kind": "voice", "language": "es", "media": "memo.wav"},
    {"id": "episode", "kind": "podcast", "language": "fr", "transcript": "episode.txt", "media": "episode.mp3"},
    {"id": "lecture", "kind": "youtube", "language": "en", "target": "zh", "transcript": "lecture.vtt"}
  ]
}
```

```sh
python pipeline.py batch.json --out runs/local --timeout 300 --attempts 3
```

- **Paths** resolve from the manifest directory, including relative adapter filenames and model directories. The output path resolves from your current working directory. `{python}` expands to the current interpreter.
- **Inputs** accept UTF-8 TXT, SRT and WebVTT. If both paths exist, the transcript wins. If the transcript is missing on first use, the runner selects media. A malformed or blank supplied transcript fails explicitly. The initial choice stays bound to the job.
- **Media** accepts mono, 16-bit, 16 kHz PCM WAV directly. For other formats, install FFmpeg and put `ffmpeg` on PATH. Conversion creates an uncompressed temporary WAV. Allow about 115 MB per hour plus the current clip, source, translation and cache. Use ordinary local files, excluding playlists and URLs.
- **Languages** are lowercase two- or three-letter codes supported by your adapter. Set `target` equal to `language` to skip translation. A transcript-only job with matching languages needs no adapter.
- **IDs** use 1–64 lowercase ASCII letters, digits, underscores or hyphens, starting with a letter or digit. Windows device names are reserved. Every ID must be unique within the batch. The optional string `revision` can identify a model or prompt version.
- **Limits** are 1–600 seconds per clip and 1–20,000 characters per translation request. Defaults are 60 and 1,200. The timeout applies separately to each adapter invocation and FFmpeg conversion. Adapter retries cover timeouts, nonzero exits, malformed responses and empty text. Attempts include the initial call and range from 1 to 10, with delays of 1, 2, 4 and then 8 seconds. Missing executables and failed conversions require a corrected rerun.

### Optional local models

The demo and tests need no packages. For the example in `adapters/local.py`, provision `faster-whisper` for speech recognition and `argostranslate` for translation in your interpreter. Stage a complete local CTranslate2 Whisper model directory including the tokenizer, and install the required Argos language packages and sentence segmentation resources separately. Use a multilingual model for non-English speech. Check the models' terms before use. The adapter loads a CPU model for each clip or chunk, so startup can dominate runtime. The runner does not install packages or download weights. For strict offline operation, pre-provision the dependencies and restrict network access at the operating system level.

The optional models and FFmpeg are outside the offline test suite. Model quality, supported languages and dependency behavior depend on your local setup. The reference adapter rejects empty recognition results, including possible silence. A custom adapter may mark verified silent clips explicitly.

### Adapter contract

Each call receives one UTF-8 JSON object on standard input. The audio path is absolute and exists only during the call. Example requests are shown separately.

```json
{"task":"asr","language":"es","wav":"<temporary absolute WAV path>"}
```

```json
{"task":"translate","language":"es","target":"en","text":"Abre la ventana."}
```

Exit with code zero and write only one JSON object such as `{"text":"Open the window."}` to stdout. For verified silence only, the ASR adapter may return `{"silence":true}`. A fully silent recording fails. Diagnostics belong on stderr, which the runner discards to avoid echoing content. Use a nonzero exit to request a retry. Avoid side effects because a crash may repeat the last uncommitted call.

## Interruptions and storage

Rerun the same command with the same output directory. The runner validates the manifest before starting, processes jobs sequentially and continues after an individual failure. Exit codes are 0 for success, 1 for job failures, 2 for configuration errors and 130 for a keyboard interrupt.

| File under `runs/local/<id>/` | Purpose |
| --- | --- |
| `input.json` | Selected input type, input digest and job settings fingerprint |
| `asr/*.json` | Recognized text for each complete audio clip |
| `source.txt`, `source.json` | Full source and its checksum, saved before translation |
| `translate/*.json` | One checked response per translated chunk |
| `en.txt` or `<target>.txt` | Complete target text, assembled after all chunks succeed |
| `status.json` | Stage, current part, total and any sanitized failure reason |
| `job.lock` | Advisory lock held only while a worker is active |

Trust a job as finished when its latest status is `complete`. A previous output can remain after a later failed validation. The runner uses same-directory temporary files and atomic replacement. A forced exit may leave scratch audio or `.part` files. Clean these after all workers stop. Use a local filesystem that supports locks and atomic replacement.

A matching saved source skips decoding and ASR. If its original input is present, the runner rechecks the file digest. If the file is gone, the saved source must pass its own checksum. During incomplete recognition, restore the original media so the runner can rescan it and reuse verified clips. Invalid chunk checkpoints are recomputed. A modified source or a changed job requires a fresh ID or output directory. Use a fresh ID for changes to adapter logic, models or prompts too. The runner cannot detect those changes automatically.

The cache is plaintext, including potentially sensitive transcripts. Keep it out of version control, restrict access and remove the job folder when retention ends. Hashes detect accidental changes and do not provide authentication. No automatic expiration or encryption is included.

## Scope and tradeoffs

Fixed-duration cuts can split words. Text chunking uses character counts and favors paragraph and sentence boundaries. It does not count model tokens. Caption cleanup removes markup, timing lines and adjacent identical lines, which can suppress intentional repetition. There is no speaker diarization, timestamp reconstruction, live capture, feed discovery or online subtitle fetching. Text and adapter output are held in memory. Review results before quoting or publishing them.

## Related work

[Project directory and development notes](https://github.com/ethanShen1017/engineering-projects) · [MIT license](LICENSE)
