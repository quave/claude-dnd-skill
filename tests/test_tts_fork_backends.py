"""The fork's extra narrator voices: a local Kokoro server and AssemblyAI.

WHY
===
Upstream's `tts.py` speaks through Gemini only. This fork adds two backends,
chosen with `DND_TTS_BACKEND` (`kokoro`, the fork's default, `assemblyai`, or
`gemini`), on top of upstream's file. Upstream's own TTS tests run unmodified
on the Gemini path (`tests/conftest.py` selects it for the suite); this file
pins what a table running on Kokoro or AssemblyAI relies on, so that a later
upstream merge cannot change it unnoticed:

  * which backend is chosen, and each backend's voices and default voice;
  * the request each backend sends, and the audio it gives back;
  * the `## Pronunciation` table of `world.md`: IPA markup for Kokoro, the
    `Say` respelling for AssemblyAI, nothing for Gemini;
  * AssemblyAI's key (never outside the `Authorization` header), its count of
    billed characters and the daily cap;
  * the clip cache (upstream's, shared by all three backends);
  * what `/tts` answers, with `X-TTS-Reason`, for each failure.

No test reaches a TTS service: the network is the one boundary that is faked
(`urlopen` for Kokoro and Gemini, the HTTPS transport for AssemblyAI, so
urllib's own redirect and error handling still run).
"""
from __future__ import annotations

import base64
import contextlib
import email.message
import importlib.util
import io
import json
import os
import pathlib
import shutil
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import urllib.response
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = ROOT / "skills" / "dnd" / "display"
SCRIPTS = ROOT / "skills" / "dnd" / "scripts"

PCM = struct.pack("<8h", 0, 120, -340, 900, -2000, 4100, -8000, 16000)
AAI_KEY = "aai-test-key-not-a-real-one-0123456789"

_BACKEND_ENV = ("DND_TTS_BACKEND", "DND_KOKORO_URL", "DND_KOKORO_PORT", "DND_ASSEMBLYAI_URL",
                "DND_ASSEMBLYAI_VOICE", "DND_ASSEMBLYAI_DAILY_CHARS", "ASSEMBLYAI_API_KEY",
                "DND_TTS_KEY", "GEMINI_API_KEY", "DND_TTS_CACHE_DIR", "DND_TTS_CACHE_MB")
_seq = 0


def _load(backend=None, home=None, **env):
    """Import tts.py afresh: the backend and the key files are fixed at import."""
    global _seq
    _seq += 1
    clean = {k: v for k, v in os.environ.items() if k not in _BACKEND_ENV}
    if backend is not None:
        clean["DND_TTS_BACKEND"] = backend
    if home is not None:
        clean["HOME"] = clean["USERPROFILE"] = str(home)
    clean.update(env)
    with mock.patch.dict(os.environ, clean, clear=True):
        spec = importlib.util.spec_from_file_location(f"tts_fork_{_seq}", DISPLAY / "tts.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


class _FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _reply(body: bytes, code: int = 200, msg: str = "OK", **headers):
    """An HTTPS reply as the transport hands it to urllib."""
    hdrs = email.message.Message()
    for k, v in headers.items():
        hdrs[k.replace("_", "-")] = v
    resp = urllib.response.addinfourl(io.BytesIO(body), hdrs, "", code)
    resp.msg = msg
    return resp


def _world(folder, rows: str) -> pathlib.Path:
    p = pathlib.Path(folder) / "world.md"
    p.write_bytes(("# World\n\n## Pronunciation\n\n| Name | IPA | Say |\n|---|---|---|\n"
                   + rows + "\n## Places\n\n| Mira | /x/ | Wrong |\n").encode("utf-8"))
    return p


class _Scratch(unittest.TestCase):
    """A temp folder with the clip cache in it, and a clean backend environment."""

    backend = None
    extra_env: dict = {}

    def setUp(self):
        self.td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.td.cleanup)
        self.dir = pathlib.Path(self.td.name)
        self.cache = self.dir / "cache"
        env = {k: v for k, v in os.environ.items() if k not in _BACKEND_ENV}
        env.update({"DND_TTS_CACHE_DIR": str(self.cache), "HOME": str(self.dir),
                    "USERPROFILE": str(self.dir)})
        env.update(self.extra_env)
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.tts = _load(self.backend, home=self.dir, **self.extra_env)

    def clips(self):
        return sorted(self.cache.glob("*.pcm"))


# ── Which backend, which voices ─────────────────────────────────────────────

class BackendSelectionTests(unittest.TestCase):
    def test_kokoro_is_the_default(self):
        self.assertEqual(_load().BACKEND, "kokoro")
        self.assertEqual(_load("").BACKEND, "kokoro")

    def test_the_switch_selects_each_backend(self):
        for name in ("kokoro", "assemblyai", "gemini"):
            self.assertEqual(_load(name).BACKEND, name)
        self.assertEqual(_load("  Gemini ").BACKEND, "gemini")

    def test_an_unknown_backend_falls_back_to_kokoro(self):
        self.assertEqual(_load("espeak").BACKEND, "kokoro")


