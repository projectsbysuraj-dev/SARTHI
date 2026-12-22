"""Speech recognition and ElevenLabs speech synthesis with optional-dependency safety."""
from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# A practical, readable subset-map covering standard Devanagari Hindi syllables.
# Transliteration is deterministic and dependency-free; proper nouns may need correction.
_CONSONANTS = {
    "क":"k", "ख":"kh", "ग":"g", "घ":"gh", "ङ":"ng", "च":"ch", "छ":"chh", "ज":"j", "झ":"jh", "ञ":"ny",
    "ट":"t", "ठ":"th", "ड":"d", "ढ":"dh", "ण":"n", "त":"t", "थ":"th", "द":"d", "ध":"dh", "न":"n",
    "प":"p", "फ":"ph", "ब":"b", "भ":"bh", "म":"m", "य":"y", "र":"r", "ल":"l", "व":"v", "श":"sh", "ष":"sh", "स":"s", "ह":"h",
    "क्ष":"ksh", "त्र":"tr", "ज्ञ":"gy", "ड़":"r", "ढ़":"rh", "क़":"q", "ख़":"kh", "ग़":"gh", "ज़":"z", "फ़":"f", "ऑ":"ऑ",
}
_VOWEL_SIGNS = {"ा":"aa", "ि":"i", "ी":"ee", "ु":"u", "ू":"oo", "ृ":"ri", "े":"e", "ै":"ai", "ो":"o", "ौ":"au", "ॅ":"e", "ॉ":"ॉ"}
_INDEPENDENT_VOWELS = {"अ":"a", "आ":"aa", "इ":"i", "ई":"ee", "उ":"u", "ऊ":"oo", "ऋ":"ri", "ए":"e", "ऐ":"ai", "ओ":"o", "औ":"au", "ऑ":"ॉ", "ॲ":"e"}
_DIACRITICS = {"ं":"n", "ँ":"n", "ः":"h", "़":"", "्":"", "़":""}
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def devanagari_to_roman(text: str) -> str:
    """Transliterate Hindi Devanagari into approachable Roman Hindi."""
    text = (text or "").translate(_DIGITS)
    # Handle common conjuncts before single characters.
    for source, target in (("क्ष", "ksh"), ("त्र", "tr"), ("ज्ञ", "gy"), ("श्र", "shr")):
        text = text.replace(source, target + "\u200b")
    out: list[str] = []
    i = 0
    chars = list(text)
    while i < len(chars):
        ch = chars[i]
        if ch.isspace() or ch in ",.!?;:-()[]{}'\"/\\@#$%&*+=_`~":
            out.append(ch)
            i += 1
            continue
        if ch == "\u200b":
            i += 1
            continue
        # Longest-match consonant clusters before single-codepoint consonants.
        matched_cluster = next(((cluster, roman) for cluster, roman in (("क्ष", "ksh"), ("त्र", "tr"), ("ज्ञ", "gy"), ("श्र", "shr")) if text.startswith(cluster, i)), None)
        if matched_cluster:
            cluster, roman = matched_cluster
            out.append(roman)
            i += len(cluster)
            continue
        if ch in _INDEPENDENT_VOWELS:
            out.append(_INDEPENDENT_VOWELS[ch])
            i += 1
            continue
        if ch in _CONSONANTS:
            base = _CONSONANTS[ch]
            i += 1
            vowel_added = False
            while i < len(chars) and chars[i] in _DIACRITICS:
                if chars[i] == "्":
                    i += 1
                    vowel_added = True  # virama suppresses inherent a
                    break
                if chars[i] in ("ं", "ँ"):
                    base += "n"
                elif chars[i] == "ः":
                    base += "h"
                i += 1
            if not vowel_added and i < len(chars) and chars[i] in _VOWEL_SIGNS:
                base += _VOWEL_SIGNS[chars[i]]
                i += 1
            elif not vowel_added:
                base += "a"
            out.append(base)
            continue
        if ch in _VOWEL_SIGNS:
            out.append(_VOWEL_SIGNS[ch])
            i += 1
            continue
        if ch in _DIACRITICS:
            if ch in ("ं", "ँ"):
                out.append("n")
            elif ch == "ः":
                out.append("h")
            i += 1
            continue
        if "\u0900" <= ch <= "\u097f":
            # Unknown Devanagari mark: preserve rather than silently discard.
            out.append(ch)
        else:
            out.append(ch)
        i += 1
    # Normalize accidental duplicate spacing only; keep user punctuation.
    return "".join(out).replace("\u200b", "")


