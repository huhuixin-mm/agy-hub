"""Atomic cross-process runtime state and session tracking for Anime & AI Companion."""

from __future__ import annotations

import contextlib
import ctypes
from ctypes import wintypes
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Iterator

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DIR = PLUGIN_ROOT / ".runtime"
STATE_PATH = RUNTIME_DIR / "state.json"
SESSIONS_PATH = RUNTIME_DIR / "sessions.json"
LOCK_PATH = RUNTIME_DIR / ".runtime.lock"

DEFAULT_STATE: dict[str, Any] = {
    "activeCharacter": "kurisu",
    "personaActive": False,
    "perchMode": "chatbox",
    "perchRelX": 0.72,
    "perchBottomOffset": 148,
    "hideWhenAgyHidden": True,
    "onlyOnAgyForeground": True,
    "port": 18765,
    "petPid": None,
    "instanceToken": "",
}

_LOCK = threading.RLock()
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259

if os.name == "nt":
    import msvcrt

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
else:
    msvcrt = None
    _kernel32 = None


def ensure_runtime_dirs() -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)


@contextlib.contextmanager
def _interprocess_lock(timeout_sec: float = 1.5) -> Iterator[None]:
    """Thread + cross-process advisory lock around read-modify-write state transactions."""
    ensure_runtime_dirs()
    with _LOCK:
        if os.name != "nt" or msvcrt is None:
            yield
            return
        fh = None
        locked = False
        try:
            fh = LOCK_PATH.open("a+b")
            fh.seek(0)
            if fh.tell() == 0 and LOCK_PATH.stat().st_size == 0:
                fh.write(b"0")
                fh.flush()
            deadline = time.monotonic() + timeout_sec
            while True:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.01)
            yield
        finally:
            if fh is not None:
                if locked:
                    try:
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
                try:
                    fh.close()
                except OSError:
                    pass


def _read_json(path: Path, fallback: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return dict(fallback)
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return dict(fallback)


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    ensure_runtime_dirs()
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.remove(tmp_name)
            except OSError:
                pass


def load_state() -> dict[str, Any]:
    with _LOCK:
        merged = dict(DEFAULT_STATE)
        raw = _read_json(STATE_PATH, {})
        for k in DEFAULT_STATE:
            if k in raw:
                merged[k] = raw[k]
        return merged


def save_state(state: dict[str, Any]) -> dict[str, Any]:
    with _interprocess_lock():
        merged = dict(DEFAULT_STATE)
        for k in DEFAULT_STATE:
            if k in state:
                merged[k] = state[k]
        _atomic_write_json(STATE_PATH, merged)
        return merged


def update_state(**patch: Any) -> dict[str, Any]:
    with _interprocess_lock():
        cur = load_state()
        cur.update(patch)
        _atomic_write_json(STATE_PATH, cur)
        return cur


def release_owner_state(owner_pid: int, owner_token: str = "") -> None:
    """Clear petPid/personaActive on shutdown ONLY if we still own the state file."""
    with _interprocess_lock():
        cur = load_state()
        if cur.get("petPid") != owner_pid:
            return
        if owner_token and cur.get("instanceToken") not in ("", owner_token):
            return
        cur["personaActive"] = False
        cur["petPid"] = None
        cur["instanceToken"] = ""
        _atomic_write_json(STATE_PATH, cur)


def load_sessions() -> dict[str, str]:
    with _interprocess_lock():
        raw = _read_json(SESSIONS_PATH, {})
        return {str(k): str(v) for k, v in raw.items()}


def set_session_mode(conversation_id: str, mode: str) -> None:
    if not conversation_id:
        return
    with _interprocess_lock():
        raw = _read_json(SESSIONS_PATH, {})
        sessions = {str(k): str(v) for k, v in raw.items()}
        sessions[conversation_id] = mode
        if len(sessions) > 200:
            keys = list(sessions.keys())[-150:]
            sessions = {k: sessions[k] for k in keys}
        _atomic_write_json(SESSIONS_PATH, sessions)


def is_pid_alive(pid: Any) -> bool:
    """Return True if the Windows process ID exists and has not exited."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name != "nt" or _kernel32 is None:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD(0)
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        return exit_code.value == _STILL_ACTIVE
    finally:
        _kernel32.CloseHandle(handle)