class VoiceListTests(unittest.TestCase):
    def _check(self, tts, female, male, default):
        self.assertEqual(list(tts.VOICES_FEMALE), female)
        self.assertEqual(list(tts.VOICES_MALE), male)
        self.assertEqual(tts.DEFAULT_VOICE, default)
        self.assertEqual(tts.VALID_VOICES, frozenset(female + male))

    def test_kokoro_voices(self):
        self._check(_load("kokoro"),
                    ["af_kore", "af_heart", "af_bella", "bf_emma", "bf_isabella"],
                    ["am_fenrir", "am_michael", "bm_george", "bm_fable"], "af_kore")

    def test_assemblyai_voices(self):
        self._check(_load("assemblyai"),
                    ["aai-charlotte", "aai-darla", "aai-selena", "aai-nancy"],
                    ["aai-irwin", "aai-montgomery", "aai-hoyt", "aai-gregorio"], "aai-charlotte")

    def test_gemini_voices_are_upstreams(self):
        self._check(_load("gemini"),
                    ["Aoede", "Gacrux", "Kore", "Vindemiatrix", "Zephyr"],
                    ["Charon", "Enceladus", "Fenrir", "Umbriel"], "Enceladus")

    def test_the_assemblyai_default_voice_can_be_chosen(self):
        self.assertEqual(_load("assemblyai", DND_ASSEMBLYAI_VOICE="AAI-Hoyt").DEFAULT_VOICE, "aai-hoyt")
        self.assertEqual(_load("assemblyai", DND_ASSEMBLYAI_VOICE="nobody").DEFAULT_VOICE, "aai-charlotte")
        self.assertEqual(_load("kokoro", DND_ASSEMBLYAI_VOICE="aai-hoyt").DEFAULT_VOICE, "af_kore")


# ── Kokoro ──────────────────────────────────────────────────────────────────

class KokoroTests(_Scratch):
    backend = "kokoro"

    def setUp(self):
        super().setUp()
        self.sent = []

        def fake_urlopen(req, timeout=None):
            self.sent.append(req)
            return _FakeResponse(PCM)

        net = mock.patch.object(self.tts.urllib.request, "urlopen", fake_urlopen)
        net.start()
        self.addCleanup(net.stop)

    def _body(self, i=-1):
        return json.loads(self.sent[i].data)

    def test_a_line_goes_to_the_local_server_and_comes_back_as_its_audio(self):
        pcm, model, cached = self.tts.synthesize_info("The lamp gutters.", "bm_george")
        self.assertEqual((pcm, model, cached), (PCM, "kokoro", False))
        self.assertEqual(self.sent[0].full_url, "http://127.0.0.1:8765/synth")
        self.assertEqual(self.sent[0].get_method(), "POST")
        self.assertEqual(self._body(), {"text": "The lamp gutters.", "voice": "bm_george"})
        self.assertEqual(self.tts.synthesize_strict("Another line."), PCM)
        self.assertEqual(self.tts.synthesize("A third line."), PCM)

    def test_the_server_address_can_be_moved(self):
        self.assertEqual(_load("kokoro", DND_KOKORO_URL="http://10.0.0.7:9000/").KOKORO_URL,
                         "http://10.0.0.7:9000")
        self.assertEqual(_load("kokoro", DND_KOKORO_PORT="8799").KOKORO_URL, "http://127.0.0.1:8799")

    def test_no_key_is_needed(self):
        self.assertFalse(self.tts.key_missing())
        self.assertIn("kokoro", self.tts.key_source())
        self.assertEqual(self.tts.status(), {"backend": "kokoro"})

    def test_an_unknown_voice_becomes_the_default(self):
        self.tts.synthesize_strict("The lamp gutters.", "Enceladus")
        self.assertEqual(self._body()["voice"], "af_kore")

    def test_a_long_line_is_cut_to_the_limit(self):
        self.tts.synthesize_strict("x" * 5000)
        self.assertEqual(len(self._body()["text"]), self.tts.MAX_TEXT_CHARS)

    def test_names_get_their_ipa_from_the_pronunciation_table(self):
        world = _world(self.dir, "| Mira | /ˈmiːrə/ | MEE-ruh |\n| Mira Vale | veɪl | |\n| Aldric | | AWL-drik |\n")
        self.tts.synthesize_info("Mira Vale greets Mira, Aldric and Mirabel.", pron_file=world)
        self.assertEqual(self._body()["text"],
                         "[Mira Vale](/veɪl/) greets [Mira](/ˈmiːrə/), Aldric and Mirabel.")

    def test_no_table_leaves_the_text_alone(self):
        self.tts.synthesize_info("Mira waits.", pron_file=self.dir / "missing.md")
        self.tts.synthesize_info("Mira waits again.", pron_file=None)
        self.assertEqual([self._body(0)["text"], self._body(1)["text"]],
                         ["Mira waits.", "Mira waits again."])

    def test_a_replay_makes_no_second_request(self):
        first = self.tts.synthesize_info("The lamp gutters.")
        again = self.tts.synthesize_info("The lamp gutters.")
        self.assertEqual((first[2], again[2]), (False, True))
        self.assertEqual(again[0], PCM)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual([p.read_bytes() for p in self.clips()], [PCM])

    def test_another_voice_is_another_clip(self):
        self.tts.synthesize_strict("The lamp gutters.", "af_kore")
        self.tts.synthesize_strict("The lamp gutters.", "bm_george")
        self.assertEqual(len(self.sent), 2)

    def test_editing_the_pronunciation_makes_a_new_clip(self):
        world = _world(self.dir, "| Mira | ˈmiːrə | |\n")
        self.tts.synthesize_info("Mira waits.", pron_file=world)
        world2 = _world(self.dir / "cache", "| Mira | ˈmaɪrə | |\n")
        self.tts.synthesize_info("Mira waits.", pron_file=world2)
        self.assertEqual(len(self.sent), 2)
        self.tts.synthesize_info("Mira waits.", pron_file=world)
        self.assertEqual(len(self.sent), 2)

    def test_use_cache_false_always_calls_the_server(self):
        self.tts.synthesize_strict("Check.")
        self.tts.synthesize_strict("Check.", use_cache=False)
        self.assertEqual(len(self.sent), 2)

    def test_the_cache_can_be_turned_off(self):
        with mock.patch.dict(os.environ, {"DND_TTS_CACHE_MB": "0"}):
            self.tts.synthesize_strict("Again.")
            self.tts.synthesize_strict("Again.")
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.clips(), [])

    def test_a_server_that_is_down_is_told_apart(self):
        def refused(req, timeout=None):
            raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        with mock.patch.object(self.tts.urllib.request, "urlopen", refused):
            with self.assertRaises(self.tts.TtsError) as cm:
                self.tts.synthesize_strict("Nobody home.")
            self.assertIsNone(self.tts.synthesize("Nobody home."))
        self.assertEqual(cm.exception.kind, "down")
        self.assertEqual(self.clips(), [])

    def test_a_server_error_is_an_error_not_down(self):
        def broken(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 500, "Internal", email.message.Message(), io.BytesIO(b""))
        with mock.patch.object(self.tts.urllib.request, "urlopen", broken):
            with self.assertRaises(self.tts.TtsError) as cm:
                self.tts.synthesize_strict("Broken.")
        self.assertEqual(cm.exception.kind, "error")
        self.assertIn("500", str(cm.exception))

    def test_empty_audio_is_an_error(self):
        with mock.patch.object(self.tts.urllib.request, "urlopen",
                               lambda req, timeout=None: _FakeResponse(b"")):
            with self.assertRaises(self.tts.TtsError):
                self.tts.synthesize_strict("Silence.")
        self.assertEqual(self.clips(), [])


