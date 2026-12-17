"""Narrator TTS: local Kokoro server (default), AssemblyAI, or Gemini Flash TTS (dormant).

Server-side wrapper called by /tts in dnd-display-app.py. The backend is
DND_TTS_BACKEND: "kokoro" (default), "assemblyai" or "gemini". No automatic
fallback between backends.

kokoro: POSTs to the local Kokoro server (roleplay/tts-server/server.py,
DND_KOKORO_URL, default http://127.0.0.1:8765). No API key, no quota. An
optional `## Pronunciation` table (| Name | IPA |) in the campaign's world.md
rewrites names to Kokoro's `[Name](/IPA/)` markup before synthesis.

assemblyai: one-shot POST to AssemblyAI's /v1/speech (DND_ASSEMBLYAI_URL,
default https://tts.us.assemblyai.com). Key from the ASSEMBLYAI_API_KEY env var,
then ~/.config/claude-dnd/assemblyai.key; it only ever goes into the
Authorization header. Billed per character: a per-day count lives in
tts-usage.json beside the cache, with a soft cap (DND_ASSEMBLYAI_DAILY_CHARS,
default 60000, 0 = off) checked after the cache lookup. Names are respelled from
the `Say` column of the `## Pronunciation` table (no IPA/SSML on this service).

gemini: reads the API key from DND_TTS_KEY env var → GEMINI_API_KEY env var →
~/.config/claude-dnd/tts.key (in that order).

Returns None on any failure so the caller can silently degrade to text-only
narration.

stdlib only — no requests, no google-cloud-sdk, no dependencies.
Setup walkthrough: docs/SKILL-tts.md.

Synthesized clips are cached on disk (both backends), keyed by a hash of
(backend or model, voice, style, text), so replaying a block plays the saved
clip. Default location <runtime>/tts-cache (DND_TTS_CACHE_DIR moves it);
bounded by DND_TTS_CACHE_MB (default 200), oldest clips evicted first.
(Upstream v2.7.0 added a Gemini-only cache with the same purpose; this
fork keeps its own, which predates it and also covers Kokoro.)
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

try:
    import fcntl   # POSIX: lock the usage file across processes
except ImportError:
    fcntl = None   # type: ignore

# ── Configuration ───────────────────────────────────────────────────────────

# Ordered fallback list. On a 429 quota error (or another upstream failure)
# the next model is tried; a quota-exhausted model is skipped until its
# server-supplied retryDelay passes. Probed 2026-11-23 on a FREE-TIER key:
# every model = 10 requests/day (GenerateRequestsPerDayPerProjectPerModel-
# FreeTier), 2.5-pro = no free tier. 3.1-preview honours STYLE_PROMPT and
# returns L16 24 kHz; the 3.8 models READ ANY STYLE PREFIX ALOUD (a 1-word
# line became ~23 s), so they get plain text (see _NO_STYLE_PREFIXES) and
# return audio/wav. Override with DND_TTS_MODELS="model-a,model-b".
GEMINI_TTS_MODELS = [
    m.strip() for m in (os.environ.get("DND_TTS_MODELS") or "").split(",") if m.strip()
] or [
    "gemini-3.1-flash-tts-preview",
    "gemini-3.8-flash-tts",
    "gemini-3.8-flash-lite-tts",
    "gemini-2.5-flash-preview-tts",
]
GEMINI_TTS_MODEL = GEMINI_TTS_MODELS[0]   # kept for backwards compat / CLI
_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models/"
GEMINI_TTS_URL = f"{_GEMINI_BASE}{GEMINI_TTS_MODEL}:generateContent"

SAMPLE_RATE = 24000   # the browser player expects L16 mono @ 24 kHz

BACKEND = (os.environ.get("DND_TTS_BACKEND") or "kokoro").strip().lower()
if BACKEND not in ("kokoro", "gemini", "assemblyai"):
    BACKEND = "kokoro"
KOKORO_URL = (os.environ.get("DND_KOKORO_URL") or
              f"http://127.0.0.1:{os.environ.get('DND_KOKORO_PORT', '8765')}").rstrip("/")
KOKORO_TIMEOUT = 120.0   # a 2000-char block takes a few seconds warm; calls queue

ASSEMBLYAI_URL = re.sub(r"(/v1/speech)?/*$", "", (os.environ.get("DND_ASSEMBLYAI_URL") or
                        "https://tts.us.assemblyai.com").strip())   # host only; path added per call
ASSEMBLYAI_MODEL = "assemblyai-tts-1-1"   # pinned: the API's default may change
ASSEMBLYAI_TIMEOUT = 120.0                # buffered clip: nothing arrives until it is done
ASSEMBLYAI_DAILY_CHARS = 60000            # soft cap per local day; env overrides, 0 = off

# On-disk audio cache: replays and page reloads cost no quota.
CACHE_MAX_BYTES = int(os.environ.get("DND_TTS_CACHE_MB", "200")) * 1024 * 1024

KEY_FILE = Path.home() / ".config" / "claude-dnd" / "tts.key"
ASSEMBLYAI_KEY_FILE = Path.home() / ".config" / "claude-dnd" / "assemblyai.key"

# Curated 9-voice catalog. The full Gemini API exposes 30 voices; this
# subset keeps the per-block dropdown scannable. Extend VALID_VOICES and
# the matching arrays in display/templates/index.html if you want the
# full catalog.
GEMINI_VOICES_MALE = ["Charon", "Enceladus", "Fenrir", "Umbriel"]
GEMINI_VOICES_FEMALE = ["Aoede", "Gacrux", "Kore", "Vindemiatrix", "Zephyr"]
GEMINI_DEFAULT_VOICE = "Enceladus"

# Kokoro voices served by tts-server/server.py (keep its VOICES in sync).
KOKORO_VOICES_FEMALE = ["af_kore", "af_heart", "af_bella", "bf_emma", "bf_isabella"]
KOKORO_VOICES_MALE = ["am_fenrir", "am_michael", "bm_george", "bm_fable"]
KOKORO_DEFAULT_VOICE = "af_kore"

# AssemblyAI voices: featured English ones from docs/tts/voices. Gender is the
# catalog's own wording in each description ("man"/"woman"), never the name; the
# catalog's default voice, Kyla, has no description, so it is not listed. The
# default is the first female voice (the page falls back to it too). Env
# DND_ASSEMBLYAI_VOICE picks another default among these.
ASSEMBLYAI_VOICES_FEMALE = ["aai-charlotte", "aai-darla", "aai-selena", "aai-nancy"]
ASSEMBLYAI_VOICES_MALE = ["aai-irwin", "aai-montgomery", "aai-hoyt", "aai-gregorio"]
ASSEMBLYAI_DEFAULT_VOICE = ASSEMBLYAI_VOICES_FEMALE[0]
_aai_env_voice = (os.environ.get("DND_ASSEMBLYAI_VOICE") or "").strip().lower()
if _aai_env_voice in ASSEMBLYAI_VOICES_FEMALE + ASSEMBLYAI_VOICES_MALE:
    ASSEMBLYAI_DEFAULT_VOICE = _aai_env_voice

if BACKEND == "kokoro":
    VOICES_FEMALE, VOICES_MALE, DEFAULT_VOICE = (
        KOKORO_VOICES_FEMALE, KOKORO_VOICES_MALE, KOKORO_DEFAULT_VOICE)
elif BACKEND == "assemblyai":
    VOICES_FEMALE, VOICES_MALE, DEFAULT_VOICE = (
        ASSEMBLYAI_VOICES_FEMALE, ASSEMBLYAI_VOICES_MALE, ASSEMBLYAI_DEFAULT_VOICE)
else:
    VOICES_FEMALE, VOICES_MALE, DEFAULT_VOICE = (
        GEMINI_VOICES_FEMALE, GEMINI_VOICES_MALE, GEMINI_DEFAULT_VOICE)
VALID_VOICES = frozenset(VOICES_FEMALE + VOICES_MALE)

# Gemini Flash TTS responses degrade in latency past this point and may
# truncate. Bigger blocks should be chunked by the caller; the narration
# path naturally chunks at block flush.
MAX_TEXT_CHARS = 2000

# Style direction sent ahead of the text: Gemini TTS follows natural-language
# delivery instructions and does not read them aloud.
STYLE_PROMPT = (
    "Read the following aloud as a seasoned fireside storyteller: warm, unhurried "
    "and atmospheric, with natural pauses at commas and full stops, quieter and "
    "slower for tender or eerie moments, a little livelier in action, and give "
    "quoted characters a light touch of their own voice:\n\n"
)

# Models that speak the style direction instead of following it.
_NO_STYLE_PREFIXES = ("gemini-3.8",)


def style_for(model: str) -> str:
    return "" if model.startswith(_NO_STYLE_PREFIXES) else STYLE_PROMPT


# Request timeout — Gemini Flash TTS typical latency is 1-3s; we give it
# substantial headroom for cold-start or transient slowness.
DEFAULT_TIMEOUT = 30.0


# ── Key resolution ──────────────────────────────────────────────────────────

def _get_api_key() -> Optional[str]:
    """Resolve the Gemini API key. Env vars take precedence over the key file."""
    for env in ("DND_TTS_KEY", "GEMINI_API_KEY"):
        v = os.environ.get(env)
        if v and v.strip():
            return v.strip()
    if KEY_FILE.exists():
        try:
            return KEY_FILE.read_text(encoding="utf-8").strip() or None
        except OSError:
            return None
    return None


def key_source() -> str:
    """Return a human description of where the key came from, for diagnostics.

    Used by the verify path and the /dnd load surface — does not return the key.
    The Kokoro backend needs no key, so it is never "unset"; AssemblyAI says
    "assemblyai: env" / "assemblyai: file" / "assemblyai: unset".
    """
    if BACKEND == "kokoro":
        return f"kokoro:{KOKORO_URL} (no key needed)"
    if BACKEND == "assemblyai":
        return f"assemblyai: {_assemblyai_key()[1]}"
    for env in ("DND_TTS_KEY", "GEMINI_API_KEY"):
        v = os.environ.get(env)
        if v and v.strip():
            return f"env:{env}"
    if KEY_FILE.exists() and KEY_FILE.read_text(encoding="utf-8").strip():
        return f"file:{KEY_FILE}"
    return "unset"


def key_missing() -> bool:
    """True when the active backend needs a key and none is configured."""
    return key_source().endswith("unset")


# ── Synthesis ───────────────────────────────────────────────────────────────

class TtsError(Exception):
    """Raised by synthesize_strict; caught by synthesize to fail silently.

    .kind is "quota" when every model was quota-exhausted (AssemblyAI: HTTP
    402/429 or the daily cap), "down" when the Kokoro server or AssemblyAI
    can't be reached, else "error". AssemblyAI errors also carry .reason (the
    short X-TTS-Reason the phone shows) and .status (the HTTP status /tts
    answers with); neither ever contains the key.
    """

    def __init__(self, msg: str, kind: str = "error", retry_after: int = 0,
                 reason: str = "", status: int = 502):
        super().__init__(msg)
        self.kind = kind
        self.retry_after = retry_after
        self.reason = reason
        self.status = status


# model -> unix time until which it is known to be quota-exhausted
_cooldown: dict[str, float] = {}
_cooldown_lock = threading.Lock()
# last model that produced audio (diagnostics / X-Audio-Model header)
last_model: str = ""


def _cache_dir() -> Path:
    raw = os.environ.get("DND_TTS_CACHE_DIR", "").strip()
    if raw:
        d = Path(raw).expanduser()
    else:
        try:
            from runtime_paths import RT  # display/runtime_paths.py
            d = Path(RT) / "tts-cache"
        except Exception:
            d = Path(__file__).resolve().parent / ".tts-cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cache_key(model: str, voice: str, text: str) -> str:
    h = hashlib.sha256()
    for part in (model, voice, style_for(model), text):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def cache_get(model: str, voice: str, text: str) -> Optional[bytes]:
    try:
        f = _cache_dir() / f"{_cache_key(model, voice, text)}.pcm"
        if f.exists():
            data = f.read_bytes()
            try:
                os.utime(f)   # LRU touch
            except OSError:
                pass
            return data or None
    except OSError:
        pass
    return None


def _cache_put(model: str, voice: str, text: str, pcm: bytes) -> None:
    try:
        d = _cache_dir()
        tmp = d / f".{os.getpid()}.{threading.get_ident()}.tmp"
        tmp.write_bytes(pcm)
        os.replace(tmp, d / f"{_cache_key(model, voice, text)}.pcm")
        files = [(f.stat().st_mtime, f.stat().st_size, f) for f in d.glob("*.pcm")]
        total = sum(sz for _, sz, _ in files)
        if total > CACHE_MAX_BYTES:
            for _, sz, f in sorted(files):   # oldest first
                try:
                    f.unlink()
                except OSError:
                    pass
                total -= sz
                if total <= CACHE_MAX_BYTES * 0.8:
                    break
    except OSError:
        pass


def _resample_mono16(pcm: bytes, src_rate: int, channels: int) -> bytes:
    """Downmix to mono and resample 16-bit PCM to SAMPLE_RATE (linear)."""
    try:
        import numpy as np
    except Exception:
        np = None
    if np is not None:
        a = np.frombuffer(pcm[: len(pcm) // (2 * channels) * 2 * channels], dtype="<i2")
        if channels > 1:
            a = a.reshape(-1, channels).mean(axis=1)
        a = a.astype(np.float64)
        if src_rate != SAMPLE_RATE and len(a):
            n = int(round(len(a) * SAMPLE_RATE / src_rate))
            a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
        return np.clip(a, -32768, 32767).astype("<i2").tobytes()
    import array
    a = array.array("h", pcm[: len(pcm) // (2 * channels) * 2 * channels])
    if channels > 1:
        a = array.array("h", (sum(a[i:i + channels]) // channels for i in range(0, len(a), channels)))
    if src_rate == SAMPLE_RATE or not a:
        return a.tobytes()
    n = int(len(a) * SAMPLE_RATE / src_rate)
    step = src_rate / SAMPLE_RATE
    out = array.array("h", (a[min(int(i * step), len(a) - 1)] for i in range(n)))
    return out.tobytes()


def _to_l16_24k(mime: str, blob: bytes) -> bytes:
    """Normalise Gemini audio (audio/L16;rate=N or audio/wav) to L16 mono 24 kHz."""
    mime = (mime or "").lower()
    if blob[:4] == b"RIFF" and blob[8:12] == b"WAVE":
        pos, fmt, data = 12, None, None
        while pos + 8 <= len(blob):
            cid, size = blob[pos:pos + 4], struct.unpack("<I", blob[pos + 4:pos + 8])[0]
            body = blob[pos + 8:pos + 8 + size]
            if cid == b"fmt ":
                fmt = struct.unpack("<HHIIHH", body[:16])
            elif cid == b"data":
                data = body
                break
            pos += 8 + size + (size & 1)
        if not fmt or data is None:
            raise TtsError("bad wav payload")
        audio_fmt, channels, rate, _, _, bits = fmt
        if audio_fmt not in (1, 0xFFFE) or bits != 16:
            raise TtsError(f"unsupported wav format {audio_fmt}/{bits}bit")
        if channels == 1 and rate == SAMPLE_RATE:
            return data
        return _resample_mono16(data, rate, channels)
    if "l16" in mime or "pcm" in mime or not mime:
        m = re.search(r"rate=(\d+)", mime)
        rate = int(m.group(1)) if m else SAMPLE_RATE
        m = re.search(r"channels=(\d+)", mime)
        ch = int(m.group(1)) if m else 1
        # audio/L16 is big-endian by RFC, but Gemini sends little-endian
        # (the app has always played it as LE), so pass through unchanged.
        return blob if (rate == SAMPLE_RATE and ch == 1) else _resample_mono16(blob, rate, ch)
    raise TtsError(f"unsupported audio mime {mime}")


def _retry_delay(err_json: dict) -> int:
    for det in err_json.get("details", []) or []:
        rd = det.get("retryDelay")
        if rd:
            try:
                return int(float(str(rd).rstrip("s")))
            except ValueError:
                pass
    return 60


def _call_model(model: str, key: str, text: str, voice: str, timeout: float) -> bytes:
    body = {
        "contents": [{"role": "user", "parts": [{"text": style_for(model) + text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": voice}
                }
            },
        },
    }
    req = urllib.request.Request(
        f"{_GEMINI_BASE}{model}:generateContent",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # The key goes in a header, not in the URL as ?key=: URLs are written to
    # proxy and server access logs and show up in error reports, while
    # request headers normally are not logged. Unredirected, because urllib
    # copies ordinary headers to wherever a 30x redirect points.
    req.add_unredirected_header("x-goog-api-key", key)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                raise TtsError(f"{model}: http {resp.status}")
            raw = resp.read()
    except urllib.error.HTTPError as e:
        txt = ""
        try:
            txt = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        if e.code == 429:
            delay = 60
            try:
                delay = _retry_delay(json.loads(txt).get("error", {}))
            except Exception:
                pass
            with _cooldown_lock:
                _cooldown[model] = time.time() + delay
            raise TtsError(f"{model}: quota exhausted (retry in {delay}s)",
                           kind="quota", retry_after=delay) from e
        raise TtsError(f"{model}: http {e.code}: {txt[:200].replace(key, '***')}") from e
    except urllib.error.URLError as e:
        raise TtsError(f"network: {e.reason}") from e
    except TtsError:
        raise
    except Exception as e:
        raise TtsError(f"{model}: unexpected: {e}") from e

    try:
        data = json.loads(raw)
        part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
        blob = base64.b64decode(part["data"])
    except Exception as e:
        raise TtsError(f"{model}: bad response shape: {e}") from e
    if not blob:
        raise TtsError(f"{model}: empty audio payload")
    pcm = _to_l16_24k(part.get("mimeType", ""), blob)
    if not pcm:
        raise TtsError(f"{model}: empty pcm payload")
    return pcm


# ── Kokoro backend ──────────────────────────────────────────────────────────

_pron_cache: dict[str, tuple[float, list[tuple[str, str, str]]]] = {}
_PRON_HEAD = re.compile(r"^##\s+Pronunciation\s*$", re.MULTILINE)


def _pron_rows(path) -> list[tuple[str, str, str]]:
    """Parse world.md → `## Pronunciation` rows `| Name | IPA | Say |`.

    The Say column (plain-English respelling, AssemblyAI only) is optional, so
    2- and 3-column rows both parse; a missing cell reads as "". Cached by file
    mtime, so edits take effect on the next request.
    """
    if not path:
        return []
    p = Path(path)
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return []
    hit = _pron_cache.get(str(p))
    if hit and hit[0] == mtime:
        return hit[1]
    rows: list[tuple[str, str, str]] = []
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    m = _PRON_HEAD.search(text)
    if m:
        for line in text[m.end():].splitlines():
            if line.startswith("#"):
                break   # next heading ends the section
            line = line.strip()
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) < 2 or not cells[0]:
                continue
            name, ipa = cells[0], cells[1].strip("/ ")
            say = cells[2] if len(cells) > 2 else ""
            if set(name) <= set("-: ") or name.lower() == "name" or not (ipa or say):
                continue   # separator / header / empty row
            rows.append((name, ipa, say))
    _pron_cache[str(p)] = (mtime, rows)
    return rows


def load_pronunciation(path) -> list[tuple[str, str]]:
    """Kokoro's view of the table: (Name, IPA) for every row that has an IPA."""
    return [(n, i) for n, i, _s in _pron_rows(path) if i]


