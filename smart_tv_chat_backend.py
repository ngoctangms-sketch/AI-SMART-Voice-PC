"""Conservative Windows UI Automation adapter; never writes to a chat composer.

The helper uses the existing interactive session and its authenticated windows.
Unsupported accessibility trees are intentionally refused. No CDP, credentials,
browser profile files, clipboard, screenshots, keyboard injection, or API keys.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import subprocess
import threading
import time
import unicodedata


_STATUSES = frozenset({
    "ready", "opened", "login_required", "identity_uncertain", "unsupported",
    "ambiguous", "no_match", "results", "chat_opened", "cancelled", "timeout",
    "error", "unsafe_focus",
})
_PLATFORMS = frozenset({"zalo", "facebook", "messenger"})


def _name(value: object) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 100:
        return None
    if any(unicodedata.category(char).startswith("C") for char in value):
        return None
    value = " ".join(unicodedata.normalize("NFC", value).split())
    return value if value else None


class WindowsChatBackend:
    """Runs bounded, private, one-action UIA helpers; stores identity only in RAM."""

    def __init__(self, helper_path: str | Path | None = None):
        self._helper = Path(helper_path) if helper_path else Path(__file__).with_name("smart_tv_chat_host.ps1")
        self._lock = threading.RLock()
        self._action_lock = threading.Lock()
        self._tokens: dict[str, dict] = {}
        self._processes: set[subprocess.Popen] = set()
        self._launches: dict[tuple[str, str], float] = {}
        self._closed = False

    @staticmethod
    def _outcome(status: str, candidates: tuple = ()):
        # The frontend imports this module lazily; do not create an import cycle.
        from smart_tv_chat import ChatOutcome
        return ChatOutcome(status=status, candidates=candidates, message="")

    def _expired(self, cancel, deadline: float) -> str | None:
        if self._closed or cancel.is_set():
            return "cancelled"
        if time.monotonic() >= deadline:
            return "timeout"
        return None

    def _record_launches(self, payload: dict, kinds) -> None:
        with self._lock:
            for kind in kinds:
                if kind in ("desktop", "web"):
                    self._launches[(payload["platform"], kind)] = time.monotonic()

    def _uncertain_launch(self, payload: dict) -> None:
        self._record_launches(payload, (kind for kind in ("desktop", "web")
            if payload.get("allow_" + kind + "_launch")))

    def _run(self, payload: dict, cancel, deadline: float) -> dict:
        failure = self._expired(cancel, deadline)
        if failure:
            return {"status": failure}
        if os.name != "nt" or not self._helper.is_file():
            return {"status": "unsupported"}
        acquired = False
        proc = None
        try:
            while not acquired:
                failure = self._expired(cancel, deadline)
                if failure:
                    return {"status": failure}
                acquired = self._action_lock.acquire(timeout=min(0.05, max(0.001, deadline - time.monotonic())))
            failure = self._expired(cancel, deadline)
            if failure:
                return {"status": failure}
            payload = dict(payload, budget_ms=max(1, min(10000, int((deadline - time.monotonic()) * 1000))))
            with self._lock:
                for kind in ("desktop", "web"):
                    payload["allow_" + kind + "_launch"] = (
                        time.monotonic() - self._launches.get((payload["platform"], kind), -1000) >= 300
                    )
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            if len(encoded) > 8192:
                return {"status": "unsupported"}
            powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            # No command interpolation: private JSON goes only through stdin.
            with self._lock:
                if self._closed:
                    return {"status": "cancelled"}
                proc = subprocess.Popen(
                    [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(self._helper)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    encoding="utf-8", errors="strict", text=True, shell=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    cwd=str(self._helper.parent),
                )
                self._processes.add(proc)
            first = True
            while True:
                failure = self._expired(cancel, deadline)
                if failure:
                    # A timed-out helper may have already launched its one URL.
                    # Reserve both opportunities rather than repeat a side effect.
                    self._uncertain_launch(payload)
                    proc.kill()
                    try:
                        proc.communicate(timeout=1)
                    except (subprocess.TimeoutExpired, OSError, ValueError):
                        pass
                    return {"status": failure}
                try:
                    stdout, _stderr = proc.communicate(input=encoded if first else None, timeout=min(0.1, max(0.001, deadline - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    first = False
            if self._expired(cancel, deadline):
                self._uncertain_launch(payload)
                return {"status": self._expired(cancel, deadline)}
            if proc.returncode != 0 or len(stdout) > 65536:
                self._uncertain_launch(payload)
                return {"status": "error"}
            try:
                result = json.loads(stdout)
            except (ValueError, TypeError):
                self._uncertain_launch(payload)
                return {"status": "error"}
            if not isinstance(result, dict) or result.get("status") not in _STATUSES:
                self._uncertain_launch(payload)
                return {"status": "error"}
            kinds = result.get("launch_kinds", [])
            if not isinstance(kinds, list):
                return {"status": "error"}
            self._record_launches(payload, kinds)
            if result["status"] == "error":
                self._uncertain_launch(payload)
            return result
        except (OSError, ValueError, UnicodeError):
            return {"status": "error"}
        finally:
            if proc is not None:
                with self._lock:
                    self._processes.discard(proc)
                if proc.poll() is None:
                    try:
                        proc.kill()
                        proc.wait(timeout=1)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream:
                        stream.close()
            if acquired:
                self._action_lock.release()

    def open(self, platform: str, cancel: threading.Event, deadline: float):
        if platform not in _PLATFORMS:
            return self._outcome("unsupported")
        result = self._run({"op": "open", "platform": platform}, cancel, deadline)
        # Launching a URL/application never proves a conversation is open.
        status = result["status"]
        if status not in {"ready", "opened", "login_required", "identity_uncertain", "unsupported", "cancelled", "timeout", "error", "unsafe_focus"}:
            status = "error"
        return self._outcome(status)

    def search(self, platform: str, contact: str, cancel: threading.Event, deadline: float):
        clean = _name(contact)
        if platform not in _PLATFORMS or clean is None:
            return self._outcome("unsupported")
        result = self._run({"op": "search", "platform": platform, "contact": clean}, cancel, deadline)
        if result["status"] not in {"results", "identity_uncertain"} or (result['status']=='identity_uncertain' and not result.get('candidates')):
            status = result["status"]
            if status not in {"login_required", "identity_uncertain", "unsupported", "ambiguous", "no_match", "cancelled", "timeout", "error", "unsafe_focus"}:
                status = "identity_uncertain"
            return self._outcome(status)
        from smart_tv_chat import ChatCandidate
        candidates = []
        raw_candidates = result.get("candidates")
        if not isinstance(raw_candidates, list) or len(raw_candidates) > 20:
            return self._outcome("identity_uncertain")
        now = time.monotonic()
        with self._lock:
            self._tokens = {token: record for token, record in self._tokens.items() if now - record["created"] < 120}
            for raw in raw_candidates:
                if not isinstance(raw, dict):
                    return self._outcome("identity_uncertain")
                name = _name(raw.get("name"))
                identity = raw.get("identity")
                if name is None or not isinstance(identity, dict) or raw.get("existing_conversation") is not True:
                    return self._outcome("identity_uncertain")
                token = secrets.token_urlsafe(24)
                self._tokens[token] = {"platform": platform, "name": name, "identity": identity, "created": now}
                candidates.append(ChatCandidate(token=token, name=name, existing_conversation=True))
            while len(self._tokens) > 64:
                self._tokens.pop(next(iter(self._tokens)))
        return self._outcome(result['status'] if candidates else "no_match", tuple(candidates))

    def open_conversation(self, platform: str, candidate, cancel: threading.Event, deadline: float):
        with self._lock:
            record = self._tokens.pop(getattr(candidate, "token", None), None)
        if (platform not in _PLATFORMS or record is None or
                record["platform"] != platform or record["name"] != getattr(candidate, "name", None) or
                getattr(candidate, "existing_conversation", False) is not True or
                time.monotonic() - record["created"] >= 120):
            return self._outcome("identity_uncertain")
        result = self._run({"op": "select", "platform": platform, "contact": record["name"], "identity": record["identity"]}, cancel, deadline)
        status = result["status"]
        if status not in {"chat_opened", "identity_uncertain", "unsupported", "login_required", "cancelled", "timeout", "error", "unsafe_focus"}:
            status = "identity_uncertain"
        return self._outcome(status)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._tokens.clear()
            self._launches.clear()
            processes = tuple(self._processes)
        for proc in processes:
            try:
                proc.kill()
            except OSError:
                pass
