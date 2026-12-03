"""
core/voice_loop.py — v3.3

Fixes vs v3.2:
  - Whisper hallucination filter (ghost phrases + ultra-short utterances)
  - no_speech_threshold=0.7, condition_on_previous_text=False
  - Minimum-speech-duration gate (0.3s of real VAD-positive audio)
  - Stricter "stop" matching (start-of-sentence prefix)
  - Echo guard: mic skipped while TTS plays unless NEO_BARGE_IN=1
"""

import os

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import asyncio
import queue
import re
import threading
import time
from pathlib import Path
from typing import Optional


# ---------------------------------------------------------------------
# Whisper hallucination filter
# ---------------------------------------------------------------------

# Phrases whisper invents on silence — from YouTube caption training data
_GHOST_PHRASES = (
    "thank you for watching",
    "thanks for watching",
    "please subscribe",
    "subscribe to my channel",
    "like and subscribe",
    "see you in the next video",
    "see you next time",
    "subtitles by",
    "amara.org",
    "thanks for watching!",
    "thank you.",
    "thank you",
    "bye.",
    "you",
    "ご視聴ありがとうございました",
    "次の動画でお会いしましょう",
    "продолжение следует",
)

def _is_hallucination(text: str) -> bool:
    """Return True if whisper output is a known ghost phrase or too short to be real."""
    if not text:
        return True
    t = text.strip().lower().rstrip(".!?, ")
    if len(t) < 3:
        return True
    # Exact match or contained-in only (avoid dropping "thank you for watching the demo")
    for ghost in _GHOST_PHRASES:
        if t == ghost.rstrip(".!?, "):
            return True
        if t.startswith(ghost) and len(t) <= len(ghost) + 4:
            return True
    return False


# ---------------------------------------------------------------------
# TTS cleanup (unchanged)
# ---------------------------------------------------------------------

