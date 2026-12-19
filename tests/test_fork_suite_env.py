"""The test suite's own environment (tests/conftest.py).

WHY
===
Two things a developer's shell or home folder must not decide:

  * the TTS backend. Upstream's tests expect Gemini and choose no backend;
    this fork's default is Kokoro, and a shell that exports
    `DND_TTS_BACKEND=kokoro` (as the live table's does) would fail them;
  * the clip cache. Its default is `~/.cache/claude-dnd/tts`, the live
    table's own cache: a test that writes a clip there, or sets a small
    `DND_TTS_CACHE_MB`, would evict clips the table paid for.
"""
from __future__ import annotations

import importlib.util
import os
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class SuiteEnvironmentTests(unittest.TestCase):
    def test_the_suite_runs_on_gemini_whatever_the_shell_exports(self):
        self.assertEqual(os.environ.get("DND_TTS_BACKEND"), "gemini")

    def test_the_suite_has_a_clip_cache_of_its_own(self):
        raw = os.environ.get("DND_TTS_CACHE_DIR", "")
        self.assertTrue(raw, "DND_TTS_CACHE_DIR is not set for the suite")
        cache = pathlib.Path(raw).resolve()
        self.assertTrue(cache.is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve()), cache)
        real = (pathlib.Path.home() / ".cache" / "claude-dnd" / "tts").resolve()
        self.assertNotEqual(cache, real)
        spec = importlib.util.spec_from_file_location("tts_suite_env", ROOT / "skills" / "dnd" / "display" / "tts.py")
        tts = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tts)
        self.assertEqual(tts.cache_dir().resolve(), cache)


if __name__ == "__main__":
    unittest.main()
