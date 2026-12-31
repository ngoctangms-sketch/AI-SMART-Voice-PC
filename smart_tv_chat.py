"""Local, navigation-only chat intents and a conservative conversation chooser.

No credentials, message bodies, contacts or sessions are logged or persisted here.
The Windows backend owns accessibility operations; this module owns identity and
cancellation policy. Contact names are preserved in NFC, including capitalization.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import threading
import time
import unicodedata


@dataclass(frozen=True)
class ChatIntent:
    action: str
    platform: str = ""
    contact: str = field(default="", repr=False)
    selection: int | None = None


@dataclass(frozen=True)
class ChatCandidate:
    token: str = field(repr=False)
    name: str = field(repr=False)
    existing_conversation: bool = False


@dataclass(frozen=True)
class ChatOutcome:
    status: str
    candidates: tuple[ChatCandidate, ...] = field(default=(), repr=False)
    message: str = ""


def _fold(value: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFD", value).casefold()
        if not unicodedata.combining(char)
    ).replace("đ", "d")


def _fold_with_offsets(value: str) -> tuple[str, list[int]]:
    # Regex indices in accent-insensitive syntax are mapped back into the original
    # NFC text. The captured contact is never taken from a lowercased string.
    chars: list[str] = []
    offsets: list[int] = []
    for index, char in enumerate(value):
        for folded_char in _fold(char):
            chars.append(folded_char)
            offsets.append(index)
    return "".join(chars), offsets


_OPEN = re.compile(
    r"^(?:mo|vao|bat|truy cap)\s+(?:(?:ung dung|trang)\s+)?"
    r"(?P<platform>zalo|facebook|messenger)\b"
)
_SEARCH = re.compile(
    r"(?:\s+|\s*,\s*)(?:tim(?: kiem)?(?: lien he)?|chat voi|nhan tin cho|"
    r"mo cuoc tro chuyen voi)\s+(?P<contact>.+)$"
)
_CHAT_SUFFIX = re.compile(
    r"\s+de\s+(?:chat|nhan tin|tro chuyen|mo cuoc tro chuyen)\s*[.!?]?$"
)
_BODY_MARKER = re.compile(
    r"(?:[:=\"“”]|\b(?:noi dung|loi nhan|tin nhan|noi rang|bao rang|"
    r"nhan rang|nhan la|gui|send|soan|draft)\b)"
)
_SEND_PREFIX = re.compile(
    r"^(?:gui|soan|viet)\s+(?:tin(?: nhan)?|loi nhan|message)\b|"
    r"^(?:nhan tin|chat)\s+cho\b"
)
_SELECTION = re.compile(r"^chon\s+(?:lien he\s+)?(?:so\s+)?(\d{1,2}|mot|hai|ba|bon|tu|nam|sau|bay|tam|chin|muoi)[.!?]?$" )
_NUMBER_WORDS = {
    "mot": 1, "hai": 2, "ba": 3, "bon": 4, "tu": 4, "nam": 5,
    "sau": 6, "bay": 7, "tam": 8, "chin": 9, "muoi": 10,
}


def _safe_contact(name: str) -> bool:
    if not isinstance(name, str) or not name or len(name) > 120 or len(name.split()) > 12:
        return False
    if not any(unicodedata.category(char).startswith("L") for char in name):
        return False
    # No URLs, shell syntax, control characters or search expressions. Searching
    # a person is a narrower operation than arbitrary text entry.
    for char in name:
        if char == " " or char in "'-’":
            continue
        if unicodedata.category(char)[0] not in "LMN":
            return False
    return True


def parse_chat_command(text: str) -> ChatIntent | None:
    """Parse text *after* a validated wake word, never arbitrary embedded speech.

    ``nhắn tin cho NAME`` following an open-platform command is navigation only;
    any explicit draft/send/body expression is consumed as blocked_send.
    """
    if not isinstance(text, str):
        return None
    original = unicodedata.normalize("NFC", text).strip()
    # Sentence-final punctuation belongs to the spoken command. Interior name
    # characters and body delimiters (especially ':') are left untouched.
    original = original.rstrip(".!?").rstrip()
    folded, offsets = _fold_with_offsets(original)
    selection = _SELECTION.fullmatch(folded)
    if selection:
        number = selection.group(1)
        index = int(number) if number.isdigit() else _NUMBER_WORDS[number]
        return ChatIntent("select", selection=index) if index > 0 else ChatIntent("unsupported")
    if _SEND_PREFIX.match(folded):
        return ChatIntent("blocked_send")
    opener = _OPEN.match(folded)
    if opener is None:
        return None
    platform = opener.group("platform")
    tail = folded[opener.end():]
    if not tail.strip(" .!?"):
        return ChatIntent("open", platform)
    if any(unicodedata.category(char).startswith("C") for char in original):
        return ChatIntent("unsupported", platform)
    if _BODY_MARKER.search(tail):
        return ChatIntent("blocked_send", platform)
    search = _SEARCH.fullmatch(tail)
    if search is None:
        return ChatIntent("unsupported", platform)
    start = opener.end() + search.start("contact")
    end = opener.end() + search.end("contact")
    suffix = _CHAT_SUFFIX.search(folded[start:end])
    if suffix:
        end = start + suffix.start()
    contact = original[offsets[start]:offsets[end - 1] + 1].strip()
    if not _safe_contact(contact):
        return ChatIntent("unsupported", platform)
    return ChatIntent("search", "messenger" if platform == "facebook" else platform, contact)


_MESSAGES = {
    "opened": "Đã gửi yêu cầu mở ứng dụng. Anh đăng nhập trực tiếp nếu cần.",
    "login_required": "Anh đăng nhập trực tiếp trong ứng dụng rồi thử lại.",
    "no_match": "Không tìm thấy cuộc trò chuyện phù hợp.",
    "choice_required": "Anh xem danh sách đánh số trên màn hình, chọn đúng liên hệ hoặc nói meo meo chọn liên hệ số một.",
    "unsupported": "Chưa thể điều khiển an toàn giao diện trò chuyện này. Anh thao tác trực tiếp trong ứng dụng.",
    "timeout": "Giao diện phản hồi quá chậm. Anh thử lại sau.",
    "cancelled": "",
    "chat_opened": "Đã mở cuộc trò chuyện.",
    "blocked_send": "Chưa hỗ trợ soạn hoặc gửi tin nhắn bằng giọng nói. Gửi tin cần người nhận, nội dung và xác nhận.",
}


class _Cancellation:
    """Event-compatible cancellation, including a newer request and owner event."""
    def __init__(self, own: threading.Event, external: threading.Event | None):
        self.own = own
        self.external = external

    def is_set(self) -> bool:
        return self.own.is_set() or bool(self.external and self.external.is_set())

    def wait(self, timeout: float | None = None) -> bool:
        end = None if timeout is None else time.monotonic() + max(0, timeout)
        while not self.is_set():
            if end is not None and time.monotonic() >= end:
                return False
            self.own.wait(0.02 if end is None else min(0.02, max(0, end - time.monotonic())))
        return True


@dataclass(frozen=True)
class _PendingChoice:
    platform: str
    candidates: tuple[ChatCandidate, ...]
    expires: float


def _identity_name(name: str) -> str:
    # Deliberately preserve accents: Sang and Sáng are different identities.
    return " ".join(unicodedata.normalize("NFC", name).split()).casefold()


class ChatNavigator:
    """Bounded synchronous navigation with an expiring, RAM-only chooser.

    Every request cancels an older one. UI operations are serialized, stale
    results cannot install choices, and a choice is consumed before it is used.
    """
    def __init__(self, backend=None, *, choice_ttl: float = 45, clock=time.monotonic):
        self._backend = backend
        self._clock = clock
        self._choice_ttl = max(1, min(float(choice_ttl), 120))
        self._lock = threading.RLock()
        self._operation_lock = threading.Lock()
        self._epoch = 0
        self._active: threading.Event | None = None
        self._pending: _PendingChoice | None = None
        self._closed = False

    def _outcome(self, status: str, candidates=()) -> ChatOutcome:
        return ChatOutcome(status, tuple(candidates), _MESSAGES[status])

    def _guard(self, epoch: int, cancel: _Cancellation, deadline: float) -> str | None:
        if cancel.is_set() or self._closed or epoch != self._epoch:
            return "cancelled"
        if self._clock() >= deadline:
            return "timeout"
        return None

    def _backend_outcome(self, result: ChatOutcome) -> ChatOutcome:
        # A backend may expose sensitive UI labels in its own diagnostic message.
        # Only the fixed, generic vocabulary crosses into speech/logging.
        if result.status in ("opened", "ready"):
            return self._outcome("opened")
        if result.status in ("login_required", "no_match", "timeout", "cancelled"):
            return self._outcome(result.status)
        return self._outcome("unsupported")

    def navigate(self, intent: ChatIntent, cancel=None, timeout: float = 12) -> ChatOutcome:
        with self._lock:
            if self._active:
                self._active.set()
            self._epoch += 1
            epoch = self._epoch
            own_cancel = threading.Event()
            self._active = own_cancel
            selected_pending = self._pending if intent.action == "select" else None
            self._pending = None
        linked = _Cancellation(own_cancel, cancel)
        deadline = self._clock() + max(0, min(float(timeout), 60))
        invalid = self._guard(epoch, linked, deadline)
        if invalid:
            return self._outcome(invalid)
        if intent.action == "blocked_send":
            return self._outcome("blocked_send")
        if intent.action not in ("open", "search", "select"):
            return self._outcome("unsupported")
        if intent.action in ("open", "search") and intent.platform not in ("zalo", "facebook", "messenger"):
            return self._outcome("unsupported")
        if intent.action == "search" and not _safe_contact(intent.contact):
            return self._outcome("unsupported")
        if intent.action == "select":
            if (selected_pending is None or self._clock() >= selected_pending.expires
                    or type(intent.selection) is not int or intent.selection < 1
                    or intent.selection > len(selected_pending.candidates)):
                return self._outcome("unsupported")
            chosen = selected_pending.candidates[intent.selection - 1]
            if not chosen.existing_conversation:
                return self._outcome("unsupported")
        while not self._operation_lock.acquire(timeout=0.02):
            invalid = self._guard(epoch, linked, deadline)
            if invalid:
                return self._outcome(invalid)
        try:
            invalid = self._guard(epoch, linked, deadline)
            if invalid:
                return self._outcome(invalid)
            if self._backend is None:
                from smart_tv_chat_backend import WindowsChatBackend
                self._backend = WindowsChatBackend()
            if intent.action == "select":
                result = self._backend.open_conversation(selected_pending.platform, chosen, linked, deadline)
            else:
                result = self._backend.open(intent.platform, linked, deadline)
                invalid = self._guard(epoch, linked, deadline)
                if invalid:
                    return self._outcome(invalid)
                if intent.action == "open" or result.status not in ("opened", "ready"):
                    return self._backend_outcome(result)
                result = self._backend.search(intent.platform, intent.contact, linked, deadline)
                invalid = self._guard(epoch, linked, deadline)
                if invalid:
                    return self._outcome(invalid)
                if result.status not in ("results", "ambiguous", "identity_uncertain"):
                    return self._backend_outcome(result)
                candidates = tuple(result.candidates)
                if not candidates:
                    return self._outcome("no_match" if result.status == "results" else "unsupported")
                # A candidate token must be unique. Never convert duplicated
                # backend tokens into an apparently reliable owner selection.
                if len({item.token for item in candidates}) != len(candidates):
                    return self._outcome("unsupported")
                if (result.status == 'results' and len(candidates) == 1 and candidates[0].existing_conversation
                        and _identity_name(candidates[0].name) == _identity_name(intent.contact)):
                    result = self._backend.open_conversation(intent.platform, candidates[0], linked, deadline)
                else:
                    with self._lock:
                        invalid = self._guard(epoch, linked, deadline)
                        if invalid:
                            return self._outcome(invalid)
                        self._pending = _PendingChoice(intent.platform, candidates, self._clock() + self._choice_ttl)
                    return self._outcome("choice_required", candidates)
            invalid = self._guard(epoch, linked, deadline)
            if invalid:
                return self._outcome(invalid)
            return self._outcome("chat_opened") if result.status == "chat_opened" else self._backend_outcome(result)
        except TimeoutError:
            return self._outcome("timeout")
        except Exception:
            # Do not expose exception text, which can contain a private UI name,
            # URL, cookie or message. Backend diagnostics must also be sanitized.
            return self._outcome("unsupported")
        finally:
            self._operation_lock.release()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._epoch += 1
            self._pending = None
            if self._active:
                self._active.set()
        if self._backend is not None:
            self._backend.close()

    def invalidate_pending(self) -> None:
        """Invalidate a chooser when a different accepted voice command arrives."""
        with self._lock:
            self._pending = None
            self._epoch += 1
            if self._active:
                self._active.set()
