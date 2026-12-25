"""Integration checks use only generated inputs, temporary folders and local subprocesses."""

from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from examples.make_demo import generate
from media_io import read_transcript, text_chunks
from pipeline import job_lock


PROBE = """
import json, pathlib, sys, time
import demo_adapter

request = json.loads(sys.stdin.buffer.read())
value = demo_adapter.run(request)
key = request['task'] + '-' + ('2' if value.startswith(('Abre', 'Open')) else '1')
with open('calls', 'a', encoding='utf-8') as log:
    print(key, file=log)
switch = pathlib.Path(key)
if switch.exists():
    action = switch.read_text()
    if action == 'once':
        switch.unlink()
    if action == 'sleep':
        time.sleep(20)
    if action == 'invalid':
        print('{"text":"  "}')
        sys.exit(0)
    print('private error details', file=sys.stderr)
    sys.exit(3)
print(json.dumps({'text': value}))
"""


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for item in ("jobs.json", "demo_adapter.py", "episode.txt", "video.vtt"):
            shutil.copy(ROOT / "examples" / item, self.base)
        generate(self.base)
        (self.base / "probe.py").write_text(PROBE, encoding="utf-8")
        self.manifest = self.base / "jobs.json"
        self.config = json.loads(self.manifest.read_bytes())
        self.config["jobs"] = self.config["jobs"][:1]
        self.config["asr"] = self.config["translate"] = ["{python}", "probe.py"]
        self.folder = self.base / "runs" / "voice-demo"

    def run_batch(self, expected=0, attempts=1, timeout=10):
        self.manifest.write_text(json.dumps(self.config), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "pipeline.py"), str(self.manifest),
             "--attempts", str(attempts), "--timeout", str(timeout)],
            capture_output=True, cwd=self.base, timeout=40,
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        self.assertNotIn(b"private error details", result.stderr)
        return result.stderr

    def calls(self):
        return (self.base / "calls").read_text(encoding="utf-8").splitlines()

    def test_examples_and_repeat(self):
        self.config = json.loads(self.manifest.read_bytes())
        self.run_batch()
        self.config.pop("translate")
        self.config.pop("asr")
        self.run_batch()
        for job, phrase in zip(self.config["jobs"], ("Open the window.", "droplets", "sky is clear")):
            folder = self.base / "runs" / job["id"]
            self.assertIn(phrase, (folder / "en.txt").read_text(encoding="utf-8"))
            self.assertEqual(json.loads((folder / "status.json").read_bytes())["stage"], "complete")

    def test_middle_failure_keeps_earlier_clips_and_continues_batch(self):
        self.config["jobs"].append({"id": "other", "language": "es", "target": "es",
                                    "kind": "podcast", "transcript": "episode.txt"})
        switch = self.base / "asr-2"
        switch.write_text("fail")
        self.run_batch(1)
        self.assertFalse((self.folder / "source.txt").exists())
        self.assertTrue((self.base / "runs/other/es.txt").exists())
        switch.unlink()
        self.run_batch()
        self.assertEqual(self.calls(), ["asr-1", "asr-2", "asr-2", "translate-1", "translate-2"])

    def test_translation_failure_reuses_verified_source_and_previous_translation(self):
        switch = self.base / "translate-2"
        switch.write_text("invalid")
        self.run_batch(1)
        self.assertTrue((self.folder / "source.txt").exists())
        self.assertFalse((self.folder / "en.txt").exists())
        switch.unlink()
        (self.base / "tones.wav").unlink()
        self.run_batch()
        self.assertEqual(self.calls(), ["asr-1", "asr-2", "translate-1", "translate-2", "translate-2"])

    def test_automatic_retry(self):
        (self.base / "asr-1").write_text("once")
        self.run_batch(attempts=2)
        self.assertEqual(self.calls().count("asr-1"), 2)

    def test_timeout(self):
        (self.base / "asr-1").write_text("sleep")
        self.assertIn(b"timed out", self.run_batch(1, timeout=0.5))
        self.assertFalse((self.folder / "source.txt").exists())

    def test_prefer_existing_transcript_and_detect_changes(self):
        self.config["jobs"][0]["transcript"] = "episode.txt"
        self.config["jobs"][0]["target"] = "es"
        self.run_batch()
        self.assertFalse((self.base / "calls").exists())
        (self.base / "episode.txt").write_text("changed")
        self.assertIn(b"input content changed", self.run_batch(1))

    def test_corrupt_source_is_rejected(self):
        self.run_batch()
        (self.folder / "source.txt").write_text("changed")
        self.assertIn(b"damaged", self.run_batch(1))

    def test_repair_damaged_translation_checkpoint(self):
        self.run_batch()
        (self.folder / "translate/000001.json").write_text("{")
        self.run_batch()
        self.assertEqual(self.calls(), ["asr-1", "asr-2", "translate-1", "translate-2", "translate-1"])

    def test_duplicate_or_traversal_rejected_before_execution(self):
        job = self.config["jobs"][0]
        self.config["jobs"].append(job)
        self.run_batch(2)
        self.config["jobs"] = [dict(job, id="../outside")]
        self.run_batch(2)
        self.assertFalse(self.folder.exists())

    def test_concurrent_runner_cannot_write_same_job(self):
        self.folder.mkdir(parents=True)
        with job_lock(self.folder):
            self.assertIn(b"locked", self.run_batch(1))
        self.run_batch()

    def test_subtitle_cleanup_and_chunk_bound(self):
        path = self.base / "input.srt"
        path.write_text("1\n00:00:00,000 --> 00:00:02,000\n<i>Rain &amp; sun</i>\n\n"
                        "2\n00:00:02,000 --> 00:00:03,000\nRain &amp; sun\nSky", encoding="utf-8")
        self.assertEqual(read_transcript(path), "Rain & sun\nSky")
        samples = list(text_chunks("a" * 11, 4))
        self.assertEqual(samples, ["aaaa", "aaaa", "aaa"])


if __name__ == "__main__":
    unittest.main()