def _strip_for_voice(text) -> str:
    if text is None:
        return ""
    text = str(text)
    text = re.sub(r'\n*[^\w\s]*\[[^\]]*\]\s*$', '', text, flags=re.MULTILINE)
    text = re.sub(r'\n*Was this correct\?\s*\(yes/no\)\s*$', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\n*Sources:\s*.*$', '', text, flags=re.IGNORECASE | re.MULTILINE)
    text = re.sub(r'\n*Reasoning:\s*.*$', '', text, flags=re.IGNORECASE | re.MULTILINE)
    for _ in range(3):
        text = re.sub(r'\\boxed\{([^{}]*)\}', r'\1', text)
    text = re.sub(r'\\\[(.*?)\\\]', r'\1', text, flags=re.DOTALL)
    text = re.sub(r'\\\((.*?)\\\)', r'\1', text, flags=re.DOTALL)
    for _ in range(3):
        text = re.sub(r'\\(?:text|textrm|mathrm|mathbf|mathit|mbox|operatorname)\{([^{}]*)\}', r'\1', text)
    text = re.sub(r'\\(?:displaystyle|textstyle|scriptstyle)\s*', '', text)
    text = re.sub(r'\\frac\{([^{}]*)\}\{([^{}]*)\}', r'\1 over \2', text)
    text = re.sub(r'\\sqrt\{([^{}]*)\}', r'square root of \1', text)
    text = re.sub(r'\\pi\b', 'pi', text)
    text = re.sub(r'\\[a-zA-Z]+\s*', '', text)
    text = re.sub(r'\\[,;!]', ' ', text)
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


# ---------------------------------------------------------------------
# TTS backends (unchanged from v3.2)
# ---------------------------------------------------------------------

class KokoroTTS:
    def __init__(self, voice="af_sarah"):
        self.voice = voice
        self._kokoro = None
        self._sd = None

    def _load(self) -> bool:
        if self._kokoro is not None:
            return True
        try:
            from kokoro_onnx import Kokoro
            import sounddevice as sd
            model_dir = Path("C:/Neo AI/models/kokoro")
            model_path = model_dir / "kokoro-v0_19.onnx"
            voices_path = model_dir / "voices.bin"
            if not model_path.exists() or model_path.stat().st_size < 100 * 1024 * 1024:
                print(f"[Voice/Kokoro] Model missing or corrupt")
                return False
            self._kokoro = Kokoro(str(model_path), str(voices_path))
            self._sd = sd
            return True
        except Exception as e:
            print(f"[Voice/Kokoro] Init failed: {e}")
            return False

    def speak(self, text: str) -> bool:
        if not text or not self._load():
            return False
        try:
            samples, sample_rate = self._kokoro.create(
                _strip_for_voice(text), voice=self.voice, speed=1.0, lang="en-us")
            self._sd.play(samples, sample_rate)
            self._sd.wait()
            return True
        except Exception as e:
            print(f"[Voice/Kokoro] Speak failed: {e}")
            return False


class PiperTTS:
    def __init__(self, voice_path: Optional[Path] = None):
        self.voice_path = voice_path or Path("C:/Neo AI/models/piper/en_US-lessac-medium.onnx")
        self._voice = None
        self._sd = None

    def _load(self) -> bool:
        if self._voice is not None:
            return True
        if not self.voice_path.exists():
            return False
        try:
            from piper.voice import PiperVoice
            import sounddevice as sd
            self._voice = PiperVoice.load(str(self.voice_path))
            self._sd = sd
            return True
        except Exception as e:
            print(f"[Voice/Piper] Init failed: {e}")
            return False

    def speak(self, text: str) -> bool:
        if not text or not self._load():
            return False
        try:
            import io, wave
            import numpy as np
            clean = _strip_for_voice(text)
            if not clean:
                return False
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                self._voice.synthesize_wav(clean, wf)
            buf.seek(0)
            with wave.open(buf, "rb") as wf:
                sr = wf.getframerate()
                frames = wf.readframes(wf.getnframes())
                audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
            self._sd.play(audio, sr)
            self._sd.wait()
            return True
        except Exception as e:
            print(f"[Voice/Piper] Speak failed: {e}")
            return False


class Pyttsx3TTS:
    def speak(self, text: str) -> bool:
        clean = _strip_for_voice(text)
        if not clean:
            return False
        try:
            import pyttsx3
            e = pyttsx3.init()
            e.setProperty("rate", 175)
            e.say(clean)
            e.runAndWait()
            return True
        except Exception:
            return False


class TTSEngine:
    def __init__(self):
        self.kokoro = KokoroTTS()
        self.piper = PiperTTS()
        self.pyttsx3 = Pyttsx3TTS()

    def speak(self, text: str) -> None:
        if self.kokoro.speak(text):
            return
        if self.piper.speak(text):
            return
        self.pyttsx3.speak(text)


# ---------------------------------------------------------------------
# STT with hallucination filter
# ---------------------------------------------------------------------

class WhisperSTT:
    def __init__(self, model_size=None, compute_type="int8"):
        self.model_size = model_size or os.getenv("NEO_WHISPER_MODEL", "base")
        self.compute_type = compute_type
        self._model = None

    def _load(self) -> bool:
        if self._model is not None:
            return True
        try:
            from faster_whisper import WhisperModel
            print(f"[Voice/STT] Loading faster-whisper {self.model_size} ({self.compute_type})...")
            self._model = WhisperModel(
                self.model_size, device="cpu", compute_type=self.compute_type,
                cpu_threads=2, num_workers=1,
            )
            return True
        except Exception as e:
            print(f"[Voice/STT] Init failed: {e}")
            return False

    def transcribe_chunk(self, audio, sample_rate: int = 16000) -> str:
        if not self._load():
            return ""
        try:
            segments, _info = self._model.transcribe(
                audio,
                language="en",
                beam_size=1,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500},
                no_speech_threshold=0.7,
                condition_on_previous_text=False,
            )
            text = " ".join(s.text.strip() for s in segments).strip()
            if _is_hallucination(text):
                return ""
            return text

        except Exception as e:
            print(f"[Voice/STT] Transcribe failed: {e}")
            return self._assemblyai_fallback(audio, sample_rate)
        return ""

    def _assemblyai_fallback(self, audio, sample_rate: int = 16000) -> str:
        """Cloud STT when local whisper fails or returns hallucination."""
        key = os.getenv("ASSEMBLYAI_API_KEY", "").strip()
        if not key:
            return ""
        try:
            import assemblyai as aai
            import tempfile, wave
            import numpy as np
            aai.settings.api_key = key
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                with wave.open(f.name, "wb") as wf:
                    wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sample_rate)
                    wf.writeframes((audio * 32767).astype("int16").tobytes())
            transcriber = aai.Transcriber()
            result = transcriber.transcribe(f.name, config=aai.TranscriptionConfig(language_code="en"))
            try:
                os.remove(f.name)
            except Exception:
                pass
            if result.text and not _is_hallucination(result.text):
                print(f"[Voice/STT] AssemblyAI: {result.text[:80]}")
                return result.text
            return ""
        except Exception as e:
            print(f"[Voice/STT] AssemblyAI fallback: {e}")
            return ""
        except Exception as e:
            print(f"[Voice/STT] Transcribe failed: {e}")
            return ""