# ── AssemblyAI ──────────────────────────────────────────────────────────────

class _AssemblyAI(_Scratch):
    backend = "assemblyai"
    extra_env = {"ASSEMBLYAI_API_KEY": AAI_KEY}

    def setUp(self):
        super().setUp()
        self.sent = []
        self.answer = lambda req: _reply(PCM, Content_Type="audio/pcm;rate=24000",
                                         X_TTS_Billed_Characters="7")

        def fake_https_open(handler, req):
            self.sent.append(req)
            return self.answer(req)

        net = mock.patch.object(urllib.request.HTTPSHandler, "https_open", fake_https_open)
        net.start()
        self.addCleanup(net.stop)

    def _body(self, i=-1):
        return json.loads(self.sent[i].data)

    def _fails(self, text="The door creaks open."):
        with self.assertRaises(self.tts.TtsError) as cm:
            self.tts.synthesize_info(text)
        self.assertNotIn(AAI_KEY, str(cm.exception))
        self.assertNotIn(AAI_KEY, cm.exception.reason)
        return cm.exception


class AssemblyAITests(_AssemblyAI):
    def test_a_line_is_one_post_with_the_key_in_the_authorization_header(self):
        pcm, model, cached = self.tts.synthesize_info("The door creaks open.", "aai-irwin")
        self.assertEqual((pcm, model, cached), (PCM, "assemblyai", False))
        req = self.sent[0]
        self.assertEqual(req.full_url, "https://tts.us.assemblyai.com/v1/speech")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Authorization"), AAI_KEY)
        self.assertNotIn(AAI_KEY, req.full_url)
        self.assertNotIn(AAI_KEY, req.data.decode("utf-8"))
        self.assertEqual(self._body(), {
            "text": "The door creaks open.", "voice_id": "aai-irwin", "language": "english",
            "model_id": "assemblyai-tts-1-1", "container": "raw", "sample_rate": 24000,
            "encoding": "pcm_s16le", "stream": False})

    def test_the_address_can_be_moved(self):
        for raw in ("https://tts.eu.example", "https://tts.eu.example/", "https://tts.eu.example/v1/speech"):
            self.assertEqual(_load("assemblyai", DND_ASSEMBLYAI_URL=raw).ASSEMBLYAI_URL,
                             "https://tts.eu.example")

    def test_a_wav_answer_is_unwrapped(self):
        fmt = struct.pack("<HHIIHH", 1, 1, 24000, 48000, 2, 16)
        wav = (b"RIFF" + struct.pack("<I", 36 + len(PCM)) + b"WAVE" + b"fmt " + struct.pack("<I", 16)
               + fmt + b"data" + struct.pack("<I", len(PCM)) + PCM)
        self.answer = lambda req: _reply(wav, Content_Type="audio/wav")
        self.assertEqual(self.tts.synthesize_strict("The door creaks open."), PCM)

    def test_an_answer_that_is_not_audio_is_refused(self):
        self.answer = lambda req: _reply(b'{"ok": true}', Content_Type="application/json")
        e = self._fails()
        self.assertEqual((e.reason, e.status), ("assemblyai error", 502))
        self.assertEqual(self.clips(), [])

    def test_names_are_respelled_from_the_say_column_not_the_ipa(self):
        world = _world(self.dir, "| Mira | /ˈmiːrə/ | MEE-ruh |\n| Aldric | ˈɔːldrɪk | |\n")
        self.tts.synthesize_info("Mira greets Aldric and Mirabel.", pron_file=world)
        self.assertEqual(self._body()["text"], "MEE-ruh greets Aldric and Mirabel.")

    def test_a_replay_makes_no_second_request_and_is_not_billed(self):
        self.tts.synthesize_info("The door creaks open.")
        again = self.tts.synthesize_info("The door creaks open.")
        self.assertEqual((again[0], again[2]), (PCM, True))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.tts.usage_today(), 7)

    def test_a_new_respelling_makes_a_new_clip(self):
        self.tts.synthesize_info("Mira waits.", pron_file=_world(self.dir, "| Mira | | MEE-ruh |\n"))
        self.tts.synthesize_info("Mira waits.", pron_file=_world(self.dir / "cache", "| Mira | | MY-ruh |\n"))
        self.assertEqual(len(self.sent), 2)

    def test_the_key_file_is_read_when_the_variable_is_unset(self):
        keyfile = self.dir / ".config" / "claude-dnd" / "assemblyai.key"
        keyfile.parent.mkdir(parents=True)
        keyfile.write_bytes(b"  file-key-0123456789\n")
        with mock.patch.dict(os.environ):
            del os.environ["ASSEMBLYAI_API_KEY"]
            self.assertEqual(self.tts.ASSEMBLYAI_KEY_FILE, keyfile)
            self.assertEqual(self.tts.key_source(), "assemblyai: file")
            self.assertFalse(self.tts.key_missing())
            self.tts.synthesize_info("From the file.")
        self.assertEqual(self.sent[0].get_header("Authorization"), "file-key-0123456789")
        self.assertEqual(self.tts.key_source(), "assemblyai: env")

    def test_without_a_key_nothing_is_sent(self):
        with mock.patch.dict(os.environ):
            del os.environ["ASSEMBLYAI_API_KEY"]
            self.assertTrue(self.tts.key_missing())
            self.assertEqual(self.tts.key_source(), "assemblyai: unset")
            e = self._fails()
        self.assertEqual((e.reason, e.status), ("assemblyai key missing", 503))
        self.assertEqual(self.sent, [])

    def test_a_malformed_key_is_never_sent(self):
        with mock.patch.dict(os.environ, {"ASSEMBLYAI_API_KEY": "two words"}):
            e = self._fails()
        self.assertEqual((e.reason, e.status), ("assemblyai key rejected", 503))
        self.assertEqual(self.sent, [])

    def test_a_redirect_is_not_followed_with_the_key(self):
        self.answer = lambda req: _reply(b"", 302, "Found", Location="https://elsewhere.example/x")
        e = self._fails()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual((e.reason, e.status), ("assemblyai error 302", 502))


