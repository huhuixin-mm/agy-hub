"""Multi-character HiDPI Windows desktop pet + local Antigravity bridge."""

from __future__ import annotations

import json
import os
import random
import re
import secrets
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

from PyQt5.QtCore import QPoint, QSize, Qt, QTimer, pyqtSignal, QObject
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (
    QAction,
    QActionGroup,
    QApplication,
    QLabel,
    QMenu,
    QSystemTrayIcon,
    QWidget,
)

from animation import PetAnimator, RenderPose
from character_registry import (
    get_avatar_path,
    get_character,
    get_character_dir,
    get_sprite_dir,
    has_usable_sprites,
    list_characters,
)
from renderer import PetRenderer
from sprite_store import AnimatedClipPlayer, CharacterAssetPack, CharacterSpriteStore
from state_store import PLUGIN_ROOT, load_state, release_owner_state, update_state
from window_tracker import (
    compute_ledge_bounds,
    find_antigravity_window,
    get_work_area,
    is_antigravity_active,
)

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_INLINE_PATH_RE = re.compile(r"`(?:[A-Za-z]:\\|/|~/)[^`]+`")
_RAW_URL_RE = re.compile(r"https?://\S+")
_TABLE_LINE_RE = re.compile(r"^\s*\|.*\|\s*$", re.MULTILINE)
_RULE_LINE_RE = re.compile(r"^\s*[-*_]{3,}\s*$", re.MULTILINE)
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s,，。；;]+")

LOGO_PATH = PLUGIN_ROOT / "assets" / "logo.png"
_ALLOWED_EVENTS = frozenset({"thinking", "tool_start", "tool_done", "stop", "switch_character"})
_TRANSCRIPT_ROOT = (Path.home() / ".gemini" / "antigravity" / "brain").resolve()


