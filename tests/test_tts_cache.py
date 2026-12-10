"""Replaying a narration block does not synthesize the same audio twice.

WHY
===
Every press of a block's play button called the TTS backend, so replaying a
line, or a second player pressing play on the same block, paid for the same
audio again (Gemini quota; Kokoro CPU time). Clips are cached on disk, keyed
by a hash of (backend or model, voice, style, text), bounded in size, oldest
clips evicted first.

Fork note (pale-tithe): upstream v2.7.0 added a Gemini-only cache with the
API cache_key(voice, text) / cache_get(key). This fork keeps its own cache,
which predates it and also covers Kokoro: cache_get(model, voice, text),
_cache_put(...), bounded by CACHE_MAX_BYTES (DND_TTS_CACHE_MB at import).
These tests check the same promises against that API.

The network is replaced with a counting fake, so each test asserts how many
requests actually left the machine rather than what the cache claims.
"""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import pathlib
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = ROOT / "skills" / "dnd" / "display"


def _load(backend: str):
    """Import tts.py fresh with the given backend (BACKEND is read at import)."""
    with mock.patch.dict(os.environ, {"DND_TTS_BACKEND": backend}):
        spec = importlib.util.spec_from_file_location(f"tts_cache_{backend}", DISPLAY / "tts.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


class _FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class GeminiCacheTests(unittest.TestCase):
    tts = _load("gemini")

    def setUp(self):
        tts = self.tts
        self.td = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {
            "DND_TTS_KEY": "test-key", "DND_TTS_CACHE_DIR": self.td.name})
        self.env.start()
        self.bound = mock.patch.object(tts, "CACHE_MAX_BYTES", 1024 * 1024)
        self.bound.start()
        tts._cooldown.clear()
        self.calls = []

        def fake_urlopen(req, timeout=None):
            body = json.loads(req.data)
            text = body["contents"][0]["parts"][0]["text"]
            self.calls.append(text)
            pcm = (text * 50).encode("utf-8")
            payload = {"candidates": [{"content": {"parts": [
                {"inlineData": {"data": base64.b64encode(pcm).decode()}}]}}]}
            return _FakeResponse(json.dumps(payload).encode())

        self.net = mock.patch.object(tts.urllib.request, "urlopen", fake_urlopen)
        self.net.start()

    def tearDown(self):
        self.net.stop()
        self.bound.stop()
        self.env.stop()
        self.td.cleanup()

    def test_a_replay_makes_no_second_request(self):
        a = self.tts.synthesize_strict("The door creaks open.", "Kore")
        b = self.tts.synthesize_strict("The door creaks open.", "Kore")
        self.assertEqual(a, b)
        self.assertEqual(len(self.calls), 1)

    def test_a_different_voice_is_a_different_clip(self):
        self.tts.synthesize_strict("The door creaks open.", "Kore")
        self.tts.synthesize_strict("The door creaks open.", "Charon")
        self.assertEqual(len(self.calls), 2)

    def test_the_key_hashes_model_voice_and_text(self):
        model = self.tts.GEMINI_TTS_MODEL
        k = self.tts._cache_key(model, "Kore", "hello")
        self.assertNotEqual(k, self.tts._cache_key("other-model", "Kore", "hello"))
        self.assertNotEqual(k, self.tts._cache_key(model, "Charon", "hello"))
        self.assertNotIn("hello", k)
        self.assertEqual(len(k), 64)

    def test_the_cache_is_bounded(self):
        # ~30 KB a clip, so 40 clips overrun the 1 MB bound
        model = self.tts.GEMINI_TTS_MODEL
        for i in range(40):
            self.tts.synthesize_strict(f"Line {i} " + "x" * 600, "Kore")
            time.sleep(0.002)   # eviction orders by mtime; keep it increasing
        total = sum(f.stat().st_size for f in pathlib.Path(self.td.name).glob("*.pcm"))
        self.assertLessEqual(total, 1024 * 1024)
        # the most recent clip survived eviction, the oldest did not
        self.assertIsNotNone(self.tts.cache_get(model, "Kore", "Line 39 " + "x" * 600))
        self.assertIsNone(self.tts.cache_get(model, "Kore", "Line 0 " + "x" * 600))

    def test_zero_keeps_no_clips(self):
        with mock.patch.object(self.tts, "CACHE_MAX_BYTES", 0):
            self.tts.synthesize_strict("Again.", "Kore")
            self.tts.synthesize_strict("Again.", "Kore")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(list(pathlib.Path(self.td.name).glob("*.pcm")), [])

    def test_the_self_test_always_calls_the_api(self):
        self.tts.synthesize_strict("Check.", "Kore")
        self.tts.synthesize_strict("Check.", "Kore", use_cache=False)
        self.assertEqual(len(self.calls), 2)

    def test_a_failed_call_caches_nothing(self):
        def boom(req, timeout=None):
            raise self.tts.urllib.error.URLError("offline")
        with mock.patch.object(self.tts.urllib.request, "urlopen", boom):
            self.assertIsNone(self.tts.synthesize("Offline line.", "Kore"))
        self.assertEqual(list(pathlib.Path(self.td.name).glob("*.pcm")), [])


class KokoroCacheTests(unittest.TestCase):
    tts = _load("kokoro")

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"DND_TTS_CACHE_DIR": self.td.name})
        self.env.start()
        self.calls = []

        def fake_urlopen(req, timeout=None):
            body = json.loads(req.data)
            self.calls.append((body["voice"], body["text"]))
            return _FakeResponse((body["text"] * 50).encode("utf-8"))

        self.net = mock.patch.object(self.tts.urllib.request, "urlopen", fake_urlopen)
        self.net.start()

    def tearDown(self):
        self.net.stop()
        self.env.stop()
        self.td.cleanup()

    def test_a_replay_makes_no_second_request(self):
        voice = self.tts.KOKORO_DEFAULT_VOICE
        a = self.tts.synthesize_strict("The lamp gutters.", voice)
        b = self.tts.synthesize_strict("The lamp gutters.", voice)
        self.assertEqual(a, b)
        self.assertEqual(len(self.calls), 1)

    def test_kokoro_down_caches_nothing(self):
        def boom(req, timeout=None):
            raise self.tts.urllib.error.URLError("refused")
        with mock.patch.object(self.tts.urllib.request, "urlopen", boom):
            with self.assertRaises(self.tts.TtsError) as cm:
                self.tts.synthesize_strict("Nobody home.", self.tts.KOKORO_DEFAULT_VOICE)
        self.assertEqual(cm.exception.kind, "down")
        self.assertEqual(list(pathlib.Path(self.td.name).glob("*.pcm")), [])


if __name__ == "__main__":
    unittest.main()