class AssemblyAIUsageTests(_AssemblyAI):
    def test_billed_characters_are_counted_for_the_day(self):
        self.assertEqual(self.tts.usage_today(), 0)
        self.tts.synthesize_info("One.")
        self.tts.synthesize_info("Two.")
        self.assertEqual(self.tts.usage_today(), 14)
        self.assertEqual(json.loads((self.dir / "tts-usage.json").read_text(encoding="utf-8")),
                         {self.tts._today(): {"assemblyai": 14}})

    def test_without_the_billing_header_the_sent_text_is_counted(self):
        self.answer = lambda req: _reply(PCM, Content_Type="audio/pcm")
        self.tts.synthesize_info("Twelve chars")
        self.assertEqual(self.tts.usage_today(), 12)

    def test_a_failed_call_is_not_counted(self):
        self.answer = lambda req: _reply(b"{}", 500, "Server Error")
        self._fails()
        self.assertEqual(self.tts.usage_today(), 0)

    def test_the_daily_cap_stops_the_call_before_it_is_made(self):
        with mock.patch.dict(os.environ, {"DND_ASSEMBLYAI_DAILY_CHARS": "20"}):
            self.tts.synthesize_info("First.")           # billed 7
            e = self._fails("x" * 14)                    # 7 + 14 > 20
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(e.kind, "quota")
        self.assertEqual((e.reason, e.status),
                         ("assemblyai daily cap reached (7 of 20 characters)", 429))
        self.assertTrue(1 <= e.retry_after <= 86400)

    def test_a_cached_clip_plays_past_the_cap(self):
        self.tts.synthesize_info("First.")
        with mock.patch.dict(os.environ, {"DND_ASSEMBLYAI_DAILY_CHARS": "1"}):
            self.assertEqual(self.tts.synthesize_info("First.")[2], True)

    def test_the_cap_defaults_to_sixty_thousand_and_zero_turns_it_off(self):
        self.assertEqual(self.tts.daily_cap(), 60000)
        with mock.patch.dict(os.environ, {"DND_ASSEMBLYAI_DAILY_CHARS": "0"}):
            self.assertEqual(self.tts.daily_cap(), 0)
            (self.dir / "tts-usage.json").write_text(
                json.dumps({self.tts._today(): {"assemblyai": 10 ** 9}}), encoding="utf-8")
            self.tts.synthesize_info("Still speaks.")
        with mock.patch.dict(os.environ, {"DND_ASSEMBLYAI_DAILY_CHARS": "lots"}):
            self.assertEqual(self.tts.daily_cap(), 60000)

    def test_a_corrupt_usage_file_counts_as_zero(self):
        (self.dir / "tts-usage.json").write_bytes(b"\xff not json")
        self.assertEqual(self.tts.usage_today(), 0)
        self.tts.synthesize_info("One.")
        self.assertEqual(self.tts.usage_today(), 7)

    def test_status_reports_the_key_source_and_the_day_never_the_key(self):
        self.tts.synthesize_info("One.")
        st = self.tts.status()
        self.assertEqual(st, {"backend": "assemblyai", "key": "env", "chars_today": 7, "daily_cap": 60000})
        self.assertNotIn(AAI_KEY, json.dumps(st))