# ---------------------------------------------------------------------
# Wake word + VAD (unchanged)
# ---------------------------------------------------------------------

class WakeWord:
    def __init__(self, model_name="hey_jarvis"):
        self.model_name = model_name
        self._model = None

    def _load(self) -> bool:
        if self._model is not None:
            return True
        try:
            import openwakeword
            from openwakeword.model import Model
            models_dir = Path(openwakeword.__file__).parent / "resources" / "models"
            candidates = [
                models_dir / f"{self.model_name}.onnx",
                models_dir / f"{self.model_name}_v0.1.onnx",
            ]
            model_path = next((p for p in candidates if p.exists()), None)
            if model_path is None:
                return False
            self._model = Model(wakeword_models=[str(model_path)], inference_framework="onnx")
            return True
        except Exception as e:
            print(f"[Voice/Wake] Load failed: {e}")
            return False

    def detect(self, frame) -> bool:
        if not self._load():
            return False
        try:
            prediction = self._model.predict(frame)
            return any(score > 0.6 for score in prediction.values())  # raised from 0.5
        except Exception:
            return False


class SileroVAD:
    def __init__(self, threshold=0.5):
        self.threshold = threshold
        self._model = None
        self._utils = None

    def _load(self) -> bool:
        if self._model is not None:
            return True
        try:
            import torch
            self._model, self._utils = torch.hub.load(
                repo_or_dir="snakers4/silero-vad", model="silero_vad",
                force_reload=False, onnx=True)
            return True
        except Exception as e:
            print(f"[Voice/VAD] Load failed ({e}); using energy fallback")
            return False

    def is_speech(self, audio_chunk) -> bool:
        if not self._load():
            rms = float((audio_chunk * audio_chunk).mean() ** 0.5)
            return rms > 0.02
        try:
            import torch
            tensor = torch.from_numpy(audio_chunk).float()
            prob = self._model(tensor, 16000).item()
            return prob >= self.threshold
        except Exception:
            return False


# ---------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------

