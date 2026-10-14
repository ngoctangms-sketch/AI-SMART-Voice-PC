"""Text/audio admission checks; no speaker identification or replacement STT engine."""
from collections import OrderedDict, deque
from dataclasses import dataclass
import hashlib
import math
import re
import threading
import time
import unicodedata


def text_key(text):
    value = unicodedata.normalize('NFC', str(text)).casefold()
    return re.sub(r'\s+', ' ', value).strip()


def extract_wake_command(text):
    if not isinstance(text, str):
        return None
    text = text_key(text)
    # Wake word must start the utterance, apart from the established "này" prefix.
    match = re.match(r'^(?:này\s+)?(?:m[eè]o\s+m[eè]o|m[eè]om[eè]o)(?!\w)', text)
    return text[match.end():].strip(' ,.!?:;') if match else None


@dataclass(frozen=True)
class Recognition:
    text: str
    confidence: float | None = None


def google_recognition(result):
    """Keep Google's first hypothesis. Never substitute the library's default 0.5."""
    if not isinstance(result, dict) or result.get('final') is False:
        raise ValueError('No final recognition')
    alternatives = result.get('alternative')
    if not isinstance(alternatives, list) or not alternatives or not isinstance(alternatives[0], dict):
        raise ValueError('No recognition alternatives')
    best = alternatives[0]
    text = best.get('transcript')
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise ValueError('Invalid transcript')
    confidence = best.get('confidence')
    if type(confidence) not in (float, int) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
        confidence = None
    return Recognition(text_key(text), confidence)


@dataclass(frozen=True)
class AudioTicket:
    identity: str
    speech_epoch: int


class VoiceGate:
    def __init__(self, minimum_confidence=.45, clock=time.monotonic):
        if type(minimum_confidence) not in (int, float) or not math.isfinite(minimum_confidence) or not 0 <= minimum_confidence <= 1:
            raise ValueError('voice_min_confidence must be between 0 and 1')
        self.minimum_confidence, self.clock = minimum_confidence, clock
        self.audio_seen = OrderedDict()
        self.tts_text = deque(maxlen=4)
        self.sequence = 0
        self.tts_lock = threading.Lock()

    def begin_audio(self, pcm, speech_epoch):
        if not pcm:
            return None
        now, fingerprint = self.clock(), hashlib.sha256(pcm).digest()
        self.audio_seen = OrderedDict((key, at) for key, at in self.audio_seen.items() if now-at < 30)
        if fingerprint in self.audio_seen:
            return None
        self.audio_seen[fingerprint] = now
        while len(self.audio_seen) > 32:
            self.audio_seen.popitem(last=False)
        self.sequence += 1
        return AudioTicket('voice-' + str(self.sequence), speech_epoch)

    def remember_tts(self, text):
        with self.tts_lock:
            self.tts_text.append(text_key(text))

    def rejection(self, recognition, ticket, speech_epoch, busy, last_finished):
        if busy or speech_epoch != ticket.speech_epoch:
            return 'Âm thanh chồng với giọng trợ lý; bỏ qua.'
        if recognition.confidence is not None and recognition.confidence < self.minimum_confidence:
            return 'Độ tin cậy do engine trả về thấp; bỏ qua.'
        # Short-lived textual echo protection, not proof of who spoke.
        candidate = recognition.text
        with self.tts_lock:
            recent_tts = tuple(self.tts_text)
        if (0 <= self.clock()-last_finished < 2 and len(candidate) >= 12
                and len(candidate.split()) >= 3
                and any(candidate in text for text in recent_tts)):
            return 'Nội dung trùng lời trợ lý vừa đọc; bỏ qua.'
        return ''


def capture_blocked(output, now):
    playback_blocked = getattr(output, 'microphone_blocked', None)
    if type(playback_blocked) is not bool:
        playback_blocked = output.busy
    return playback_blocked or (output.last_finished > 0 and now-output.last_finished < .12)