class AssemblyAIFailureTests(_AssemblyAI):
    def _http(self, code, body=b"{}", **headers):
        self.answer = lambda req: _reply(body, code, "Error", **headers)
        return self._fails()

    def test_a_rejected_key(self):
        for code in (401, 403):
            e = self._http(code)
            self.assertEqual((e.reason, e.status, e.kind), ("assemblyai key rejected", 503, "error"))

    def test_an_account_out_of_funds(self):
        e = self._http(402)
        self.assertEqual((e.reason, e.status, e.kind), ("assemblyai quota", 429, "quota"))

    def test_a_rate_limit_carries_the_wait(self):
        e = self._http(429, Retry_After="17")
        self.assertEqual((e.reason, e.status, e.kind, e.retry_after),
                         ("assemblyai rate limit", 429, "quota", 17))
        self.assertEqual(self._http(429).retry_after, 60)

    def test_another_error_names_its_status_and_code_but_not_the_body(self):
        e = self._http(500, json.dumps({"code": "internal_error", "message": "secret detail"}).encode())
        self.assertEqual((e.reason, e.status, e.kind), ("assemblyai error 500", 502, "error"))
        self.assertIn("internal_error", str(e))
        self.assertNotIn("secret detail", str(e))

    def test_an_unreachable_service(self):
        def refused(req):
            raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        self.answer = refused
        e = self._fails()
        self.assertEqual((e.reason, e.status, e.kind), ("assemblyai unreachable", 503, "down"))
        self.assertEqual(self.clips(), [])


# ── Gemini: upstream's path, with none of the fork's text rewriting ─────────

class GeminiTests(_Scratch):
    backend = "gemini"
    extra_env = {"DND_TTS_KEY": "test-key"}

    def setUp(self):
        super().setUp()
        self.sent = []

        def fake_urlopen(req, timeout=None):
            self.sent.append(req)
            payload = {"candidates": [{"content": {"parts": [
                {"inlineData": {"data": base64.b64encode(PCM).decode()}}]}}]}
            return _FakeResponse(json.dumps(payload).encode())

        net = mock.patch.object(self.tts.urllib.request, "urlopen", fake_urlopen)
        net.start()
        self.addCleanup(net.stop)

    def _texts(self):
        return [json.loads(r.data)["contents"][0]["parts"][0]["text"] for r in self.sent]

    def test_the_pronunciation_table_is_not_applied(self):
        world = _world(self.dir, "| Mira | /ˈmiːrə/ | MEE-ruh |\n")
        pcm, model, cached = self.tts.synthesize_info("Mira waits.", "Kore", pron_file=world)
        self.assertEqual((pcm, cached), (PCM, False))
        self.assertEqual(model, self.tts.GEMINI_TTS_MODEL)
        self.assertEqual(self._texts(), ["Mira waits."])

    def test_one_model_and_only_the_line_itself_is_sent(self):
        self.tts.synthesize_strict("The door creaks open.", "Kore")
        self.assertEqual(self._texts(), ["The door creaks open."])
        self.assertEqual(self.sent[0].full_url, self.tts.GEMINI_TTS_URL)
        self.assertIn(self.tts.GEMINI_TTS_MODEL, self.tts.GEMINI_TTS_URL)
        for gone in ("GEMINI_TTS_MODELS", "STYLE_PROMPT", "style_for"):
            self.assertFalse(hasattr(self.tts, gone), gone)

    def test_a_quota_error_is_not_retried_on_another_model(self):
        def quota(req, timeout=None):
            self.sent.append(req)
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many", email.message.Message(),
                                         io.BytesIO(b'{"error": {"status": "RESOURCE_EXHAUSTED"}}'))
        with mock.patch.object(self.tts.urllib.request, "urlopen", quota):
            with self.assertRaises(self.tts.TtsError):
                self.tts.synthesize_info("The door creaks open.", "Kore")
        self.assertEqual(len(self.sent), 1)

    def test_a_replay_is_reported_as_cached(self):
        self.tts.synthesize_info("The door creaks open.", "Kore")
        again = self.tts.synthesize_info("The door creaks open.", "Kore")
        self.assertEqual((again[0], again[2]), (PCM, True))
        self.assertEqual(len(self.sent), 1)

    def test_a_key_echoed_in_an_error_body_is_not_repeated(self):
        def echo(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", email.message.Message(),
                                         io.BytesIO(b'{"error": {"message": "API key test-key not valid"}}'))
        with mock.patch.object(self.tts.urllib.request, "urlopen", echo):
            with self.assertRaises(self.tts.TtsError) as cm:
                self.tts.synthesize_strict("The door creaks open.", "Kore")
        self.assertIn("http 400", str(cm.exception))
        self.assertNotIn("test-key", str(cm.exception))

    def test_a_key_cut_off_by_the_snippet_length_does_not_leak_its_start(self):
        key = "AIzaLongKey-0123456789-abcdefghij"
        body = ("x" * 190 + key + " is not valid").encode()   # the key runs across character 200

        def echo(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", email.message.Message(),
                                         io.BytesIO(body))
        with mock.patch.dict(os.environ, {"DND_TTS_KEY": key}), \
                mock.patch.object(self.tts.urllib.request, "urlopen", echo):
            with self.assertRaises(self.tts.TtsError) as cm:
                self.tts.synthesize_strict("The door creaks open.", "Kore")
        self.assertNotIn(key[:8], str(cm.exception))
        self.assertIn("***", str(cm.exception))

    def test_key_source_and_status(self):
        self.assertEqual(self.tts.key_source(), "env:DND_TTS_KEY")
        self.assertFalse(self.tts.key_missing())
        self.assertEqual(self.tts.status(), {"backend": "gemini"})
        with mock.patch.dict(os.environ):
            del os.environ["DND_TTS_KEY"]
            self.assertTrue(self.tts.key_missing())


# ── The clip cache is upstream's, for every backend ─────────────────────────