class VoiceLoop:
    def __init__(self, brain, agent_core=None):
        self.brain = brain
        self.agent_core = agent_core

        self.wake_enabled = os.getenv("NEO_WAKE", "").strip() in ("1", "true", "yes")
        self.wake_word = os.getenv("NEO_WAKE_WORD", "hey_jarvis")
        self.barge_in = os.getenv("NEO_BARGE_IN", "").strip() in ("1", "true", "yes")
        try:
            self.vad_threshold = float(os.getenv("NEO_VAD_THRESHOLD", "0.5"))
        except ValueError:
            self.vad_threshold = 0.5

        self.tts = TTSEngine()
        self.stt = WhisperSTT(compute_type="int8")
        self.wake = WakeWord(self.wake_word) if self.wake_enabled else None
        self.vad = SileroVAD(self.vad_threshold)

        self._running = False
        self._interrupted = False
        self._talking = False

    def _run_brain(self, text: str) -> str:
        try:
            result = self.brain.respond(text)
        except Exception as e:
            return f"[Error] {e}"
        if not asyncio.iscoroutine(result):
            return "" if result is None else str(result)
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            return asyncio.run(result)
        if loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, result).result()
        return loop.run_until_complete(result)

    def _kb_watcher(self, stop_event: threading.Event) -> None:
        try:
            import msvcrt
        except ImportError:
            return
        while not stop_event.is_set():
            try:
                if msvcrt.kbhit():
                    ch = msvcrt.getch()
                    if ch in (b"\r", b"\x1b", b" "):
                        self._interrupted = True
                        return
            except Exception:
                return
            time.sleep(0.05)

    def _speak_interruptible(self, text: str) -> None:
        clean = _strip_for_voice(text)
        if not clean:
            return
        sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', clean) if s.strip()]
        if not sentences:
            return
        stop_event = threading.Event()
        self._interrupted = False
        self._talking = True
        kb = threading.Thread(target=self._kb_watcher, args=(stop_event,), daemon=True)
        kb.start()
        try:
            for s in sentences:
                if self._interrupted:
                    print("[Voice] Interrupted")
                    self._interrupted = False
                    return
                self.tts.speak(s)
        finally:
            self._talking = False
            stop_event.set()

    def _listen(self, max_seconds: float = 12.0) -> str:
        try:
            import sounddevice as sd
            import numpy as np
        except ImportError:
            return ""

        sr = 16000
        frame_ms = 32
        frame_samples = int(sr * frame_ms / 1000)
        silence_frames_to_end = int(700 / frame_ms)   # 700ms silence ends turn
        min_speech_frames = int(300 / frame_ms)        # require 300ms real speech
        max_frames = int(max_seconds * 1000 / frame_ms)

        audio_buf = []
        speech_frames = 0
        silent_run = 0
        frames_captured = 0
        speech_started = False

        q: queue.Queue = queue.Queue()

        def cb(indata, frames, time_info, status):
            q.put(indata.copy())

        try:
            with sd.InputStream(samplerate=sr, channels=1, dtype="float32",
                                blocksize=frame_samples, callback=cb):
                while frames_captured < max_frames:
                    try:
                        frame = q.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    frames_captured += 1
                    mono = frame[:, 0]

                    if self._talking and not self.barge_in:
                        continue

                    speaking = self.vad.is_speech(mono)

                    if self._talking and self.barge_in and speaking:
                        print("[Voice] Barge-in")
                        self._interrupted = True
                        return "__BARGE_IN__"

                    if speaking:
                        speech_started = True
                        speech_frames += 1
                        silent_run = 0
                        audio_buf.append(mono)
                    elif speech_started:
                        silent_run += 1
                        audio_buf.append(mono)
                        if silent_run >= silence_frames_to_end:
                            break
        except Exception as e:
            print(f"[Voice] Listen error: {e}")
            return ""

        # Reject ultra-short captures (whisper hallucinates on these)
        if speech_frames < min_speech_frames:
            return ""

        audio = np.concatenate(audio_buf)
        return self.stt.transcribe_chunk(audio, sr)

    def _wait_for_wake(self, max_seconds: float = 300.0) -> bool:
        if not self.wake:
            return True
        try:
            import sounddevice as sd
        except ImportError:
            return False
        print(f"[Voice] Say '{self.wake_word.replace('_', ' ')}'...")
        sr = 16000
        frame_samples = int(sr * 0.08)
        deadline = time.time() + max_seconds
        q: queue.Queue = queue.Queue()

        def cb(indata, frames, time_info, status):
            q.put(indata.copy())

        try:
            with sd.InputStream(samplerate=sr, channels=1, dtype="int16",
                                blocksize=frame_samples, callback=cb):
                while time.time() < deadline and self._running:
                    try:
                        frame = q.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    mono = frame[:, 0]
                    if self.wake.detect(mono):
                        return True
        except Exception as e:
            print(f"[Voice] Wake listen error: {e}")
        return False

    def run(self, max_turns: int = 0) -> None:
        if not self.stt._load():
            print("[Voice] STT unavailable.")
            return

        self._running = True
        turns = 0
        print()
        print("=" * 64)
        print("  NEO VOICE v3.3  (hallucination filter active)")
        print("=" * 64)
        print(f"  Wake word:  {'ON  (' + self.wake_word + ')' if self.wake_enabled else 'OFF'}")
        print(f"  VAD:        Silero (threshold {self.vad_threshold})")
        print(f"  Barge-in:   {'voice + Enter' if self.barge_in else 'Enter only'}")
        print(f"  Exit:       say 'stop' or press Ctrl+C")
        print("=" * 64)
        self._speak_interruptible("Neo voice ready.")
        print()

        try:
            while self._running:
                if self.wake_enabled and self.wake:
                    if not self._wait_for_wake():
                        continue
                    print("[Voice] Wake word detected")
                    self._speak_interruptible("Yes?")

                print("[Voice] Listening...")
                text = self._listen()
                if text == "__BARGE_IN__":
                    continue
                if not text:
                    continue

                print(f"\n[You] {text}")
                low = text.lower().strip().rstrip(".!?,")

                # Stricter exit — matches "stop", "stop listening", "stop the music", etc.
                if low == "stop" or low.startswith("stop ") or \
                   low in ("goodbye", "exit", "quit", "shut down", "shut up"):
                    self._speak_interruptible("Goodbye.")
                    print("[Voice] Session ended.")
                    break

                print("[Neo is thinking...]")
                response = self._run_brain(text)
                print(f"\n[Neo] {response}\n")
                self._speak_interruptible(response)

                turns += 1
                if max_turns > 0 and turns >= max_turns:
                    break
        except KeyboardInterrupt:
            print("\n[Voice] Interrupted (Ctrl+C)")
        finally:
            self._running = False


def speak_text(text: str) -> None:
    TTSEngine().speak(text)