def clean_for_bubble(markdown_text: str, max_chars: int = 140) -> str:
    """Strip code blocks, tables, URLs, and paths so only concise dialog lines remain."""
    if not markdown_text:
        return ""

    text = _CODE_BLOCK_RE.sub(" ", markdown_text)
    text = _TABLE_LINE_RE.sub(" ", text)
    text = _RULE_LINE_RE.sub(" ", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _INLINE_PATH_RE.sub(" ", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = _RAW_URL_RE.sub(" ", text)
    text = _WIN_PATH_RE.sub(" ", text)

    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
    text = re.sub(r"(?m)^\s*[-*+•]\s+", "", text)
    text = re.sub(r"(?m)^\s*\d+\.\s+", "", text)
    text = re.sub(r"(?m)^\s*>\s*", "", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = re.sub(r"[🧪💤🔬⚡🔴🟡🟢✅❌⚠️🐉🐋🌀✨🧡💖]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()

    if not text or len(text) <= max_chars:
        return text

    window = text[:max_chars]
    last_punct = max(
        window.rfind("。"),
        window.rfind("！"),
        window.rfind("？"),
        window.rfind("…"),
        window.rfind(". "),
        window.rfind("! "),
        window.rfind("? "),
    )
    if last_punct >= int(max_chars * 0.45):
        return window[: last_punct + 1].strip()
    return window.rstrip("，,;；、 ") + "……"


def _hex_to_qcolor(hex_str: str, alpha: int = 255, fallback: tuple[int, int, int] = (185, 58, 66)) -> QColor:
    c = QColor(hex_str)
    if not c.isValid():
        c = QColor(*fallback)
    c.setAlpha(alpha)
    return c


def _is_safe_transcript_path(raw_path: str) -> Optional[Path]:
    if not raw_path:
        return None
    try:
        p = Path(raw_path).resolve()
        if p.suffix.lower() != ".jsonl" or not p.is_file():
            return None
        p.relative_to(_TRANSCRIPT_ROOT)
        return p
    except Exception:
        return None


def _read_latest_response_from_tail(path: Path, tail_bytes: int = 131072) -> Optional[tuple[int, str]]:
    """Read only the tail of a JSONL transcript so long sessions never stall the pet."""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > tail_bytes:
                fh.seek(size - tail_bytes)
                fh.readline()  # discard partial first line
            raw = fh.read()
        lines = raw.decode("utf-8", errors="ignore").splitlines()
    except OSError:
        return None

    for idx_from_end, line in enumerate(reversed(lines)):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if (
            row.get("source") == "MODEL"
            and row.get("type") == "PLANNER_RESPONSE"
            and row.get("status") == "DONE"
            and row.get("content")
            and not row.get("tool_calls")
        ):
            step_idx = int(row.get("step_index") or (size + idx_from_end))
            cleaned = clean_for_bubble(str(row["content"]))
            if cleaned:
                return step_idx, cleaned
            return None
    return None


class EventBridge(QObject):
    event_received = pyqtSignal(dict)
    transcript_ready = pyqtSignal(str, int, str)


class _PetHttpHandler(BaseHTTPRequestHandler):
    bridge: Optional[EventBridge] = None
    pet_ref: Optional["CompanionPetWindow"] = None
    expected_token: str = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/health"):
            pet = self.pet_ref
            state = load_state()
            body = json.dumps(
                {
                    "status": "ok",
                    "activeCharacter": pet.character_id if pet else state.get("activeCharacter", "kurisu"),
                    "profile": pet.pack.profile if (pet and pet.pack) else "legacy",
                    "logicalSize": pet.logical_size if pet else 160,
                    "availableCharacters": [c.get("id") for c in list_characters()],
                    "personaActive": bool(state.get("personaActive", False)),
                    "perchMode": state.get("perchMode", "chatbox"),
                    "onlyOnAgyForeground": bool(state.get("onlyOnAgyForeground", True)),
                    "hideWhenAgyHidden": bool(state.get("hideWhenAgyHidden", True)),
                    "spritesLoaded": len(pet.pack.pose_paths) if (pet and pet.pack) else 0,
                    "clipsLoaded": sorted(pet.pack.clip_paths.keys()) if (pet and pet.pack) else [],
                    "activeClip": pet.clip_player.active_path.name if (pet and pet.clip_player.active_path) else None,
                    "pid": os.getpid(),
                },
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        if not self.path.startswith("/event"):
            self.send_response(404)
            self.end_headers()
            return

        if self.expected_token:
            provided = self.headers.get("X-Pet-Token", "")
            if provided != self.expected_token:
                self.send_response(403)
                self.end_headers()
                return

        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        raw = self.rfile.read(min(max(0, length), 65536)) if length > 0 else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            self.send_response(400)
            self.end_headers()
            return

        if not isinstance(data, dict) or str(data.get("event") or "") not in _ALLOWED_EVENTS:
            self.send_response(400)
            self.end_headers()
            return

        if self.bridge is not None:
            self.bridge.event_received.emit(data)
        resp = b'{"ok":true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)


class SpeechBubbleWidget(QWidget):
    """Floating translucent speech bubble positioned above the companion's head."""

    clicked = pyqtSignal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.PointingHandCursor)

        self._label = QLabel(self)
        self._label.setWordWrap(True)
        self._label.setFont(QFont("Microsoft YaHei UI", 9))
        self._label.setStyleSheet("color: #f4f1ec; background: transparent;")
        self._label.setMaximumWidth(260)

        self._border_color = QColor(220, 120, 110, 200)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def set_border_color(self, color: QColor) -> None:
        self._border_color = QColor(color)
        self.update()

    def show_message(self, text: str, duration_ms: int = 6500) -> None:
        clean = text.strip()
        if not clean:
            return
        if len(clean) > 120:
            clean = clean[:118].rstrip() + "……"
        self._label.setText(clean)
        self._label.adjustSize()
        pad_x, pad_y = 14, 10
        w = max(92, self._label.width() + pad_x * 2)
        h = max(36, self._label.height() + pad_y * 2 + 8)
        self._label.move(pad_x, pad_y)
        self.resize(w, h)
        self.show()
        self.raise_()
        self._hide_timer.start(duration_ms)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.hide()
            self.clicked.emit()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect().adjusted(1, 1, -2, -9)

        path = QPainterPath()
        path.addRoundedRect(
            float(rect.x()),
            float(rect.y()),
            float(rect.width()),
            float(rect.height()),
            11.0,
            11.0,
        )

        cx = self.width() / 2.0
        tail = QPainterPath()
        tail.moveTo(cx - 6, rect.bottom())
        tail.lineTo(cx, rect.bottom() + 7)
        tail.lineTo(cx + 6, rect.bottom())
        tail.closeSubpath()
        path = path.united(tail)

        painter.setPen(QPen(self._border_color, 1.4))
        painter.setBrush(QColor(24, 24, 30, 232))
        painter.drawPath(path)


class CompanionPetWindow(QWidget):
    """Main transparent HiDPI desktop companion widget."""

    def __init__(self, bridge: EventBridge) -> None:
        super().__init__(
            None,
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self.bridge = bridge
        self.bridge.event_received.connect(self.handle_external_event)
        self.bridge.transcript_ready.connect(self._on_transcript_ready)

        self.state = load_state()
        self.sprite_store = CharacterSpriteStore(max_cache_bytes=10 * 1024 * 1024)
        self.clip_player = AnimatedClipPlayer()
        self.animator = PetAnimator()
        self.renderer = PetRenderer()

        self.bubble = SpeechBubbleWidget()
        self.bubble.clicked.connect(self._stop_talking)

        self.character: dict[str, Any] = {}
        self.character_id: str = "kurisu"
        self.pack: Optional[CharacterAssetPack] = None
        self.logical_size: int = 160
        self.body_height: int = 150
        self._accent_color = QColor(185, 58, 66, 225)
        self._menu_select_hex = "#9b3b42"
        self._avatar_icons: dict[str, QIcon] = {}

        # Load initial character (fallback to kurisu if saved character is unavailable)
        initial_id = str(self.state.get("activeCharacter") or "kurisu")
        if not self._load_character_pack(initial_id, reset_pose=True):
            if initial_id != "kurisu":
                self._load_character_pack("kurisu", reset_pose=True)
                self.state = update_state(activeCharacter="kurisu")

        self.setFixedSize(self.logical_size, self.logical_size)
        self._apply_character_theme()

        # Interaction & click disambiguation state
        self._mouse_down = False
        self._dragging = False
        self._menu_open = False
        self._press_global = QPoint()
        self._drag_offset = QPoint()
        self._last_poke_ts = 0.0
        self.shown_steps: set[tuple[str, int]] = set()
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.timeout.connect(self._on_poked)

        # Window tracking state
        self._win_x = 800
        self._win_y = 440
        self._bounds_min = 100.0
        self._bounds_max = 1200.0
        self._bounds_ground = 600.0
        self._last_win = None
        self._screen_hooked = False
        self._current_pose = RenderPose(
            pose_key="idle",
            facing_right=False,
            scale_x=1.0,
            scale_y=1.0,
            angle_deg=0.0,
            offset_x=0.0,
            offset_y=0.0,
            shadow_lift=0.0,
            is_drag_anchor=False,
            is_talking=False,
            is_working=False,
            in_motion=False,
        )

        self._init_position()
        self._setup_tray()

        # Adaptive frame-pacing timer (60fps precise during motion, 25fps while resting)
        self._tick_timer = QTimer(self)
        self._tick_timer.setTimerType(Qt.PreciseTimer)
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start(16)

        # Window tracker timer (~8fps with O(1) HWND cache)
        self._win_timer = QTimer(self)
        self._win_timer.timeout.connect(self._on_track_window)
        self._win_timer.start(120)

    def _load_character_pack(self, char_id: str, reset_pose: bool = True) -> bool:
        target = get_character(char_id)
        cid = str(target.get("id") or "kurisu")
        dpr = max(1.0, float(self.devicePixelRatioF()))
        render_cfg = target.get("render") if isinstance(target.get("render"), dict) else {}
        est_size = int(render_cfg.get("logicalSize", 184 if render_cfg.get("profile") == "crosspet" else 160))
        self.sprite_store.set_decode_max_px(int(est_size * dpr) + 32)
        try:
            pack = self.sprite_store.prepare_character(
                target,
                get_sprite_dir(cid),
                get_character_dir(cid),
            )
        except Exception:
            return False

        self.clip_player.release()
        self.character = target
        self.character_id = cid
        self.pack = pack
        self.logical_size = pack.logical_size
        self.body_height = pack.body_height
        self.animator.configure_character(target, pack, reset_pose=reset_pose)
        return True

    def _pick_line(self, key: str, fallback: str = "") -> str:
        lines = self.character.get("lines") if isinstance(self.character.get("lines"), dict) else {}
        pool = lines.get(key)
        if isinstance(pool, list) and pool:
            return str(random.choice(pool))
        return fallback

    def _get_character_icon(self, char_id: str) -> QIcon:
        cached = self._avatar_icons.get(char_id)
        if cached is not None and not cached.isNull():
            return cached
        av_path = get_avatar_path(char_id)
        if av_path is not None:
            pm = QPixmap(str(av_path))
            if not pm.isNull():
                scaled = pm.scaled(QSize(48, 48), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                icon = QIcon(scaled)
                self._avatar_icons[char_id] = icon
                return icon
        if LOGO_PATH.exists():
            return QIcon(str(LOGO_PATH))
        return QIcon()

    def _apply_character_theme(self) -> None:
        theme = self.character.get("theme") if isinstance(self.character.get("theme"), dict) else {}
        self._accent_color = _hex_to_qcolor(str(theme.get("accent") or "#b93a42"), 225)
        self._menu_select_hex = str(theme.get("menuSelect") or "#9b3b42")
        border_col = _hex_to_qcolor(str(theme.get("bubbleBorder") or "#dc786e"), 205)
        self.bubble.set_border_color(border_col)
        if hasattr(self, "tray") and self.tray is not None:
            disp = str(self.character.get("displayName") or self.character_id)
            self.tray.setToolTip(f"{disp} · Anime & AI Companion")
            self.tray.setIcon(self._get_character_icon(self.character_id))

    def _switch_character(self, char_id: str, announce: bool = True) -> None:
        target = get_character(char_id)
        target_id = str(target.get("id") or "kurisu")
        if target_id == self.character_id and self.pack is not None:
            return

        old_size = self.logical_size
        old_center_x = self.animator.pet_x + old_size * 0.5
        old_ground_y = self.animator.ground_y

        # Atomic validate & load before mutating persisted state
        if not self._load_character_pack(target_id, reset_pose=True):
            return

        self.state = update_state(activeCharacter=target_id)
        if self.logical_size != old_size:
            self.setFixedSize(self.logical_size, self.logical_size)

        # Recompute bounds for the new logical size while preserving visual foot center
        win = self._last_win or find_antigravity_window()
        new_min, new_max, new_ground = compute_ledge_bounds(
            win,
            str(self.state.get("perchMode", "chatbox")),
            self.logical_size,
            float(self.state.get("perchRelX", 0.72)),
            int(self.state.get("perchBottomOffset", 148)),
        )
        self._bounds_min, self._bounds_max, self._bounds_ground = float(new_min), float(new_max), float(new_ground)
        new_x = max(float(new_min), min(float(new_max), old_center_x - self.logical_size * 0.5))
        self.animator.set_bounds(self._bounds_min, self._bounds_max, old_ground_y)
        self.animator.set_position(new_x, old_ground_y)
        self.animator.on_wake()

        self._apply_character_theme()
        self._refresh_tray_menu()
        self._apply_window_geometry()
        if announce:
            msg = self._pick_line("switchIn", f"{target.get('displayName', target_id)} 已切换就位！")
            self._say(msg, duration_ms=5200)
        self.update()

    def _init_position(self) -> None:
        win = find_antigravity_window()
        self._last_win = win
        rel_x = float(self.state.get("perchRelX", 0.72))
        min_x, max_x, ground_y = compute_ledge_bounds(
            win,
            str(self.state.get("perchMode", "chatbox")),
            self.logical_size,
            rel_x,
            int(self.state.get("perchBottomOffset", 148)),
        )
        self._bounds_min, self._bounds_max, self._bounds_ground = float(min_x), float(max_x), float(ground_y)
        span = max(1.0, self._bounds_max - self._bounds_min)
        start_x = self._bounds_min + span * rel_x
        self.animator.set_bounds(self._bounds_min, self._bounds_max, self._bounds_ground)
        self.animator.set_position(start_x, self._bounds_ground, facing_right=(rel_x <= 0.55))
        self._apply_window_geometry()

    def _ensure_screen_hook(self) -> None:
        if self._screen_hooked:
            return
        handle = self.windowHandle()
        if handle is not None:
            handle.screenChanged.connect(self._on_screen_changed)
            self._screen_hooked = True

    def _on_screen_changed(self, _screen) -> None:
        self._on_track_window()
        self.update()

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = None
            return
        self.tray = QSystemTrayIcon(self._get_character_icon(self.character_id), self)
        disp = str(self.character.get("displayName") or self.character_id)
        self.tray.setToolTip(f"{disp} · Anime & AI Companion")
        self.tray.activated.connect(self._on_tray_activated)
        self._tray_menu: Optional[QMenu] = None
        self._refresh_tray_menu()
        self.tray.show()

    def _refresh_tray_menu(self) -> None:
        if not hasattr(self, "tray") or self.tray is None:
            return
        self._tray_menu = self._build_context_menu()
        self.tray.setContextMenu(self._tray_menu)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self.show()
            self.raise_()
            self._toggle_persona()

    def _apply_window_geometry(self) -> bool:
        if self._dragging:
            return False
        x = int(round(self.animator.pet_x))
        ground_y = self.animator.fall_y if self.animator.falling else self.animator.ground_y
        y = int(round(ground_y - self.logical_size))
        moved = (self._win_x != x) or (self._win_y != y) or (self.x() != x) or (self.y() != y)
        if moved:
            self._win_x = x
            self._win_y = y
            self.move(x, y)
            if self.bubble.isVisible():
                self._position_bubble()
        return moved

    def _position_bubble(self) -> None:
        wa_l, wa_t, wa_r, wa_b = get_work_area()
        bx = self.x() + (self.logical_size - self.bubble.width()) // 2
        by = self.y() - self.bubble.height() + 10
        bx = max(wa_l + 6, min(wa_r - self.bubble.width() - 6, bx))
        if by < wa_t + 6:
            by = min(wa_b - self.bubble.height() - 6, self.y() + self.logical_size - 12)
        self.bubble.move(bx, by)

    def _stop_talking(self) -> None:
        self.animator.on_talk_stop()
        self.update()

    def _say(self, text: str, duration_ms: int = 6500) -> None:
        if self.isVisible():
            self.bubble.show_message(text, duration_ms=duration_ms)
            self._position_bubble()
            self.animator.on_talk_start(min(3.4, max(1.5, len(text) * 0.04)))

    def _set_persona_active(self, active: bool, announce: bool = True) -> None:
        if bool(self.state.get("personaActive", False)) == active:
            return
        self.state = update_state(personaActive=active)
        if active:
            self.animator.on_wake()
            if announce:
                self._say(self._pick_line("wake", "搭档模式已开启！"), duration_ms=6500)
        else:
            self.animator.on_standby()
            if announce:
                self._say(self._pick_line("standby", "已切回待机模式。"), duration_ms=4200)
        self._refresh_tray_menu()
        self.update()

    def _toggle_persona(self) -> None:
        cur = bool(self.state.get("personaActive", False))
        self._set_persona_active(not cur, announce=True)

    # ---- Hook / HTTP event handling ----

    def handle_external_event(self, payload: dict[str, Any]) -> None:
        ev = str(payload.get("event") or "")
        root_cid = str(payload.get("rootConversationId") or payload.get("conversationId") or "default")
        cid = str(payload.get("conversationId") or "default")
        active = bool(self.state.get("personaActive", False))

        if ev == "thinking":
            self.animator.on_thinking(root_cid, ttl_sec=45.0)
        elif ev == "tool_start":
            self.animator.on_tool_start(
                root_cid,
                str(payload.get("toolCallId") or ""),
                str(payload.get("tool") or ""),
                ttl_sec=90.0,
            )
        elif ev == "tool_done":
            has_err = bool(payload.get("hasError"))
            self.animator.on_tool_done(
                root_cid,
                str(payload.get("toolCallId") or ""),
                str(payload.get("tool") or ""),
                has_err,
            )
            if active and has_err:
                self._say(self._pick_line("error", "刚才好像报错了，我看一眼。"), duration_ms=4200)
        elif ev == "switch_character":
            target_id = str(payload.get("characterId") or "")
            if target_id:
                self._switch_character(target_id, announce=True)
        elif ev == "stop":
            reason = str(payload.get("terminationReason") or "")
            self.animator.on_stop(root_cid, termination_reason=reason)
            if active:
                tpath = str(payload.get("transcriptPath") or "")
                if tpath:
                    self._fetch_transcript_async(cid, tpath)
        self.update()

    def _fetch_transcript_async(self, cid: str, raw_path: str) -> None:
        safe = _is_safe_transcript_path(raw_path)
        if safe is None:
            return

        def _worker() -> None:
            res = _read_latest_response_from_tail(safe)
            if res is not None:
                step_idx, cleaned = res
                self.bridge.transcript_ready.emit(cid, step_idx, cleaned)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_transcript_ready(self, cid: str, step_idx: int, cleaned: str) -> None:
        if not bool(self.state.get("personaActive", False)):
            return
        key = (cid, step_idx)
        if key in self.shown_steps:
            return
        self.shown_steps.add(key)
        if len(self.shown_steps) > 100:
            self.shown_steps.clear()
        self._say(cleaned, duration_ms=max(6500, min(14000, len(cleaned) * 95)))

    # ---- Tracking & Animation Loop ----

    def _should_be_visible(self, win) -> bool:
        if self._dragging or self._menu_open:
            return True
        if win is None:
            return not bool(self.state.get("hideWhenAgyHidden", True))
        if bool(self.state.get("onlyOnAgyForeground", True)):
            return is_antigravity_active(win, os.getpid())
        return True

    def _on_track_window(self) -> None:
        if self._dragging:
            return
        win = find_antigravity_window()
        self._last_win = win
        if not self._should_be_visible(win):
            if self.isVisible():
                self.hide()
            if self.bubble.isVisible():
                self.bubble.hide()
            if self._tick_timer.isActive():
                self._tick_timer.stop()
            # Release decoded image & clip memory while hidden so background RAM stays minimal
            self.clip_player.release()
            self.sprite_store.trim_memory()
            return

        new_min, new_max, new_ground = compute_ledge_bounds(
            win,
            str(self.state.get("perchMode", "chatbox")),
            self.logical_size,
            float(self.state.get("perchRelX", 0.72)),
            int(self.state.get("perchBottomOffset", 148)),
        )
        # Detect BOTH horizontal window drag and resize/vertical moves
        if (
            abs(new_min - self._bounds_min) > 1.0
            or abs(new_max - self._bounds_max) > 1.0
            or abs(new_ground - self._bounds_ground) > 1.0
        ):
            old_range = (self._bounds_min, self._bounds_max)
            self._bounds_min, self._bounds_max, self._bounds_ground = (
                float(new_min),
                float(new_max),
                float(new_ground),
            )
            self.animator.set_bounds(
                self._bounds_min,
                self._bounds_max,
                self._bounds_ground,
                remap_from=old_range,
            )
            self._apply_window_geometry()

        if not self.isVisible():
            self._apply_window_geometry()
            self.show()
            self._ensure_screen_hook()
        if not self._tick_timer.isActive():
            self._tick_timer.start(16)

    def _on_tick(self) -> None:
        now = time.monotonic()
        active = bool(self.state.get("personaActive", False))
        pose, geom_dirty = self.animator.tick(now, self._win_x, active)
        self._current_pose = pose
        if geom_dirty:
            self._apply_window_geometry()

        target_ms = 16 if pose.in_motion else 33
        if self._tick_timer.interval() != target_ms:
            self._tick_timer.setInterval(target_ms)
        self.update()

    # ---- Mouse interactions ----

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._mouse_down = True
            self._dragging = False
            self._press_global = event.globalPos()
            self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()
        elif event.button() == Qt.RightButton:
            self._click_timer.stop()
            self._menu_open = True
            try:
                menu = self._build_context_menu()
                menu.exec_(event.globalPos())
            finally:
                self._menu_open = False
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._mouse_down and (event.buttons() & Qt.LeftButton):
            dist = (event.globalPos() - self._press_global).manhattanLength()
            if not self._dragging and dist > 6:
                self._click_timer.stop()
                self._dragging = True
                self.animator.on_drag_start(float(event.globalPos().x()))
                self._say(self._pick_line("drag", "喂！别拎着我啊！"), duration_ms=2800)
            if self._dragging:
                self.animator.on_drag_move(float(event.globalPos().x()))
                new_pos = event.globalPos() - self._drag_offset
                self._win_x = new_pos.x()
                self._win_y = new_pos.y()
                self.move(new_pos)
                if self.bubble.isVisible():
                    self._position_bubble()
                self.update()
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            return
        was_dragging = self._dragging
        self._mouse_down = False
        self._dragging = False

        if was_dragging:
            self._on_drag_dropped()
        else:
            # Delay single-click slightly so double-click toggles cleanly without double firing
            delay = min(230, max(140, QApplication.doubleClickInterval() // 2))
            self._click_timer.start(delay)
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._click_timer.stop()
            self._toggle_persona()
            event.accept()

    def _on_poked(self) -> None:
        now = time.monotonic()
        if not bool(self.state.get("personaActive", False)):
            self._set_persona_active(True, announce=True)
            self._last_poke_ts = now
            return

        if now - self._last_poke_ts < 2.2:
            return
        self._last_poke_ts = now
        self.animator.on_poke(now)
        self._say(self._pick_line("poke", "别乱戳啦！"), duration_ms=5200)
        self.update()

    def _on_drag_dropped(self) -> None:
        win = find_antigravity_window()
        cur_x = float(self.x())
        cur_ground_y = float(self.y() + self.logical_size)

        if win is not None and (
            bool(self.state.get("onlyOnAgyForeground", True))
            or (
                (win.left - 40 <= cur_x <= win.right + 10)
                and (win.top - 80 <= cur_ground_y <= win.bottom + 40)
            )
        ):
            clamped_x = max(float(win.left + 8), min(float(win.right - self.logical_size - 8), cur_x))
            clamped_ground_y = max(float(win.top + 48), min(float(win.bottom - 20), cur_ground_y))
            rel_x = max(0.0, min(1.0, (clamped_x - win.left) / max(1.0, win.width - self.logical_size)))
            bottom_offset = max(48, min(win.height - 20, int(round(win.bottom - clamped_ground_y))))
            self.state = update_state(
                perchMode="custom",
                perchRelX=round(rel_x, 3),
                perchBottomOffset=bottom_offset,
            )
            min_x, max_x, target_ground_y = compute_ledge_bounds(
                win, "custom", self.logical_size, rel_x, bottom_offset
            )
            self._bounds_min, self._bounds_max, self._bounds_ground = (
                float(min_x),
                float(max_x),
                float(target_ground_y),
            )
            self.animator.set_bounds(self._bounds_min, self._bounds_max, self._bounds_ground)
            self.animator.on_drag_drop(clamped_x, cur_ground_y, self._bounds_ground)
        else:
            self.state = update_state(perchMode="desktop")
            min_x, max_x, ground_y = compute_ledge_bounds(None, "desktop", self.logical_size, 0.7, 148)
            self._bounds_min, self._bounds_max, self._bounds_ground = (
                float(min_x),
                float(max_x),
                float(ground_y),
            )
            self.animator.set_bounds(self._bounds_min, self._bounds_max, self._bounds_ground)
            self.animator.on_drag_drop(cur_x, cur_ground_y, self._bounds_ground)

        if not bool(self.state.get("personaActive", False)):
            self._set_persona_active(True, announce=True)
        self._apply_window_geometry()
        self.update()

    # ---- Context Menu ----

    def _build_context_menu(self) -> QMenu:
        menu = QMenu()
        menu.setStyleSheet(
            "QMenu { background: #1e1c24; color: #f3efe9; border: 1px solid #483d4a; padding: 4px; }"
            "QMenu::item { padding: 6px 18px; border-radius: 4px; }"
            f"QMenu::item:selected {{ background: {self._menu_select_hex}; }}"
        )

        active = bool(self.state.get("personaActive", False))
        disp_name = str(self.character.get("displayName") or self.character_id)
        emoji = str(self.character.get("emoji") or "✨")
        toggle_act = QAction(
            "💤 切回待机模式 (恢复默认 AGY)" if active else f"{emoji} 唤醒 {disp_name} (开启搭档模式)",
            menu,
        )
        toggle_act.triggered.connect(self._toggle_persona)
        menu.addAction(toggle_act)

        # Character switcher submenu with real avatars
        char_menu = menu.addMenu(f"👤 切换角色 ({disp_name})")
        char_group = QActionGroup(char_menu)
        for char_cfg in list_characters():
            cid = str(char_cfg.get("id") or "")
            cname = str(char_cfg.get("displayName") or cid)
            cemoji = str(char_cfg.get("emoji") or "✨")
            usable = has_usable_sprites(cid)
            label = f"{cemoji} {cname}" + ("" if usable else " (素材缺失)")
            c_act = QAction(self._get_character_icon(cid), label, char_menu)
            c_act.setCheckable(True)
            c_act.setChecked(cid == self.character_id)
            c_act.setEnabled(usable)
            c_act.triggered.connect(
                lambda _checked=False, target=cid: self._switch_character(target, announce=True)
            )
            char_group.addAction(c_act)
            char_menu.addAction(c_act)

        menu.addSeparator()

        # Perch location submenu
        perch_menu = menu.addMenu("📍 停靠位置")
        perch_group = QActionGroup(perch_menu)
        cur_perch = str(self.state.get("perchMode", "chatbox"))
        perch_items = [
            ("chatbox", "趴在聊天框上方 (默认)", 148),
            ("top_edge", "停靠在 AGY 窗口顶边", 148),
            ("desktop", "桌面自由漫步", 148),
            ("custom", "锁定当前拖拽位置", int(self.state.get("perchBottomOffset", 148))),
        ]
        for key, label, default_offset in perch_items:
            act = QAction(label, perch_menu, checkable=True)
            act.setChecked(cur_perch == key)
            act.triggered.connect(lambda _checked=False, k=key, off=default_offset: self._change_perch(k, off))
            perch_group.addAction(act)
            perch_menu.addAction(act)

        perch_menu.addSeparator()
        only_agy_act = QAction("📌 仅在 Antigravity 页面显示", perch_menu, checkable=True)
        only_agy_act.setChecked(bool(self.state.get("onlyOnAgyForeground", True)))
        only_agy_act.triggered.connect(self._toggle_only_agy)
        perch_menu.addAction(only_agy_act)

        # Pose actions tailored to profile
        pose_menu = menu.addMenu("🎭 主动动作")
        drink_label = str(self.character.get("drinkLabel") or "专属休闲动作")
        is_crosspet = self.pack is not None and self.pack.profile == "crosspet"
        if is_crosspet:
            pose_items = [
                ("hop", "欢快跳两步"),
                ("pat", "摸摸头"),
                ("drink", drink_label),
                ("stretch", "伸个懒腰"),
                ("hum", "哼个小曲"),
                ("happy", "开心连跳"),
                ("sleeping", "打个小盹"),
            ]
            # Append character-unique signature animations when owned
            extras = [
                ("float", "反重力飘浮"),
                ("swim", "深海游一圈"),
                ("eat", "干饭时间"),
                ("slack", "摸五分钟鱼"),
                ("drawing", "随手画张图"),
                ("reading", "认真翻翻书"),
            ]
            for ek, el in extras:
                if self.pack is not None and self.pack.has_pose(ek):
                    pose_items.append((ek, el))
        else:
            pose_items = [
                ("walk", "走两步"),
                ("lie", "趴下来看聊天框"),
                ("sit", "坐下晃腿"),
                ("drink", drink_label),
            ]
        for pk, pl in pose_items:
            pa = QAction(pl, pose_menu)
            pa.triggered.connect(lambda _c=False, p=pk: self._force_pose(p))
            pose_menu.addAction(pa)

        menu.addSeparator()
        reload_act = QAction("🔄 重新扫描素材 / 动画片段", menu)
        reload_act.triggered.connect(self._reload_current_character)
        menu.addAction(reload_act)

        quit_act = QAction("退出桌宠", menu)
        quit_act.triggered.connect(QApplication.instance().quit)
        menu.addAction(quit_act)
        return menu

    def _reload_current_character(self) -> None:
        if self._load_character_pack(self.character_id, reset_pose=False):
            n_clips = len(self.pack.clip_paths) if self.pack else 0
            self._say(f"素材已热重载（含 {n_clips} 个高清动画片段）", duration_ms=3200)
            self._refresh_tray_menu()
            self.update()

    def _change_perch(self, mode: str, bottom_offset: int) -> None:
        self.state = update_state(perchMode=mode, perchBottomOffset=bottom_offset)
        self._on_track_window()

    def _toggle_only_agy(self, checked: bool) -> None:
        self.state = update_state(onlyOnAgyForeground=bool(checked), hideWhenAgyHidden=bool(checked))
        self._on_track_window()

    def _force_pose(self, pose: str) -> None:
        self.animator.force_action(pose)
        action_lines = {
            "pat": self._pick_line("poke", "嘿嘿～"),
            "float": "反——重——力——飘起来啦✦",
            "swim": "深海游一圈～咕噜咕噜🐋",
            "eat": "开饭啦！白饭最好吃～",
            "slack": "摸鱼中……五分钟，就五分钟！",
            "sleeping": "zZz……打个小盹",
            "stretch": "伸——个——懒——腰——",
            "hum": "♪ 哼哼～",
            "drawing": "构图中……随手画一张！",
            "reading": "翻翻书，看看这里写了什么～",
        }
        msg = action_lines.get(pose)
        if msg:
            self._say(msg, duration_ms=3600)
        self._on_tick()

    # ---- Painting ----

    def paintEvent(self, _event) -> None:  # noqa: N802
        if self.pack is None:
            return
        now = time.monotonic()
        pose = self._current_pose
        clip_path = self.pack.resolve_clip_path(pose.pose_key)
        if clip_path is not None:
            dpr = max(1.0, float(self.devicePixelRatioF()))
            max_px = max(160, min(384, int(self.logical_size * dpr) + 16))
            mirror = self.pack.allow_mirror and (
                (pose.pose_key in self.pack.native_right_poses) != pose.facing_right
            )
            img, _ = self.clip_player.get_frame(clip_path, now, mirror=mirror, max_px=max_px)
        else:
            if self.clip_player.is_active:
                self.clip_player.release()
            img = self.sprite_store.get_image(self.pack, pose.pose_key, facing_right=pose.facing_right)
        active = bool(self.state.get("personaActive", False))
        badge_label = str(self.character.get("badgeLabel") or "ON")
        is_wide_lie = pose.pose_key.startswith("lie") or pose.pose_key.startswith("sleeping")
        self.renderer.paint(
            self,
            img,
            pose,
            self.logical_size,
            self.body_height,
            is_wide_lie,
            active,
            self._accent_color,
            badge_label,
            now,
        )


def main() -> int:
    state = load_state()
    port = int(state.get("port", 18765))
    instance_token = secrets.token_hex(16)

    # Acquire OS localhost port FIRST as single-instance lock before mutating runtime state
    bridge = EventBridge()
    _PetHttpHandler.bridge = bridge
    _PetHttpHandler.expected_token = instance_token
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), _PetHttpHandler)
    except OSError:
        # Another instance already owns the port; exit cleanly without touching its state
        return 0

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    if hasattr(Qt, "HighDpiScaleFactorRoundingPolicy"):
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    owner_pid = os.getpid()
    update_state(personaActive=False, petPid=owner_pid, instanceToken=instance_token)

    pet = CompanionPetWindow(bridge)
    _PetHttpHandler.pet_ref = pet

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    def _cleanup() -> None:
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
        release_owner_state(owner_pid, instance_token)

    app.aboutToQuit.connect(_cleanup)
    signal.signal(signal.SIGINT, lambda *_: app.quit())

    pet._on_track_window()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
