"""Win32 + DWM window tracking for Antigravity and desktop work area."""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Optional

# 使用独立的 DLL 实例，避免更改其他模块共享的 ctypes.windll 函数签名。
user32 = ctypes.WinDLL("user32")
kernel32 = ctypes.WinDLL("kernel32")
dwmapi = ctypes.WinDLL("dwmapi")

_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
for _check in (user32.IsWindow, user32.IsWindowVisible, user32.IsIconic):
    _check.argtypes = [wintypes.HWND]
    _check.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, wintypes.LPDWORD]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [wintypes.HWND, wintypes.LPRECT]
user32.GetWindowRect.restype = wintypes.BOOL
user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT]
user32.SystemParametersInfoW.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, wintypes.LPDWORD,
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
dwmapi.DwmGetWindowAttribute.argtypes = [
    wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

DWMWA_EXTENDED_FRAME_BOUNDS = 9
SPI_GETWORKAREA = 0x0030
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

_CACHED_WIN: Optional["WindowInfo"] = None
_LAST_FULL_ENUM_TS: float = 0.0
_FULL_ENUM_INTERVAL_SEC: float = 2.0


@dataclass
class WindowInfo:
    hwnd: int
    pid: int
    left: int
    top: int
    right: int
    bottom: int
    title: str
    process_name: str
    is_foreground: bool

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


def _qt_screens():
    try:
        from PyQt5.QtWidgets import QApplication
        if isinstance(QApplication.instance(), QApplication):
            return QApplication.screens()
    except (ImportError, RuntimeError):
        pass
    return []


def _screen_for_rect(rect, screens, *, physical: bool):
    """选择交叠面积最大的屏幕，窗口完全移出时选最近的屏幕。"""
    left, top, right, bottom = rect

    def score(screen):
        geom = screen.geometry()
        # Windows 上 Qt 保留屏幕原点的原生坐标，缩放只作用于屏幕内偏移。
        scale = screen.devicePixelRatio() if physical else 1.0
        x, y = geom.x(), geom.y()
        r, b = x + geom.width() * scale, y + geom.height() * scale
        dx = min(right, r) - max(left, x)
        dy = min(bottom, b) - max(top, y)
        gap_x, gap_y = max(0, x - right, left - r), max(0, y - bottom, top - b)
        return max(0, dx) * max(0, dy), -(gap_x ** 2 + gap_y ** 2)

    return max(screens, key=score, default=None)


def physical_rect_to_logical(left, top, right, bottom, screens=None) -> tuple[int, int, int, int]:
    """按目标屏幕统一换算四条边，右边和下边均为开区间。"""
    rect = (left, top, right, bottom)
    screen = _screen_for_rect(rect, _qt_screens() if screens is None else screens, physical=True)
    if screen is None:
        return rect
    geom = screen.geometry()
    x, y = geom.x(), geom.y()
    dpr = screen.devicePixelRatio() or 1.0
    return (x + round((left - x) / dpr), y + round((top - y) / dpr),
            x + round((right - x) / dpr), y + round((bottom - y) / dpr))


def _available_area(screen) -> tuple[int, int, int, int]:
    area = screen.availableGeometry()
    return area.x(), area.y(), area.x() + area.width(), area.y() + area.height()


def get_work_area() -> tuple[int, int, int, int]:
    """Qt 初始化后返回主屏逻辑工作区，否则使用 Win32 工作区。"""
    screens = _qt_screens()
    if screens:
        return _available_area(screens[0])
    rect = wintypes.RECT()
    if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return rect.left, rect.top, rect.right, rect.bottom
    w = user32.GetSystemMetrics(0)
    h = user32.GetSystemMetrics(1)
    return 0, 0, w, h


def _get_process_name(pid: int) -> str:
    if pid <= 0:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    except Exception:
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    hr = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
        return physical_rect_to_logical(rect.left, rect.top, rect.right, rect.bottom)
    if user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return physical_rect_to_logical(rect.left, rect.top, rect.right, rect.bottom)
    return 0, 0, 0, 0


def _refresh_cached_window(cached: WindowInfo) -> Optional[WindowInfo]:
    """Fast O(1) validation & rect refresh for a previously found Antigravity HWND."""
    hwnd = cached.hwnd
    if not hwnd or not user32.IsWindow(hwnd):
        return None
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return None
    left, top, right, bottom = _get_window_rect(hwnd)
    if (right - left) < 320 or (bottom - top) < 240:
        return None
    fg_hwnd = user32.GetForegroundWindow()
    return WindowInfo(
        hwnd=hwnd,
        pid=cached.pid,
        left=left,
        top=top,
        right=right,
        bottom=bottom,
        title=cached.title,
        process_name=cached.process_name,
        is_foreground=(hwnd == fg_hwnd),
    )


def find_antigravity_window(force_enum: bool = False) -> Optional[WindowInfo]:
    """Find the active/visible top-level Antigravity window with fast HWND caching."""
    global _CACHED_WIN, _LAST_FULL_ENUM_TS

    now = time.monotonic()
    fg_hwnd = user32.GetForegroundWindow()

    if not force_enum and _CACHED_WIN is not None:
        refreshed = _refresh_cached_window(_CACHED_WIN)
        if refreshed is not None:
            _CACHED_WIN = refreshed
            if refreshed.is_foreground or (now - _LAST_FULL_ENUM_TS) < _FULL_ENUM_INTERVAL_SEC:
                return refreshed
        else:
            _CACHED_WIN = None

    if not force_enum and _CACHED_WIN is None and (now - _LAST_FULL_ENUM_TS) < 0.75:
        return None

    _LAST_FULL_ENUM_TS = now
    candidates: list[tuple[int, WindowInfo]] = []

    def _callback(hwnd: int, _lparam: int) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            title_buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title_buf, length + 1)
            title = title_buf.value.strip()
            if not title:
                return True

            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pname = _get_process_name(pid.value)

            is_agy_proc = pname.lower() in {"antigravity.exe", "antigravity"}
            is_agy_title = "antigravity" in title.lower()
            if not (is_agy_proc or is_agy_title):
                return True

            left, top, right, bottom = _get_window_rect(hwnd)
            w = right - left
            h = bottom - top
            if w < 320 or h < 240:
                return True

            is_fg = hwnd == fg_hwnd
            score = (1000 if is_fg else 0) + (500 if is_agy_proc else 0) + min(400, (w * h) // 5000)
            candidates.append(
                (
                    score,
                    WindowInfo(
                        hwnd=int(hwnd),
                        pid=int(pid.value),
                        left=left,
                        top=top,
                        right=right,
                        bottom=bottom,
                        title=title,
                        process_name=pname,
                        is_foreground=is_fg,
                    ),
                )
            )
        except Exception:
            pass
        return True

    user32.EnumWindows(_EnumProc(_callback), 0)
    if not candidates:
        _CACHED_WIN = None
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    _CACHED_WIN = candidates[0][1]
    return _CACHED_WIN


def get_foreground_pid() -> tuple[int, int]:
    """Return (foreground_hwnd, foreground_pid) safely."""
    try:
        fg_hwnd = user32.GetForegroundWindow()
        if not fg_hwnd:
            return 0, 0
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(pid))
        return int(fg_hwnd), int(pid.value)
    except Exception:
        return 0, 0