class VoiceSystem:
    def __init__(self) -> None:
        self.recognition_available = False
        self.synthesis_available = False
        self._sr = None
        self._recognizer = None
        self._microphone = None
        self._eleven = None
        self._pygame = None
        self._pyttsx3 = None
        self._stop_event = threading.Event()
        self._speech_lock = threading.RLock()
        self._speaking = False
        self.last_error = ""
        self._init_stt()
        self._init_tts()

    def _init_stt(self) -> None:
        try:
            import speech_recognition as sr
            self._sr = sr
            self._recognizer = sr.Recognizer()
            self._recognizer.dynamic_energy_threshold = True
            self._recognizer.pause_threshold = 0.7
            # Probe microphone availability but tolerate absent hardware.
            try:
                self._microphone = sr.Microphone
                with sr.Microphone() as source:
                    self._recognizer.adjust_for_ambient_noise(source, duration=0.25)
                self.recognition_available = True
            except Exception as exc:
                self.last_error = f"Microphone unavailable: {exc}"
                log.debug("STT imported but microphone unavailable: %s", exc, exc_info=True)
                self.recognition_available = False
        except Exception as exc:
            self.last_error = f"Speech recognition unavailable: {exc}"
            log.debug("STT dependency unavailable: %s", exc, exc_info=True)

    def listen_and_recognize(self, timeout: float = 5.0, phrase_time_limit: float = 12.0) -> str | None:
        """Return recognized text, '' for silence/unintelligible speech, None on device/API error."""
        if self._sr is None or self._recognizer is None:
            self.last_error = "SpeechRecognition is not installed."
            return None
        try:
            with self._sr.Microphone() as source:
                log.debug("Listening for voice input")
                try:
                    audio = self._recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_time_limit)
                except self._sr.WaitTimeoutError:
                    return ""
            try:
                text = self._recognizer.recognize_google(audio, language="en-IN")
                if text.strip():
                    log.debug("STT en-IN: %s", text)
                    return text.strip()
            except self._sr.UnknownValueError:
                log.debug("en-IN could not understand audio; retrying hi-IN")
            except self._sr.RequestError as exc:
                self.last_error = f"Speech service error: {exc}"
                log.debug("STT request failure: %s", exc, exc_info=True)
                return None
            try:
                hindi = self._recognizer.recognize_google(audio, language="hi-IN")
                converted = devanagari_to_roman(hindi).strip()
                log.debug("STT hi-IN: %s => %s", hindi, converted)
                return converted
            except self._sr.UnknownValueError:
                return ""
            except self._sr.RequestError as exc:
                self.last_error = f"Hindi speech service error: {exc}"
                log.debug("Hindi STT request failure: %s", exc, exc_info=True)
                return None
        except Exception as exc:
            self.last_error = f"Microphone error: {exc}"
            log.debug("listen_and_recognize failed: %s", exc, exc_info=True)
            return None

    def _init_tts(self) -> None:
        # Offline Windows speech is the reliable fallback when ElevenLabs is out of
        # quota (401/402) or not configured. It needs no API key or internet.
        try:
            import pyttsx3
            self._pyttsx3 = pyttsx3
            self.synthesis_available = True
        except Exception:
            self._pyttsx3 = None
        self.eleven_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
        self.voice_ids = [v.strip() for v in os.getenv("ELEVENLABS_VOICE_IDS", "21m00Tcm4TlvDq8ikWAM,EXAVITQu4vr4xnSDxMaL,AZnzlk1XvdvUeBnXmlld").split(",") if v.strip()]
        self.models = ["eleven_turbo_v2_5", "eleven_flash_v2_5", "eleven_multilingual_v2"]
        if not self.eleven_key:
            log.debug("ElevenLabs key not configured; using offline TTS if available")
            return
        try:
            from elevenlabs.client import ElevenLabs
            import pygame
            self._eleven = ElevenLabs(api_key=self.eleven_key, timeout=25)
            self._pygame = pygame
            self.synthesis_available = True
        except Exception as exc:
            self.last_error = f"ElevenLabs unavailable: {exc}"
            log.debug("ElevenLabs setup failed; offline TTS remains available: %s", exc, exc_info=True)
            log.debug("TTS setup failed: %s", exc, exc_info=True)

    def speak(self, text: str) -> bool:
        text = (text or "").strip()
        if not text or not self.synthesis_available:
            return False
        with self._speech_lock:
            self._stop_event.clear()
            self._speaking = True
            temp_path = ""
            try:
                audio_bytes = self._generate_audio(text) if self._eleven else b""
                if not audio_bytes:
                    if self._pyttsx3:
                        # SAPI is local and starts speaking immediately; don't wait for API retries.
                        engine = self._pyttsx3.init()
                        try:
                            engine.setProperty("rate", int(os.getenv("SAARTHI_TTS_RATE", "185")))
                            engine.say(text)
                            engine.runAndWait()
                        finally:
                            try:
                                engine.stop()
                            except Exception:
                                pass
                        return True
                    return False
                fd, temp_path = tempfile.mkstemp(prefix="saarthi_tts_", suffix=".mp3")
                os.close(fd)
                Path(temp_path).write_bytes(audio_bytes)
                pygame = self._pygame
                try:
                    if pygame.mixer.get_init():
                        pygame.mixer.music.stop()
                        pygame.mixer.quit()
                except Exception:
                    log.debug("Mixer cleanup before init was unavailable", exc_info=True)
                pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=1024)
                pygame.mixer.music.load(temp_path)
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy() and not self._stop_event.wait(0.08):
                    pass
                if self._stop_event.is_set():
                    pygame.mixer.music.stop()
                return True
            except Exception as exc:
                self.last_error = f"Speech playback failed: {exc}"
                log.debug("TTS playback failed: %s", exc, exc_info=True)
                return False
            finally:
                try:
                    if self._pygame and self._pygame.mixer.get_init():
                        self._pygame.mixer.music.stop()
                        self._pygame.mixer.quit()
                except Exception:
                    log.debug("Mixer shutdown failed", exc_info=True)
                if temp_path:
                    try:
                        os.remove(temp_path)
                    except OSError:
                        log.debug("Could not remove TTS tempfile %s", temp_path, exc_info=True)
                self._speaking = False

    def _generate_audio(self, text: str) -> bytes:
        if not self._eleven:
            return b""
        for voice_id in self.voice_ids:
            for model_id in self.models:
                try:
                    response = self._eleven.text_to_speech.convert(
                        voice_id=voice_id,
                        text=text[:4500],
                        model_id=model_id,
                        output_format="mp3_44100_128",
                    )
                    if isinstance(response, (bytes, bytearray)):
                        return bytes(response)
                    chunks = []
                    for chunk in response:
                        if isinstance(chunk, (bytes, bytearray)):
                            chunks.append(bytes(chunk))
                    result = b"".join(chunks)
                    if result:
                        return result
                except Exception as exc:
                    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
                    log.debug("ElevenLabs failed voice=%s model=%s status=%s: %s", voice_id, model_id, status, exc, exc_info=True)
                    # Try next voice on quota/payment/voice access errors, and next model for other failures.
                    if status in (401, 402, 403, 404, 429):
                        # Auth/quota/plan failures apply to the account, not the next voice.
                        self.last_error = f"ElevenLabs unavailable (HTTP {status}); using offline speech."
                        return b""
        self.last_error = "No configured ElevenLabs voice/model could generate audio."
        return b""

    def stop_speaking(self) -> None:
        self._stop_event.set()
        try:
            if self._pygame and self._pygame.mixer.get_init():
                self._pygame.mixer.music.stop()
        except Exception:
            log.debug("stop_speaking mixer operation failed", exc_info=True)

    @property
    def is_speaking(self) -> bool:
        return self._speaking