def apply_pronunciation(text: str, path) -> str:
    """Rewrite each table name to Kokoro markup `[Name](/IPA/)` (longest first)."""
    rows = load_pronunciation(path)
    if not rows or not text:
        return text
    ipa = {n: i for n, i in rows}
    alt = "|".join(re.escape(n) for n in sorted(ipa, key=len, reverse=True))
    pat = re.compile(r"(?<![\w\[])(" + alt + r")(?![\w\]])")
    return pat.sub(lambda m: f"[{m.group(1)}](/{ipa[m.group(1)]}/)", text)


def apply_respelling(text: str, path) -> str:
    """AssemblyAI: replace each table name that has a Say respelling with it.

    Same matching as apply_pronunciation (longest first, whole word); rows
    without a Say are left as plain text.
    """
    say = {n: s for n, _i, s in _pron_rows(path) if s}
    if not say or not text:
        return text
    alt = "|".join(re.escape(n) for n in sorted(say, key=len, reverse=True))
    pat = re.compile(r"(?<![\w\[])(" + alt + r")(?![\w\]])")
    return pat.sub(lambda m: say[m.group(1)], text)


def _kokoro_call(text: str, voice: str, timeout: float) -> bytes:
    req = urllib.request.Request(
        f"{KOKORO_URL}/synth",
        data=json.dumps({"text": text, "voice": voice}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            pcm = resp.read()
    except urllib.error.HTTPError as e:
        raise TtsError(f"kokoro: http {e.code}") from e
    except (urllib.error.URLError, ConnectionError) as e:
        raise TtsError("kokoro down", kind="down") from e
    except Exception as e:
        raise TtsError(f"kokoro: unexpected: {e}") from e
    if not pcm:
        raise TtsError("kokoro: empty pcm payload")
    return pcm


# ── AssemblyAI backend ──────────────────────────────────────────────────────

def _assemblyai_key() -> tuple[Optional[str], str]:
    """(key, where it came from): env ASSEMBLYAI_API_KEY, then the key file.

    The source is "env", "file" or "unset". The key itself is never logged,
    printed, cached or put into an error text.
    """
    v = os.environ.get("ASSEMBLYAI_API_KEY")
    if v and v.strip():
        return v.strip(), "env"
    try:
        v = ASSEMBLYAI_KEY_FILE.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        v = ""
    return (v, "file") if v else (None, "unset")


def _today() -> str:
    return time.strftime("%Y-%m-%d")   # local day


def _usage_path() -> Path:
    # .runtime/tts-usage.json: next to the cache directory
    return _cache_dir().parent / "tts-usage.json"


def _usage_read(path: Path) -> dict:
    """The usage file as a dict; {} when missing, unreadable or corrupt."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _usage_of(data: dict, day: str) -> int:
    try:
        return max(0, int(data[day]["assemblyai"]))
    except (KeyError, TypeError, ValueError, OverflowError):
        return 0


def usage_today() -> int:
    """Characters billed by AssemblyAI so far today (local day)."""
    try:
        return _usage_of(_usage_read(_usage_path()), _today())
    except OSError:
        return 0


_usage_lock = threading.Lock()


def _usage_add(chars: int) -> int:
    """Add billed characters to today's count and return the new total.

    Read-modify-write under a thread lock plus a file lock (two displays or a
    CLI run may overlap), then an atomic replace. Never raises: a failed write
    only means today's count is behind.
    """
    day = _today()
    with _usage_lock:
        lock = None
        total = 0
        try:
            path = _usage_path()
            if fcntl is not None:
                lock = open(path.with_name(path.name + ".lock"), "a", encoding="utf-8")
                fcntl.flock(lock, fcntl.LOCK_EX)
            data = _usage_read(path)
            total = _usage_of(data, day) + max(0, int(chars))
            entry = data.get(day)
            data[day] = entry if isinstance(entry, dict) else {}
            data[day]["assemblyai"] = total
            tmp = path.with_name(f".{os.getpid()}.{threading.get_ident()}.usage.tmp")
            tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass
        finally:
            if lock is not None:
                lock.close()   # releases the flock
        return total


def daily_cap() -> int:
    """Soft daily character cap (env DND_ASSEMBLYAI_DAILY_CHARS); 0 = off."""
    raw = (os.environ.get("DND_ASSEMBLYAI_DAILY_CHARS") or "").strip()
    try:
        return max(0, int(raw)) if raw else ASSEMBLYAI_DAILY_CHARS
    except ValueError:
        return ASSEMBLYAI_DAILY_CHARS


def status() -> dict:
    """Backend status for /health and start_ui.sh. Never contains the key."""
    if BACKEND != "assemblyai":
        return {"backend": BACKEND}
    return {"backend": "assemblyai", "key": _assemblyai_key()[1],
            "chars_today": usage_today(), "daily_cap": daily_cap()}


def _check_daily_cap(chars: int) -> None:
    """Raise TtsError(kind="quota") if this request would pass the soft cap."""
    cap = daily_cap()
    used = usage_today()
    if cap and used + chars > cap:
        lt = time.localtime()
        left = 86400 - (lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec)   # until midnight
        what = f"daily cap reached ({used} of {cap} characters)"
        raise TtsError(f"AssemblyAI {what}", kind="quota", retry_after=max(left, 1),
                       reason=f"assemblyai {what}", status=429)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The key rides in a header: never follow a redirect with it."""

    def redirect_request(self, *args, **kwargs):
        return None


_assemblyai_opener = urllib.request.build_opener(_NoRedirect)


def _retry_secs(header: Optional[str], default: int = 0) -> int:
    try:
        return max(1, min(int(str(header).strip()), 86400))
    except ValueError:
        return default


def _assemblyai_http_error(e: urllib.error.HTTPError) -> TtsError:
    """Map an HTTP error status to a TtsError. Reads at most the error's
    `code` slug from the body; the body is never copied into a message."""
    code, api_code = e.code, ""
    try:
        c = str(json.loads(e.read(4096)).get("code") or "")
        if re.fullmatch(r"[a-z_]{3,40}", c):
            api_code = c
    except Exception:
        pass
    tag = f"http {code}" + (f" {api_code}" if api_code else "")
    retry = _retry_secs(e.headers.get("Retry-After") if e.headers else None)
    if code in (401, 403):
        return TtsError(f"AssemblyAI key rejected ({tag})",
                        reason="assemblyai key rejected", status=503)
    if code == 402:
        return TtsError(f"AssemblyAI account out of funds ({tag})", kind="quota",
                        reason="assemblyai quota", status=429)
    if code == 429:
        return TtsError(f"AssemblyAI rate limited ({tag})", kind="quota",
                        retry_after=retry or 60, reason="assemblyai rate limit", status=429)
    return TtsError(f"AssemblyAI error ({tag})", retry_after=retry,
                    reason=f"assemblyai error {code}", status=502)


def _assemblyai_call(text: str, voice: str, key: str, timeout: float) -> tuple[bytes, int]:
    """One buffered POST /v1/speech; returns (L16 mono 24 kHz PCM, billed chars)."""
    if not re.fullmatch(r"[\x21-\x7e]+", key):   # a header value; keep it printable ASCII
        raise TtsError("AssemblyAI key malformed (stray whitespace or non-ASCII)",
                       reason="assemblyai key rejected", status=503)
    body = {
        "text": text, "voice_id": voice, "language": "english",
        "model_id": ASSEMBLYAI_MODEL, "container": "raw",
        "sample_rate": SAMPLE_RATE, "encoding": "pcm_s16le", "stream": False,
    }
    req = urllib.request.Request(
        f"{ASSEMBLYAI_URL}/v1/speech",
        data=json.dumps(body).encode("utf-8"),
        # the key only ever travels in this header
        headers={"Content-Type": "application/json", "Authorization": key},
        method="POST",
    )
    try:
        with _assemblyai_opener.open(req, timeout=timeout) as resp:
            blob = resp.read()
            ctype = (resp.headers.get("Content-Type") or "").lower()
            rate = (resp.headers.get("X-TTS-Sample-Rate") or "").strip()
            billed = resp.headers.get("X-TTS-Billed-Characters")
    except urllib.error.HTTPError as e:
        raise _assemblyai_http_error(e) from None
    except (urllib.error.URLError, OSError) as e:   # DNS, refused, reset, timeout, offline
        why = getattr(e, "reason", e)   # URLError wraps the cause; ssl's .reason is a str
        if not isinstance(why, BaseException):
            why = e
        why = "timeout" if isinstance(why, TimeoutError) else type(why).__name__
        raise TtsError(f"AssemblyAI unreachable ({why})", kind="down",
                       reason="assemblyai unreachable", status=503) from None
    except Exception as e:
        # no str(e): a bad header value would put the key into the text
        raise TtsError(f"AssemblyAI: unexpected {type(e).__name__}",
                       reason="assemblyai error", status=502) from None

    if blob[:4] == b"RIFF" and blob[8:12] == b"WAVE":
        pcm = _to_l16_24k("audio/wav", blob)   # buffered WAV: header sizes are exact
    elif ctype.startswith("audio/"):
        mime = ctype if "rate=" in ctype or not rate.isdigit() else f"{ctype};rate={rate}"
        pcm = _to_l16_24k(mime, blob)
    else:
        raise TtsError("AssemblyAI: not audio (content-type "
                       f"{ctype.split(';')[0][:40] or 'missing'})", reason="assemblyai error")
    pcm = pcm[: len(pcm) & ~1]   # whole samples only
    if not pcm:
        raise TtsError("AssemblyAI: empty audio payload", reason="assemblyai error")
    try:
        chars = int(billed)
        if chars < 0:
            raise ValueError
    except (TypeError, ValueError):
        chars = len(text)   # header absent: bill what we sent
    return pcm, chars


def kokoro_health(timeout: float = 2.0) -> Optional[dict]:
    """GET /health from the Kokoro server; None if it is down."""
    try:
        with urllib.request.urlopen(f"{KOKORO_URL}/health", timeout=timeout) as r:
            return json.loads(r.read())
    except Exception:
        return None


def synthesize_strict(
    text: str,
    voice: str = DEFAULT_VOICE,
    timeout: float = DEFAULT_TIMEOUT,
    use_cache: bool = True,
) -> bytes:
    """Return raw L16 PCM bytes (24 kHz mono), from cache or Gemini."""
    return synthesize_info(text, voice, timeout, use_cache)[0]


def synthesize_info(
    text: str,
    voice: str = DEFAULT_VOICE,
    timeout: float = DEFAULT_TIMEOUT,
    use_cache: bool = True,
    pron_file=None,
) -> tuple[bytes, str, bool]:
    """Like synthesize_strict but returns (pcm, model, from_cache).

    kokoro: applies pron_file's pronunciation table, then cache → server.
    Raises TtsError(kind="down") if the server can't be reached.
    assemblyai: respells names from pron_file's Say column, then cache → key →
    daily cap → API. A cache hit makes no call and ignores the cap. Raises
    TtsError with .reason/.status set (kind "quota" for 402/429/cap, "down"
    when unreachable).
    gemini: tries GEMINI_TTS_MODELS in order, skipping quota-exhausted ones.
    Raises TtsError (kind="quota" if all models are out of quota).
    """
    global last_model
    text = (text or "").strip()
    if not text:
        raise TtsError("empty text")
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
    if voice not in VALID_VOICES:
        voice = DEFAULT_VOICE

    if BACKEND == "assemblyai":
        # The cache key is (backend, voice, text as sent), like Kokoro's.
        text = apply_respelling(text, pron_file)
        if use_cache:
            hit = cache_get("assemblyai", voice, text)
            if hit:
                last_model = "assemblyai (cache)"
                return hit, "assemblyai", True
        key = _assemblyai_key()[0]
        if not key:
            raise TtsError("AssemblyAI key missing", reason="assemblyai key missing",
                           status=503)
        _check_daily_cap(len(text))
        try:
            pcm, billed = _assemblyai_call(text, voice, key, max(timeout, ASSEMBLYAI_TIMEOUT))
        except TtsError as e:
            e.reason = e.reason or "assemblyai error"   # e.g. a malformed WAV
            raise
        _usage_add(billed)
        last_model = "assemblyai"
        if use_cache:
            _cache_put("assemblyai", voice, text, pcm)
        return pcm, "assemblyai", False

    if BACKEND == "kokoro":
        # The cache key is (backend, voice, transformed text): editing the
        # pronunciation table changes the key, so old audio is not reused.
        text = apply_pronunciation(text, pron_file)
        if use_cache:
            hit = cache_get("kokoro", voice, text)
            if hit:
                last_model = "kokoro (cache)"
                return hit, "kokoro", True
        pcm = _kokoro_call(text, voice, max(timeout, KOKORO_TIMEOUT))
        last_model = "kokoro"
        if use_cache:
            _cache_put("kokoro", voice, text, pcm)
        return pcm, "kokoro", False

    if use_cache:
        for model in GEMINI_TTS_MODELS:
            hit = cache_get(model, voice, text)
            if hit:
                last_model = f"{model} (cache)"
                return hit, model, True

    key = _get_api_key()
    if not key:
        raise TtsError("no api key configured")

    errors: list[TtsError] = []
    now = time.time()
    for model in GEMINI_TTS_MODELS:
        with _cooldown_lock:
            until = _cooldown.get(model, 0)
        if until > now:
            errors.append(TtsError(f"{model}: quota cooldown", kind="quota",
                                   retry_after=int(until - now)))
            continue
        try:
            pcm = _call_model(model, key, text, voice, timeout)
        except TtsError as e:
            errors.append(e)
            if str(e).startswith("network:"):
                break   # no point trying other models offline
            continue
        last_model = model
        if use_cache:
            _cache_put(model, voice, text, pcm)
        return pcm, model, False

    if errors and all(e.kind == "quota" for e in errors):
        raise TtsError("all TTS models out of quota", kind="quota",
                       retry_after=min(e.retry_after for e in errors))
    raise TtsError("; ".join(str(e) for e in errors) or "no model available")


def synthesize(text: str, voice: str = DEFAULT_VOICE) -> Optional[bytes]:
    """Silent-fail wrapper. Returns L16 PCM bytes or None on any failure."""
    try:
        return synthesize_strict(text, voice)
    except TtsError:
        return None


# ── CLI for verification ────────────────────────────────────────────────────

def _cli() -> int:
    import argparse
    import sys

    p = argparse.ArgumentParser(
        description="Verify the TTS setup (DND_TTS_BACKEND: kokoro | assemblyai | gemini) for the DnD display companion.",
    )
    p.add_argument(
        "--test", action="store_true",
        help="Check key source + run a synthesis call. Writes nothing.",
    )
    p.add_argument(
        "--speak", action="store_true",
        help="Also play the synthesized audio via afplay (macOS).",
    )
    p.add_argument(
        "--text", default="Hello, narrator voice test. The torchlit hall awaits.",
        help="Override the default test phrase.",
    )
    p.add_argument(
        "--voice", default=DEFAULT_VOICE,
        help=f"Voice name (default: {DEFAULT_VOICE}). Valid: {sorted(VALID_VOICES)}",
    )
    args = p.parse_args()

    if not args.test:
        p.print_help()
        return 0

    src = key_source()
    print(f"API key source: {src}")
    if key_missing():
        if BACKEND == "assemblyai":
            print(f"  → no key found. Set ASSEMBLYAI_API_KEY or put it in {ASSEMBLYAI_KEY_FILE}.")
        else:
            print("  → no key found. See docs/SKILL-tts.md to configure one.")
        return 2

    print(f"Backend: {BACKEND}")
    if BACKEND == "assemblyai":
        print(f"Used today: {usage_today()} of {daily_cap() or 'unlimited'} characters")
    if BACKEND == "gemini":
        print(f"Models (in order): {', '.join(GEMINI_TTS_MODELS)}")
    print(f"Voice: {args.voice}")
    print(f"Text:  {args.text!r}")
    print("Calling TTS…")
    try:
        # --test checks the key and the API, so it never answers from cache.
        pcm = synthesize_strict(args.text, args.voice, use_cache=False)
    except TtsError as e:
        print(f"  FAIL ({e.kind}): {e}")
        return 1

    print(f"  OK via {last_model} — {len(pcm)} bytes of L16 PCM (24 kHz mono).")

    if args.speak:
        import struct
        import subprocess
        import tempfile

        sample_rate = 24000
        n_samples = len(pcm) // 2
        byte_rate = sample_rate * 2
        wav_header = (
            b"RIFF"
            + struct.pack("<I", 36 + len(pcm))
            + b"WAVE"
            + b"fmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, byte_rate, 2, 16)
            + b"data"
            + struct.pack("<I", len(pcm))
        )
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(wav_header + pcm)
            wav_path = f.name
        print(f"  Playing via afplay: {wav_path}")
        try:
            subprocess.run(["afplay", wav_path], check=False)
        except FileNotFoundError:
            print("  (afplay not found — non-macOS? PCM file kept at the path above.)")
            return 0
        os.unlink(wav_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
