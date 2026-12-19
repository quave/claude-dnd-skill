"""Narrator TTS via Gemini Flash TTS (Google AI Studio API key).

Server-side wrapper called by /tts in dnd-display-app.py. Reads the API key
from DND_TTS_KEY env var → GEMINI_API_KEY env var → ~/.config/claude-dnd/tts.key
(in that order). Returns None on any failure so the caller can silently
degrade to text-only narration.

stdlib only — no requests, no google-cloud-sdk, no dependencies.
Setup walkthrough: docs/SKILL-tts.md.

Synthesized clips are cached on disk, keyed by a hash of (voice, model,
text), so replaying a block plays the saved clip instead of spending the
user's Gemini quota on the same request again. The cache is bounded
(DND_TTS_CACHE_MB, default 200) and evicts least-recently-played clips.
DND_TTS_CACHE_DIR moves it; DND_TTS_CACHE_MB=0 turns it off.

Fork (pale-tithe)
=================
This file is upstream's, plus two more backends chosen with DND_TTS_BACKEND:
"kokoro" (this fork's default), "assemblyai" or "gemini". There is no
automatic fallback between backends. The Gemini path and the clip cache are
upstream's code, untouched; the cache serves all three backends, and its
default bound here is 200 MB. Everything else the fork adds sits in the two
sections marked "Fork", so an upstream merge stays small.

kokoro: POSTs to a local Kokoro server (DND_KOKORO_URL, default
http://127.0.0.1:8765). No API key, no quota. An optional `## Pronunciation`
table (| Name | IPA | Say |) in the campaign's world.md rewrites names to
Kokoro's `[Name](/IPA/)` markup before synthesis.

assemblyai: one buffered POST to AssemblyAI's /v1/speech (DND_ASSEMBLYAI_URL,
default https://tts.us.assemblyai.com). Key from the ASSEMBLYAI_API_KEY env
var, then ~/.config/claude-dnd/assemblyai.key; it only ever goes into the
Authorization header. Billed per character: a per-day count lives in
tts-usage.json in the runtime folder (beside the cache when DND_TTS_CACHE_DIR
moves it), with a soft cap (DND_ASSEMBLYAI_DAILY_CHARS, default 60000, 0 =
off) checked after the cache lookup. Names are respelled from the `Say` column
of the `## Pronunciation` table (the service takes no IPA or SSML).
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
    import fcntl   # POSIX: lock the AssemblyAI usage file across processes
except ImportError:
    fcntl = None   # type: ignore

# ── Configuration ───────────────────────────────────────────────────────────

GEMINI_TTS_MODEL = "gemini-3.8-flash-tts"
GEMINI_TTS_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_TTS_MODEL}:generateContent"
)

KEY_FILE = Path.home() / ".config" / "claude-dnd" / "tts.key"

# Curated 9-voice catalog. The full Gemini API exposes 30 voices; this
# subset keeps the per-block dropdown scannable. Extend VALID_VOICES and
# the matching arrays in display/templates/index.html if you want the
# full catalog.
VALID_VOICES = frozenset({
    # Male
    "Charon", "Enceladus", "Fenrir", "Umbriel",
    # Female
    "Aoede", "Gacrux", "Kore", "Vindemiatrix", "Zephyr",
})
DEFAULT_VOICE = "Enceladus"

# Gemini Flash TTS responses degrade in latency past this point and may
# truncate. Bigger blocks should be chunked by the caller; the narration
# path naturally chunks at block flush.
MAX_TEXT_CHARS = 2000

# Request timeout — Gemini Flash TTS typical latency is 1-3s; we give it
# substantial headroom for cold-start or transient slowness.
DEFAULT_TIMEOUT = 30.0


# ── Fork: backend switch and voices ─────────────────────────────────────────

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

ASSEMBLYAI_KEY_FILE = Path.home() / ".config" / "claude-dnd" / "assemblyai.key"

# The page's voice menu lists the active backend's voices by gender
# (VOICES_FEMALE / VOICES_MALE). Gemini's are upstream's VALID_VOICES above.
GEMINI_VOICES_MALE = ["Charon", "Enceladus", "Fenrir", "Umbriel"]
GEMINI_VOICES_FEMALE = ["Aoede", "Gacrux", "Kore", "Vindemiatrix", "Zephyr"]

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
    VOICES_FEMALE, VOICES_MALE = GEMINI_VOICES_FEMALE, GEMINI_VOICES_MALE
if BACKEND != "gemini":
    VALID_VOICES = frozenset(VOICES_FEMALE + VOICES_MALE)


# ── Clip cache ──────────────────────────────────────────────────────────────

DEFAULT_CACHE_MB = 200   # fork: upstream's default is 64


def cache_dir() -> Path:
    raw = os.environ.get("DND_TTS_CACHE_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".cache" / "claude-dnd" / "tts"


def _cache_limit_bytes() -> int:
    try:
        mb = float(os.environ.get("DND_TTS_CACHE_MB", DEFAULT_CACHE_MB))
    except ValueError:
        mb = DEFAULT_CACHE_MB
    return max(0, int(mb * 1024 * 1024))


def cache_key(voice: str, text: str, model: str = GEMINI_TTS_MODEL) -> str:
    """Hash of everything that changes the audio. The text is never a filename."""
    h = hashlib.sha256()
    for part in (voice, model, text):
        h.update(part.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def cache_get(key: str) -> Optional[bytes]:
    if _cache_limit_bytes() <= 0:
        return None
    p = cache_dir() / f"{key}.pcm"
    try:
        data = p.read_bytes()
    except OSError:
        return None
    if not data:
        return None
    try:
        os.utime(p, None)   # mark as recently played, for eviction order
    except OSError:
        pass
    return data


def cache_put(key: str, pcm: bytes) -> None:
    """Store a clip, then evict least-recently-played clips over the bound.

    Best effort: a cache that cannot be written costs a re-synthesis later,
    never the narration now.
    """
    limit = _cache_limit_bytes()
    if limit <= 0 or not pcm or len(pcm) > limit:
        return
    d = cache_dir()
    # Fork: a temp name of this writer's own. Two devices playing the same
    # uncached block write the same key at once, and with a shared name one
    # rename could publish the other's half-written file.
    tmp = d / f".{key}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        d.mkdir(parents=True, exist_ok=True)
        try:
            tmp.write_bytes(pcm)
            os.replace(tmp, d / f"{key}.pcm")
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        clips = sorted(d.glob("*.pcm"), key=lambda f: f.stat().st_mtime)
        total = sum(f.stat().st_size for f in clips)
        for f in clips:
            if total <= limit:
                break
            total -= f.stat().st_size
            f.unlink()
    except OSError:
        pass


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
    Fork: Kokoro needs no key, so it is never "unset"; AssemblyAI says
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
    """Fork: True when the active backend needs a key and none is configured."""
    return key_source().endswith("unset")


# ── Synthesis ───────────────────────────────────────────────────────────────

class TtsError(Exception):
    """Raised by synthesize_strict; caught by synthesize to fail silently.

    Fork: .kind is "down" when the Kokoro server or AssemblyAI can't be
    reached, "quota" for AssemblyAI's HTTP 402/429 and its daily cap, else
    "error" (every Gemini failure). AssemblyAI errors also carry .reason (the
    short X-TTS-Reason the phone shows), .status (the HTTP status /tts answers
    with) and .retry_after; none of them ever contains the key.
    """

    def __init__(self, msg: str = "", kind: str = "error", retry_after: int = 0,
                 reason: str = "", status: int = 502):
        super().__init__(msg)
        self.kind = kind
        self.retry_after = retry_after
        self.reason = reason
        self.status = status


def _as_pcm(audio: bytes) -> bytes:
    """Raw L16 PCM from what the API returned.

    The 2.5 preview model returned bare PCM; the 3.8 models return a complete
    WAV file on unary requests. The player and the clip cache both expect
    bare 24 kHz mono 16-bit PCM, so a WAV is unwrapped to its data chunk and
    any other format is refused rather than played as noise.
    """
    if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        return audio
    pos, fmt_ok = 12, False
    while pos + 8 <= len(audio):
        cid = audio[pos:pos + 4]
        size = int.from_bytes(audio[pos + 4:pos + 8], "little")
        body = audio[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            fmt, channels = (int.from_bytes(body[i:i + 2], "little") for i in (0, 2))
            rate = int.from_bytes(body[4:8], "little")
            bits = int.from_bytes(body[14:16], "little")
            if (fmt, channels, rate, bits) != (1, 1, 24000, 16):
                raise TtsError(f"unexpected wav format {fmt}/{channels}ch/{rate}Hz/{bits}bit")
            fmt_ok = True
        elif cid == b"data":
            if not fmt_ok:
                raise TtsError("wav data before fmt")
            return body
        pos += 8 + size + (size & 1)
    raise TtsError("wav without a data chunk")


def synthesize_strict(
    text: str,
    voice: str = DEFAULT_VOICE,
    timeout: float = DEFAULT_TIMEOUT,
    use_cache: bool = True,
) -> bytes:
    """Call Gemini Flash TTS and return raw L16 PCM bytes (24 kHz mono).

    Raises TtsError for any failure. Use synthesize() for the silent-fail path.
    """
    if BACKEND != "gemini":   # fork: Kokoro and AssemblyAI, see synthesize_info
        return synthesize_info(text, voice, timeout, use_cache)[0]

    key = _get_api_key()
    if not key:
        raise TtsError("no api key configured")

    text = (text or "").strip()
    if not text:
        raise TtsError("empty text")
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]

    if voice not in VALID_VOICES:
        voice = DEFAULT_VOICE

    key_hash = cache_key(voice, text)
    cached = cache_get(key_hash) if use_cache else None
    if cached is not None:
        return cached

    body = {
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": voice}
                }
            },
        },
    }
    body_bytes = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(
        GEMINI_TTS_URL,
        data=body_bytes,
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
                raise TtsError(f"http {resp.status}")
            raw = resp.read()
    except urllib.error.HTTPError as e:
        snippet = ""
        try:
            snippet = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        # Fork: an error body can echo the key back; never repeat it. Masked
        # before the cut to 200 characters, so a key across the cut is whole.
        raise TtsError(f"http {e.code}: {snippet.replace(key, '***')[:200]}") from e
    except urllib.error.URLError as e:
        raise TtsError(f"network: {e.reason}") from e
    except Exception as e:
        raise TtsError(f"unexpected: {e}") from e

    try:
        data = json.loads(raw)
        b64 = data["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as e:
        raise TtsError(f"bad response shape: {e}") from e

    try:
        pcm = _as_pcm(base64.b64decode(b64))
    except TtsError:
        raise
    except Exception as e:
        raise TtsError(f"bad base64: {e}") from e

    if not pcm:
        raise TtsError("empty pcm payload")
    cache_put(key_hash, pcm)
    return pcm


def synthesize(text: str, voice: str = DEFAULT_VOICE) -> Optional[bytes]:
    """Silent-fail wrapper. Returns L16 PCM bytes or None on any failure."""
    try:
        return synthesize_strict(text, voice)
    except TtsError:
        return None


# ── Fork: Kokoro and AssemblyAI backends ────────────────────────────────────
#
# Reached through synthesize_info (which /tts calls) and, for these two
# backends, through synthesize_strict. Nothing here runs for Gemini.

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
    """Normalise AssemblyAI audio (audio/L16;rate=N or audio/wav) to L16 mono 24 kHz."""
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
        # Little-endian, as asked for in the request (encoding pcm_s16le).
        return blob if (rate == SAMPLE_RATE and ch == 1) else _resample_mono16(blob, rate, ch)
    raise TtsError(f"unsupported audio mime {mime}")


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
    """tts-usage.json: in the runtime folder, or beside a moved cache."""
    raw = os.environ.get("DND_TTS_CACHE_DIR", "").strip()
    if raw:
        return Path(raw).expanduser().parent / "tts-usage.json"
    try:
        from runtime_paths import RT  # display/runtime_paths.py
        return Path(RT) / "tts-usage.json"
    except Exception:
        return Path(__file__).resolve().parent / "tts-usage.json"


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
            path.parent.mkdir(parents=True, exist_ok=True)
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


def synthesize_info(
    text: str,
    voice: str = DEFAULT_VOICE,
    timeout: float = DEFAULT_TIMEOUT,
    use_cache: bool = True,
    pron_file=None,
) -> tuple[bytes, str, bool]:
    """Like synthesize_strict, but returns (pcm, model, from_cache) for /tts.

    kokoro: applies pron_file's pronunciation table, then cache → server.
    Raises TtsError(kind="down") if the server can't be reached.
    assemblyai: respells names from pron_file's Say column, then cache → key →
    daily cap → API. A cache hit makes no call and ignores the cap. Raises
    TtsError with .reason/.status set (kind "quota" for 402/429/cap, "down"
    when unreachable).
    gemini: upstream's synthesize_strict, as it is; pron_file is not used.

    The cache key is upstream's cache_key(voice, text, model), with the backend
    in the model's place and the text as it is sent: editing the pronunciation
    table changes the key, so old audio is not replayed.
    """
    if BACKEND == "gemini":
        sent = (text or "").strip()[:MAX_TEXT_CHARS]
        v = voice if voice in VALID_VOICES else DEFAULT_VOICE
        cached = bool(use_cache and sent and _get_api_key()
                      and cache_get(cache_key(v, sent)) is not None)
        return synthesize_strict(text, voice, timeout, use_cache), GEMINI_TTS_MODEL, cached

    text = (text or "").strip()
    if not text:
        raise TtsError("empty text")
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
    if voice not in VALID_VOICES:
        voice = DEFAULT_VOICE

    if BACKEND == "assemblyai":
        text = apply_respelling(text, pron_file)
        key_hash = cache_key(voice, text, f"assemblyai/{ASSEMBLYAI_MODEL}")
        cached = cache_get(key_hash) if use_cache else None
        if cached is not None:
            return cached, "assemblyai", True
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
        if use_cache:
            cache_put(key_hash, pcm)
        return pcm, "assemblyai", False

    text = apply_pronunciation(text, pron_file)
    key_hash = cache_key(voice, text, "kokoro")
    cached = cache_get(key_hash) if use_cache else None
    if cached is not None:
        return cached, "kokoro", True
    pcm = _kokoro_call(text, voice, max(timeout, KOKORO_TIMEOUT))
    if use_cache:
        cache_put(key_hash, pcm)
    return pcm, "kokoro", False


# ── CLI for verification ────────────────────────────────────────────────────

def _cli() -> int:
    import argparse
    import sys

    p = argparse.ArgumentParser(
        description="Verify the TTS setup (DND_TTS_BACKEND: kokoro | assemblyai | gemini) "
                    "for the DnD display companion.",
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
        print(f"Model: {GEMINI_TTS_MODEL}")
    print(f"Voice: {args.voice}")
    print(f"Text:  {args.text!r}")
    print("Calling TTS…")
    try:
        # --test checks the key and the API, so it never answers from cache.
        pcm = synthesize_strict(args.text, args.voice, use_cache=False)
    except TtsError as e:
        print(f"  FAIL ({e.kind}): {e}")
        return 1

    print(f"  OK — received {len(pcm)} bytes of L16 PCM (24 kHz mono).")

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
