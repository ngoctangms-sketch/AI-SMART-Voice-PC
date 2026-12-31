"""Text/audio admission checks; no speaker identification or replacement STT engine."""
from collections import OrderedDict, deque
from dataclasses import dataclass, field
import hashlib
import math
import re
import threading
import time
import unicodedata

WAKE_WORD_NAME = 'meo meo'
_WAKE_FILLERS = r'(?:nay|oi|e|a|alo)'
# Google may put the right wake word in a later hypothesis. Only such a
# hypothesis whose words after the wake word equal the first hypothesis's final
# words is used, so no other part of the command is ever replaced.
_MAX_WAKE_ALTERNATIVES = 4
_MAX_MISHEARD_WAKE_WORDS = 2
_MAX_MISHEARD_WAKE_LETTERS = 4


def text_key(text):
    value = unicodedata.normalize('NFC', str(text)).casefold()
    return re.sub(r'\s+', ' ', value).strip()


def _wake_fold(text):
    return ''.join(c for c in unicodedata.normalize('NFD', text_key(text)) if not unicodedata.combining(c)).replace('đ','d')


def negated_action(text):
    q=_wake_fold(text)
    if q.startswith(('dung tat may','khong tat nua')):
        return False  # Existing shutdown cancellation must remain available.
    return bool(re.match(r'^(?:(?:dung|cho|khong|chua)(?:\s+(?:co|can))?)\s+'
                         r'(?:mo|bat|vao|truy cap|khoi chay|phat|tua|tang|giam|dong|tat|cuon|gui|xoa)(?:\s|$)',q))


@dataclass(frozen=True)
class WakeDecision:
    command: str | None
    matched: bool
    reason: str


def inspect_wake(text, *, preserve_case=False):
    if not isinstance(text,str) or not text.strip():
        return WakeDecision(None,False,'STT không cung cấp transcript hợp lệ.')
    original=(re.sub(r'\s+', ' ', unicodedata.normalize('NFC', text)).strip()
              if preserve_case else text_key(text))
    folded=_wake_fold(original)
    gap=r'[\s,;:.!?-]+'
    # G4.9.6: accent-folded STT variants (mèo/mẹo/mêu/mều/miêu) and one leading
    # address word (này/ơi/ê/à/alo). "meow" and any embedded wake stay rejected.
    token=r'(?:meo|meu|mieu)'
    match=re.match(r'^(?:'+_WAKE_FILLERS+gap+r')?(?:'+token+gap+token+r'|meomeo|meumeu)(?!\w)',folded)
    if not match:
        return WakeDecision(None,False,'Không có wake word meo meo hợp lệ ở đầu câu.')
    command=original[match.end():].strip(' ,.!?:;')
    # Vietnamese speakers commonly address the assistant as "meo meo ơi".
    command=re.sub(r'^ơi(?:\b|$)[\s,;:.!?-]*', '', command, flags=re.I)
    if negated_action(command):
        return WakeDecision(None,True,'Câu phủ định; không thực hiện thao tác.')
    return WakeDecision(command,True,'Wake word meo meo khớp.')


def extract_wake_command(text):
    return inspect_wake(text).command


def diagnostic_text(text):
    """Only log an allowlist of ordinary device/site commands; redact other speech."""
    decision=inspect_wake(text)
    if not decision.matched:return '[transcript ngoài wake word đã ẩn]'
    if decision.command is None:return WAKE_WORD_NAME+' [câu phủ định đã ẩn]'
    command=_wake_fold(decision.command)
    safe=(not command or re.fullmatch(r'(?:mo|vao|bat|truy cap)\s+(?:youtube|you tube|olm|netflix|vtv\s*go|vieon|hbo(?: max| go)?|max|chrome|edge|notepad|bao moi|vnexpress)',command)
          or command in {'cuon xuong','cuon len','tang am luong','giam am luong','tat tieng','bat tieng',
                         'tam dung phim','tam dung youtube','phat tiep','mo tab moi','dong tab nay',
                         'toan man hinh','thoat toan man hinh','gia vang hom nay','hom nay bao nhieu do','doc tin tuc'})
    return text_key(text)[:160] if safe else WAKE_WORD_NAME+' [nội dung yêu cầu đã ẩn]'


@dataclass(frozen=True)
class Recognition:
    text: str = field(repr=False)
    confidence: float | None = None
    # Keep the source only in RAM, outside repr/equality/logging. Contacts must
    # not inherit the case-folding used by admission and echo comparisons.
    raw_text: str = field(default='', compare=False, repr=False)
    # Other Google hypotheses (raw, RAM only) and which one supplied `text`.
    alternatives: tuple = field(default=(), compare=False, repr=False)
    alternative_index: int = field(default=0, compare=False, repr=False)


def _valid_transcript(text):
    return (isinstance(text, str) and bool(text.strip()) and len(text) <= 2000
            and not any(ord(c)<32 and c not in '\t\r\n' for c in text))


def _words(text):
    return re.findall(r'\w+', _wake_fold(text))


def misheard_wake_alternative(top, candidate):
    """True when `candidate` differs from `top` only in a short misheard wake word."""
    if inspect_wake(top).matched:
        return False
    decision = inspect_wake(candidate)
    if not decision.matched or decision.command is None:
        return False
    top_words, command_words = _words(top), _words(decision.command)
    prefix_length = len(top_words)-len(command_words)
    if not 1 <= prefix_length <= _MAX_MISHEARD_WAKE_WORDS:
        return False
    if command_words and top_words[prefix_length:] != command_words:
        return False
    if not command_words and prefix_length != 2:
        return False  # A lone short word is too weak to call the assistant.
    # Each misheard word must still rhyme with "meo" (bèo, nheo, mao, mều...).
    return all(len(word) <= _MAX_MISHEARD_WAKE_LETTERS and re.fullmatch(r'[a-z]{0,3}(?:eo|eu|ao|au)', word)
               for word in top_words[:prefix_length])


def google_recognition(result):
    """Keep Google's first hypothesis, except when only its wake word was misheard.

    Confidence always comes from the first hypothesis; never substitute the
    library's default 0.5."""
    if not isinstance(result, dict) or result.get('final') is False:
        raise ValueError('No final recognition')
    alternatives = result.get('alternative')
    if not isinstance(alternatives, list) or not alternatives or not isinstance(alternatives[0], dict):
        raise ValueError('No recognition alternatives')
    best = alternatives[0]
    text = best.get('transcript')
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise ValueError('Invalid transcript')
    if any(ord(c)<32 and c not in '\t\r\n' for c in text):
        raise ValueError('Invalid transcript characters')
    confidence = best.get('confidence')
    if type(confidence) not in (float, int) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
        confidence = None
    clean = lambda value: re.sub(r'\s+', ' ', unicodedata.normalize('NFC', value)).strip()
    others = tuple(clean(row['transcript']) for row in alternatives[:_MAX_WAKE_ALTERNATIVES]
                   if isinstance(row, dict) and _valid_transcript(row.get('transcript')))
    chosen, index = text, 0
    for position, row in enumerate(alternatives[1:_MAX_WAKE_ALTERNATIVES], start=1):
        candidate = row.get('transcript') if isinstance(row, dict) else None
        if _valid_transcript(candidate) and misheard_wake_alternative(text, candidate):
            chosen, index = candidate, position
            break
    return Recognition(text_key(chosen), confidence, clean(chosen), others, index)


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
