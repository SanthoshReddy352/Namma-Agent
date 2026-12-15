"""Phase 22.5: Indian-language voice — speech in and out for Hindi, Kannada, Tamil, Telugu,
Malayalam, Marathi, Bengali, Gujarati, Urdu and Indian English, including code-mixed speech
("Kanglish", "Hinglish").

* Speech out: Microsoft's neural voices through ``edge-tts`` (no key; the text goes to
  Microsoft's online read-aloud service). Returns MP3.
* Speech in: Whisper large-v3 on any OpenAI-compatible endpoint; the default is Groq with
  ``GROQ_API_KEY``. A language hint when the owner picked one; with "auto" Whisper detects
  it, and a short prompt tells it that English words mixed into Indian-language speech
  should stay in English.

Config (``voice.indic`` in user_config.yaml):

    voice:
      tts_engine: indic            # read-aloud through these voices
      stt_engine: indic            # dictation through Whisper
      language: kn                 # kn | hi | ta | te | ml | mr | bn | gu | ur | en-IN | auto
      indic:
        stt_key_env: GROQ_API_KEY
        stt_base_url: https://api.groq.com/openai/v1
        stt_model: whisper-large-v3
        voice_gender: female       # female | male
"""
from __future__ import annotations

import asyncio
import io
import os
import re
from typing import Optional

from namma_agent.core.logger import logger

LANGUAGES = {
    "auto": "Detect (code-mixed is fine)",
    "en-IN": "English (India)", "hi": "हिन्दी Hindi", "kn": "ಕನ್ನಡ Kannada", "ta": "தமிழ் Tamil",
    "te": "తెలుగు Telugu", "ml": "മലയാളം Malayalam", "mr": "मराठी Marathi", "bn": "বাংলা Bengali",
    "gu": "ગુજરાતી Gujarati", "ur": "اردو Urdu",
}

#: edge-tts voices per language: (female, male). Checked against edge-tts's list 2026-12-15.
VOICES = {
    "en-IN": ("en-IN-NeerjaNeural", "en-IN-PrabhatNeural"),
    "hi": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"),
    "kn": ("kn-IN-SapnaNeural", "kn-IN-GaganNeural"),
    "ta": ("ta-IN-PallaviNeural", "ta-IN-ValluvarNeural"),
    "te": ("te-IN-ShrutiNeural", "te-IN-MohanNeural"),
    "ml": ("ml-IN-SobhanaNeural", "ml-IN-MidhunNeural"),
    "mr": ("mr-IN-AarohiNeural", "mr-IN-ManoharNeural"),
    "bn": ("bn-IN-TanishaaNeural", "bn-IN-BashkarNeural"),
    "gu": ("gu-IN-DhwaniNeural", "gu-IN-NiranjanNeural"),
    "ur": ("ur-IN-GulNeural", "ur-IN-SalmanNeural"),
}

#: Whisper's language codes (it takes ISO 639-1).
WHISPER_LANG = {"en-IN": "en", "hi": "hi", "kn": "kn", "ta": "ta", "te": "te", "ml": "ml", "mr": "mr",
                "bn": "bn", "gu": "gu", "ur": "ur"}

MIXED_PROMPT = ("The speaker may mix English words into an Indian language. Keep English words in English "
                "and the rest in its own script.")

#: Whisper follows the style of its prompt, so each language's prompt is a short code-mixed sentence in
#: that language's script with English words left in English. With an English-only prompt Whisper
#: translated Kannada speech into English; with these it writes "ನಾಳೆ meeting ಇದೆ, please remind me at 9."
LANG_PROMPTS = {
    "kn": "ನಮಸ್ಕಾರ, ನಾಳೆ office ಗೆ ಹೋಗಬೇಕು. Meeting ಎಷ್ಟು ಗಂಟೆಗೆ?",
    "hi": "नमस्ते, कल office जाना है। Meeting कितने बजे है?",
    "ta": "வணக்கம், நாளைக்கு office போகணும். Meeting எத்தனை மணிக்கு?",
    "te": "నమస్కారం, రేపు office కి వెళ్ళాలి. Meeting ఎన్ని గంటలకి?",
    "ml": "നമസ്കാരം, നാളെ office ൽ പോകണം. Meeting എത്ര മണിക്കാണ്?",
    "mr": "नमस्कार, उद्या office ला जायचं आहे. Meeting किती वाजता आहे?",
    "bn": "নমস্কার, কাল office যেতে হবে। Meeting কটায়?",
    "gu": "નમસ્તે, કાલે office જવાનું છે. Meeting કેટલા વાગ્યે છે?",
    "ur": "السلام علیکم، کل office جانا ہے۔ Meeting کتنے بجے ہے؟",
}

MAX_TTS_CHARS = 4000


class IndicVoiceError(RuntimeError):
    pass


def _cfg(config: Optional[dict]) -> dict:
    if config is None:
        from namma_agent.config import load_config
        config = load_config()
    return ((config.get("voice") or {}).get("indic")) or {}