def is_antigravity_active(win: Optional[WindowInfo], own_pid: int) -> bool:
    """Return True when the Antigravity window (or our own pet widget) holds foreground focus."""
    if win is None:
        return False
    fg_hwnd, fg_pid = get_foreground_pid()
    if fg_hwnd == win.hwnd:
        return True
    if win.pid > 0 and fg_pid == win.pid:
        return True
    if own_pid > 0 and fg_pid == own_pid:
        return True
    return False


def compute_ledge_bounds(
    win: Optional[WindowInfo],
    perch_mode: str,
    pet_size: int,
    perch_rel_x: float,
    perch_bottom_offset: int,
) -> tuple[int, int, int]:
    """Return (min_x, max_x, ground_bottom_y) where pet feet/bottom should rest."""
    screen = None
    if win is not None:
        screen = _screen_for_rect((win.left, win.top, win.right, win.bottom),
                                  _qt_screens(), physical=False)
    wa_left, wa_top, wa_right, wa_bottom = _available_area(screen) if screen else get_work_area()
    last_x = max(wa_left, wa_right - pet_size)

    def fit(left: int, right: int, ground: int) -> tuple[int, int, int]:
        # 跨屏或只剩一小段可见时，不让保底巡逻宽度把桌宠推到工作区外。
        left = min(last_x, max(wa_left, left))
        right = min(last_x, max(left, right))
        ground = min(wa_bottom, max(wa_top + pet_size, ground))
        return left, right, ground

    if win is None or perch_mode == "desktop":
        return fit(wa_left + 12, last_x - 12, wa_bottom)

    if perch_mode == "top_edge":
        return fit(win.left + 16, win.right - pet_size - 16, win.top + 8)

    if perch_mode == "custom":
        offset = max(48, min(win.height - 20, int(perch_bottom_offset)))
        return fit(win.left + 8, win.right - pet_size - 8, win.bottom - offset)

    # 默认沿聊天输入框上沿移动，空间不足时使用整个窗口。
    chat_left = win.left + int(win.width * 0.24)
    offset = max(80, min(win.height - 60, int(perch_bottom_offset)))
    bounds = fit(chat_left, win.right - pet_size - 28, win.bottom - offset)
    if bounds[0] == bounds[1]:
        return fit(win.left + 16, win.right - pet_size - 16, win.bottom - offset)
    return bounds