class SharedCacheTests(_Scratch):
    backend = "kokoro"

    def test_the_fork_keeps_its_larger_default_bound(self):
        self.assertEqual(self.tts.DEFAULT_CACHE_MB, 200)

    def test_the_key_separates_backends_models_voices_and_texts(self):
        key = self.tts.cache_key
        base = key("af_kore", "hello", "kokoro")
        self.assertEqual(len({base, key("af_kore", "hello", "assemblyai/assemblyai-tts-1-1"),
                              key("af_kore", "hello", self.tts.GEMINI_TTS_MODEL),
                              key("bm_george", "hello", "kokoro"),
                              key("af_kore", "[hello](/x/)", "kokoro")}), 5)
        self.assertNotIn("hello", base)

    def test_each_backend_stores_its_clip_under_its_own_key(self):
        net = mock.patch.object(self.tts.urllib.request, "urlopen",
                                lambda req, timeout=None: _FakeResponse(PCM))
        with net:
            self.tts.synthesize_strict("The lamp gutters.", "af_kore")
        want = self.tts.cache_key("af_kore", "The lamp gutters.", "kokoro")
        self.assertEqual([p.name for p in self.clips()], [want + ".pcm"])
        self.assertEqual(self.tts.cache_get(want), PCM)
        self.assertEqual(self.tts.cache_dir(), self.cache)

    def test_the_bound_evicts_kokoro_clips_too(self):
        big = b"\x01\x00" * 300_000   # 600 KB a clip, 1 MB bound
        with mock.patch.dict(os.environ, {"DND_TTS_CACHE_MB": "1"}), \
                mock.patch.object(self.tts.urllib.request, "urlopen",
                                  lambda req, timeout=None: _FakeResponse(big)):
            self.tts.synthesize_strict("First clip.")
            old = self.clips()[0]
            os.utime(old, (1_000_000, 1_000_000))
            self.tts.synthesize_strict("Second clip.")
        self.assertEqual(len(self.clips()), 1)
        self.assertFalse(old.exists())


    def test_two_writers_of_one_clip_never_share_a_temp_file(self):
        """Two devices playing the same uncached block synthesize it at the
        same time. With one temp name per key, one writer's rename could
        publish the other's half-written file: a clip cut short, cached."""
        key = self.tts.cache_key("af_kore", "The lamp gutters.", "kokoro")
        clips = {"a": b"\x01\x00" * 4000, "b": b"\x02\x00" * 4000}
        both_written = threading.Barrier(2, timeout=20)
        real_replace, sources, lock = os.replace, [], threading.Lock()

        def replace(src, dst):
            with lock:
                sources.append(pathlib.Path(src).name)
            both_written.wait()        # both temp files are complete before either is renamed
            return real_replace(src, dst)

        with mock.patch.dict(os.environ, {"DND_TTS_CACHE_MB": "1"}), \
                mock.patch.object(self.tts.os, "replace", replace):
            threads = [threading.Thread(target=self.tts.cache_put, args=(key, pcm)) for pcm in clips.values()]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
        self.assertEqual(len(sources), 2)
        self.assertEqual(len(set(sources)), 2, f"both writers used {sources[0]}")
        self.assertIn(self.tts.cache_get(key), clips.values())
        self.assertEqual([p.name for p in self.cache.iterdir()], [key + ".pcm"], "a temp file was left behind")

    def test_a_failed_write_leaves_no_temp_file(self):
        key = self.tts.cache_key("af_kore", "The lamp gutters.", "kokoro")

        def full(src, dst):
            raise OSError(28, "No space left on device")

        with mock.patch.object(self.tts.os, "replace", full):
            self.tts.cache_put(key, PCM)       # best effort: no exception
        self.assertEqual(list(self.cache.iterdir()), [])
        self.assertIsNone(self.tts.cache_get(key))


# ── What /tts answers ───────────────────────────────────────────────────────

@contextlib.contextmanager
def _env(**env):
    clean = {k: v for k, v in os.environ.items() if k not in _BACKEND_ENV}
    clean.update(env)
    with mock.patch.dict(os.environ, clean, clear=True):
        yield


def _load_app(tmp: str, tts_mod):
    """Import the display app with its state in `tmp` and `tts_mod` as its tts."""
    saved_env = {k: os.environ.get(k) for k in ("DND_RUNTIME_DIR", "DND_CAMPAIGN_ROOT")}
    names = ("runtime_paths", "paths", "tts")
    saved = {n: sys.modules.pop(n) for n in names if n in sys.modules}
    os.environ["DND_CAMPAIGN_ROOT"] = tmp
    os.environ["DND_RUNTIME_DIR"] = os.path.join(tmp, ".runtime")
    sys.modules["tts"] = tts_mod
    sys.path.insert(0, str(DISPLAY))
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(
            f"dndapp_tts_fork_{tts_mod.BACKEND}", DISPLAY / "dnd-display-app.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
    except Exception as exc:                          # flask/deps absent
        raise unittest.SkipTest(f"display app not importable: {exc}")
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for n in names:
            sys.modules.pop(n, None)
        sys.modules.update(saved)
    if not pathlib.Path(m.LOG_FILE).resolve().is_relative_to(pathlib.Path(tmp).resolve()):
        raise AssertionError(f"the app would write its log outside the test folder: {m.LOG_FILE}")
    return m


class _Route(unittest.TestCase):
    backend = "kokoro"
    key_env: dict = {}

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        with _env():
            cls.tts = _load(cls.backend, home=cls.tmp)
            cls.m = _load_app(cls.tmp, cls.tts)
        cls.m.app.root_path = str(DISPLAY)   # loaded under a made-up module name
        cls.client = cls.m.app.test_client()
        camp = pathlib.Path(cls.tmp) / "campaigns" / "demo"
        camp.mkdir(parents=True)
        (camp / "state.md").write_bytes(b"# Demo\n\n## Session Flags\n")
        _world(camp, "| Mira | /ˈmiːrə/ | MEE-ruh |\n")
        pathlib.Path(cls.m.CAMP_FILE).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(cls.m.CAMP_FILE).write_text("demo", encoding="utf-8")

    def setUp(self):
        self.cache = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.cache.cleanup)
        env = _env(DND_TTS_CACHE_DIR=os.path.join(self.cache.name, "cache"),
                   HOME=self.tmp, USERPROFILE=self.tmp, DND_CAMPAIGN_ROOT=self.tmp,
                   DND_RUNTIME_DIR=os.path.join(self.tmp, ".runtime"), **self.key_env)
        env.__enter__()
        self.addCleanup(env.__exit__, None, None, None)
        self.m._tts_rate_buckets.clear()

    def post(self, text="Mira opens the door.", ip="192.0.2.50", **body):
        return self.client.post("/tts", json={"text": text, **body}, environ_base={"REMOTE_ADDR": ip})


