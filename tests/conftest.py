"""Suite-wide setup for this fork.

The backend. Upstream's TTS tests import `tts.py` (and the display app)
without choosing a backend, and expect Gemini. This fork's default backend is
Kokoro (`DND_TTS_BACKEND`, read when `tts.py` is imported), so the suite
selects Gemini, whatever the shell exports: upstream's test files then run
unmodified. The fork's own backends, and its Kokoro default, are covered by
`tests/test_tts_fork_backends.py`, which loads `tts.py` with an explicit
environment of its own.

The clip cache. Its default folder is `~/.cache/claude-dnd/tts`, which a live
table on this machine uses too. The suite gets a temporary folder, so no test
can add to that cache or evict from it; a test that sets `DND_TTS_CACHE_DIR`
itself still has its own.
"""
import atexit
import os
import shutil
import tempfile

os.environ["DND_TTS_BACKEND"] = "gemini"

_cache = tempfile.mkdtemp(prefix="dnd-tts-cache-test-")
atexit.register(shutil.rmtree, _cache, ignore_errors=True)
os.environ["DND_TTS_CACHE_DIR"] = _cache
