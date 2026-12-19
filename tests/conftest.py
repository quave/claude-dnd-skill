"""Suite-wide setup for this fork.

Upstream's TTS tests import `tts.py` (and the display app) without choosing a
backend, and expect Gemini. This fork's default backend is Kokoro
(`DND_TTS_BACKEND`, read when `tts.py` is imported), so the suite selects
Gemini unless the caller chose one; upstream's test files then run unmodified.
The fork's own backends, and its Kokoro default, are covered by
`tests/test_tts_fork_backends.py`, which loads `tts.py` with an explicit
environment.
"""
import os

os.environ.setdefault("DND_TTS_BACKEND", "gemini")