class KokoroRouteTests(_Route):
    backend = "kokoro"

    def _net(self, fn):
        p = mock.patch.object(self.tts.urllib.request, "urlopen", fn)
        p.start()
        self.addCleanup(p.stop)

    def test_a_clip_is_served_with_its_voice_model_and_cache_state(self):
        sent = []
        self._net(lambda req, timeout=None: (sent.append(json.loads(req.data)), _FakeResponse(PCM))[1])
        r = self.post(voice="bm_george")
        self.assertEqual((r.status_code, r.data), (200, PCM))
        self.assertEqual(r.mimetype, "audio/L16")
        self.assertEqual((r.headers["X-Audio-Voice"], r.headers["X-Audio-Model"], r.headers["X-TTS-Cache"]),
                         ("bm_george", "kokoro", "miss"))
        # the campaign's pronunciation table was applied on the way
        self.assertEqual(sent, [{"text": "[Mira](/ˈmiːrə/) opens the door.", "voice": "bm_george"}])
        self.assertEqual(self.post(voice="bm_george").headers["X-TTS-Cache"], "hit")
        self.assertEqual(len(sent), 1)

    def test_no_key_is_asked_for(self):
        self._net(lambda req, timeout=None: _FakeResponse(PCM))
        self.assertEqual(self.post().status_code, 200)

    def test_kokoro_down_says_so(self):
        def refused(req, timeout=None):
            raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        self._net(refused)
        r = self.post()
        self.assertEqual((r.status_code, r.headers["X-TTS-Reason"]), (503, "kokoro down"))

    def test_another_kokoro_failure_is_an_upstream_error(self):
        def broken(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 500, "Internal", email.message.Message(), io.BytesIO(b""))
        self._net(broken)
        r = self.post()
        self.assertEqual((r.status_code, r.headers["X-TTS-Reason"]), (502, "upstream"))

    def test_the_displays_own_limit_says_rate(self):
        self._net(lambda req, timeout=None: _FakeResponse(PCM))
        for _ in range(60):
            self.post(ip="192.0.2.51")
        r = self.post(ip="192.0.2.51")
        self.assertEqual((r.status_code, r.headers["X-TTS-Reason"]), (429, "rate"))

    def test_the_page_is_told_the_backend_and_its_voices(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('<meta name="tts-backend" content="kokoro">', html)
        self.assertIn("af_kore", html.split('<meta name="tts-voices"')[1].split(">")[0])

    def test_a_kokoro_voice_is_saved_to_the_campaign(self):
        r = self.client.post("/voice", json={"voice": "bm_george"})
        self.assertEqual(r.get_json(), {"voice": "bm_george", "persisted": True})
        state = (pathlib.Path(self.tmp) / "campaigns" / "demo" / "state.md").read_text(encoding="utf-8")
        self.assertIn("tts_voice: bm_george", state)
        self.assertEqual(self.m._read_narrator_voice(), "bm_george")
        self.assertEqual(self.client.post("/voice", json={"voice": "Enceladus"}).status_code, 400)

    def test_health_has_no_tts_block(self):
        self.assertNotIn("tts", self.client.get("/health").get_json())


class AssemblyAIRouteTests(_Route):
    backend = "assemblyai"
    key_env = {"ASSEMBLYAI_API_KEY": AAI_KEY}

    def _net(self, answer):
        self.sent = []

        def fake_https_open(handler, req):
            self.sent.append(req)
            return answer(req)

        p = mock.patch.object(urllib.request.HTTPSHandler, "https_open", fake_https_open)
        p.start()
        self.addCleanup(p.stop)

    def _ok(self):
        self._net(lambda req: _reply(PCM, Content_Type="audio/pcm;rate=24000", X_TTS_Billed_Characters="7"))

    def test_a_clip_is_served_and_the_name_respelled(self):
        self._ok()
        r = self.post()
        self.assertEqual((r.status_code, r.data), (200, PCM))
        self.assertEqual((r.headers["X-Audio-Voice"], r.headers["X-Audio-Model"], r.headers["X-TTS-Cache"]),
                         ("aai-charlotte", "assemblyai", "miss"))
        self.assertEqual(json.loads(self.sent[0].data)["text"], "MEE-ruh opens the door.")
        self.assertEqual(self.post().headers["X-TTS-Cache"], "hit")
        self.assertEqual(len(self.sent), 1)

    def test_a_missing_key_says_where_to_put_it(self):
        self._ok()
        with mock.patch.dict(os.environ):
            del os.environ["ASSEMBLYAI_API_KEY"]
            r = self.post()
        self.assertEqual((r.status_code, r.headers["X-TTS-Reason"]), (503, "assemblyai key missing"))
        self.assertIn("assemblyai.key", r.get_data(as_text=True))
        self.assertEqual(self.sent, [])

    def _failing(self, code, **headers):
        self._net(lambda req: _reply(b"{}", code, "Error", **headers))
        r = self.post()
        self.assertNotIn(AAI_KEY, r.get_data(as_text=True))
        return r.status_code, r.headers["X-TTS-Reason"], r.headers.get("Retry-After")

    def test_each_failure_has_its_reason(self):
        self.assertEqual(self._failing(401), (503, "assemblyai key rejected", None))
        self.assertEqual(self._failing(402), (429, "assemblyai quota", None))
        self.assertEqual(self._failing(429, Retry_After="17"), (429, "assemblyai rate limit", "17"))
        self.assertEqual(self._failing(500), (502, "assemblyai error 500", None))

    def test_unreachable(self):
        def refused(req):
            raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        self._net(refused)
        r = self.post()
        self.assertEqual((r.status_code, r.headers["X-TTS-Reason"]), (503, "assemblyai unreachable"))

    def test_the_daily_cap_answers_429_with_the_count(self):
        self._ok()
        with mock.patch.dict(os.environ, {"DND_ASSEMBLYAI_DAILY_CHARS": "20"}):
            self.assertEqual(self.post("First.").status_code, 200)
            r = self.post("x" * 14)
        self.assertEqual((r.status_code, r.headers["X-TTS-Reason"]),
                         (429, "assemblyai daily cap reached (7 of 20 characters)"))
        self.assertTrue(int(r.headers["Retry-After"]) >= 1)
        self.assertEqual(len(self.sent), 1)

    def test_health_reports_the_day_and_never_the_key(self):
        self._ok()
        self.post()
        info = self.client.get("/health").get_json()
        self.assertEqual(info["tts"], {"backend": "assemblyai", "key": "env",
                                       "chars_today": 7, "daily_cap": 60000})

    def test_the_count_lives_in_the_runtime_folder_when_the_cache_is_not_moved(self):
        self._ok()
        # tts.py asks runtime_paths where the runtime folder is; don't leave
        # this test's copy of that module behind for the rest of the suite.
        with mock.patch.dict(os.environ, {"DND_TTS_CACHE_MB": "0"}), mock.patch.dict(sys.modules):
            for name in ("runtime_paths", "paths"):
                sys.modules.pop(name, None)
            del os.environ["DND_TTS_CACHE_DIR"]
            self.assertEqual(self.post().status_code, 200)
        usage = pathlib.Path(self.tmp) / ".runtime" / "tts-usage.json"
        self.assertEqual(json.loads(usage.read_text(encoding="utf-8")),
                         {self.tts._today(): {"assemblyai": 7}})

    def test_the_page_is_told_the_backend_and_its_voices(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('<meta name="tts-backend" content="assemblyai">', html)
        self.assertIn("aai-charlotte", html.split('<meta name="tts-voices"')[1].split(">")[0])


class GeminiRouteTests(_Route):
    backend = "gemini"
    key_env = {"DND_TTS_KEY": "test-key"}

    def test_no_key_is_503_and_nothing_is_rewritten(self):
        sent = []

        def fake(req, timeout=None):
            sent.append(json.loads(req.data)["contents"][0]["parts"][0]["text"])
            payload = {"candidates": [{"content": {"parts": [
                {"inlineData": {"data": base64.b64encode(PCM).decode()}}]}}]}
            return _FakeResponse(json.dumps(payload).encode())

        with mock.patch.object(self.tts.urllib.request, "urlopen", fake):
            r = self.post(voice="Kore")
            self.assertEqual((r.status_code, r.data, r.headers["X-TTS-Cache"]), (200, PCM, "miss"))
            self.assertEqual(r.headers["X-Audio-Model"], self.tts.GEMINI_TTS_MODEL)
            self.assertEqual(sent, ["Mira opens the door."])
            self.assertEqual(self.post(voice="Kore").headers["X-TTS-Cache"], "hit")
            with mock.patch.dict(os.environ):
                del os.environ["DND_TTS_KEY"]
                self.assertEqual(self.post().status_code, 503)
        self.assertEqual(len(sent), 1)

    def test_a_key_echoed_by_gemini_reaches_neither_the_answer_nor_the_log(self):
        def echo(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", email.message.Message(),
                                         io.BytesIO(b'{"error": {"message": "API key test-key not valid"}}'))
        log = io.StringIO()
        with mock.patch.object(self.tts.urllib.request, "urlopen", echo), contextlib.redirect_stderr(log):
            r = self.post()
        self.assertEqual(r.status_code, 502)
        self.assertIn("[tts] FAIL", log.getvalue())
        self.assertNotIn("test-key", log.getvalue())
        self.assertNotIn("test-key", r.get_data(as_text=True))

    def test_a_gemini_failure_is_an_upstream_error(self):
        def quota(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many", email.message.Message(),
                                         io.BytesIO(b'{"error": {"status": "RESOURCE_EXHAUSTED"}}'))
        with mock.patch.object(self.tts.urllib.request, "urlopen", quota):
            r = self.post()
        self.assertEqual((r.status_code, r.headers["X-TTS-Reason"]), (502, "upstream"))


if __name__ == "__main__":
    unittest.main()