def detect_language(text: str) -> str:
    """The language a text is written in, from its script (for read-aloud on "auto")."""
    ranges = [("kn", 0x0C80, 0x0CFF), ("ta", 0x0B80, 0x0BFF), ("te", 0x0C00, 0x0C7F), ("ml", 0x0D00, 0x0D7F),
              ("bn", 0x0980, 0x09FF), ("gu", 0x0A80, 0x0AFF), ("hi", 0x0900, 0x097F), ("ur", 0x0600, 0x06FF)]
    counts = {code: 0 for code, _, _ in ranges}
    for ch in text:
        o = ord(ch)
        for code, lo, hi in ranges:
            if lo <= o <= hi:
                counts[code] += 1
                break
    best = max(counts, key=counts.get)
    return best if counts[best] >= 3 else "en-IN"


def voice_for(language: str, gender: str = "female", text: str = "") -> str:
    lang = language if language in VOICES else (detect_language(text) if language in ("", "auto") else "en-IN")
    f, m = VOICES.get(lang, VOICES["en-IN"])
    return m if gender == "male" else f


def synthesize(text: str, language: str = "auto", gender: str = "female", rate: int = 0) -> bytes:
    """Text → MP3 bytes in an Indian-language neural voice."""
    text = (text or "").strip()[:MAX_TTS_CHARS]
    if not text:
        raise IndicVoiceError("Nothing to read aloud.")
    try:
        import edge_tts
    except ImportError as exc:
        raise IndicVoiceError("Indian-language voices need edge-tts: pip install edge-tts") from exc
    voice = voice_for(language, gender, text)
    pct = max(-50, min(50, int(rate or 0) * 5))

    async def run() -> bytes:
        buf = bytearray()
        async for chunk in edge_tts.Communicate(text, voice, rate=f"{pct:+d}%").stream():
            if chunk["type"] == "audio":
                buf.extend(chunk["data"])
        return bytes(buf)
    try:
        audio = asyncio.run(run())
    except RuntimeError:
        # Already inside an event loop (shouldn't happen from the API's thread): use a new one.
        loop = asyncio.new_event_loop()
        try:
            audio = loop.run_until_complete(run())
        finally:
            loop.close()
    except Exception as exc:  # noqa: BLE001 — network, service change
        logger.warning("[voice] edge-tts failed: %s", exc)
        raise IndicVoiceError("The Indian-language voice service couldn't be reached.") from exc
    if not audio:
        raise IndicVoiceError("The Indian-language voice service returned no audio.")
    return audio


def stt_configured(config: Optional[dict] = None) -> bool:
    return bool(os.environ.get(_cfg(config).get("stt_key_env", "GROQ_API_KEY"), ""))


def transcribe(audio: bytes, language: str = "auto", config: Optional[dict] = None,
               filename: str = "speech.wav") -> dict:
    """Audio bytes (WAV, MP3, WebM…) → {"text", "engine", "language"}."""
    if not audio:
        raise IndicVoiceError("No audio was received.")
    cfg = _cfg(config)
    key = os.environ.get(cfg.get("stt_key_env", "GROQ_API_KEY"), "")
    if not key:
        raise IndicVoiceError(f"Indian-language dictation needs {cfg.get('stt_key_env', 'GROQ_API_KEY')} in .env "
                              "(a free Groq key works).")
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover
        raise IndicVoiceError("Indian-language dictation needs the openai package.") from exc
    client = OpenAI(api_key=key, base_url=cfg.get("stt_base_url") or "https://api.groq.com/openai/v1")
    kw = {"model": cfg.get("stt_model") or "whisper-large-v3", "prompt": LANG_PROMPTS.get(language, MIXED_PROMPT)}
    lang = WHISPER_LANG.get(language)
    if lang:
        kw["language"] = lang
    f = io.BytesIO(audio)
    f.name = filename
    try:
        res = client.audio.transcriptions.create(file=f, response_format="verbose_json", **kw)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[voice] Indic transcription failed: %s", exc)
        raise IndicVoiceError("The transcription service couldn't process that recording.") from exc
    text = spoken_text(res, kw["prompt"])
    detected = getattr(res, "language", "") or lang or ""
    return {"text": text, "engine": "indic", "language": detected}


def _field(obj, name, default=None):
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", " ", text.casefold()).strip()


def spoken_text(res, prompt: str = "") -> str:
    """The transcript without what Whisper makes up when there's no speech.

    On near-silence Whisper invents a sentence, often one echoing its prompt. Its own rule
    drops a segment when ``no_speech_prob`` > 0.6 and ``avg_logprob`` < -1; a segment that is
    only punctuation, or whose words mostly come from the prompt, is dropped as well. (Groq's
    ``no_speech_prob`` is weak: 0.2–0.4 on pure silence. The voice orb's speech check, which
    never sends a recording without 250 ms of speech, is the main guard.)"""
    segments = _field(res, "segments") or []
    if not segments:
        text = (_field(res, "text", "") or "").strip()
        return text if _norm(text) else ""
    prompt_words = set(_norm(prompt).split())
    kept = []
    for seg in segments:
        text = (_field(seg, "text", "") or "").strip()
        if not _norm(text):          # " ." — what a click turns into
            continue
        silent = (_field(seg, "no_speech_prob", 0) or 0) > 0.6 and (_field(seg, "avg_logprob", 0) or 0) < -1.0
        words = _norm(text).split()
        echo = len(words) >= 3 and prompt_words and sum(w in prompt_words for w in words) / len(words) >= 0.7
        if not (silent or echo):
            kept.append(text)
    return " ".join(kept).strip()
