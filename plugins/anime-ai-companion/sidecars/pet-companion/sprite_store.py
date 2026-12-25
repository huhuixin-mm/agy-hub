"""低内存立绘缓存 + 流式动态 WebP/GIF 片段播放器。

内存控制策略：
1. 静态立绘按目标显示尺寸缩放解码，默认总缓存上限 10 MiB（隐藏时自动释放）。
2. 高帧率动画片段（characters/<id>/clips/<pose>.webp）仅在内存中保留压缩字节流
   与当前 1 帧 Premultiplied ARGB 图像（约 0.4–0.6 MiB），循环播放零磁盘 IO。
"""

from __future__ import annotations

import math
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from PyQt5.QtCore import QBuffer, QByteArray, QIODevice, QSize
from PyQt5.QtGui import QImage, QImageReader

_VARIANT = re.compile(r"^(.*?)(?:-(\d+))?$")
_EXACT = {"idle-blink", "edge_left", "edge_right", "edge_left_peek",
          "edge_right_peek", "busy_left", "busy_right"}
_EXCLUDED = {"mini", "avatar", "portrait", "portrait-card"}
_WORK = ("thinking", "think")
_FALLBACKS = {
    **dict.fromkeys(("reading", "writing", "searching", "running", "delegating"), _WORK),
    "thinking": ("think",),
    "happy": ("proud", "blush"),
    "proud": ("happy", "blush"),
    "oops": ("surprised", "blush"),
    "pat": ("coaxed", "happy", "blush"),
    "coaxed": ("pat", "happy", "blush"),
    "drag": ("surprised", "dizzy"),
    "sleeping": ("yawn", "lie"),
    "yawn": ("sleeping", "lie"),
    "stretch": ("hum", "drink"),
    "hum": ("stretch",),
    "lie": ("sleeping",),
    "blush": ("pat", "happy"),
}


@dataclass
class CharacterAssetPack:
    profile: str
    logical_size: int
    body_height: int
    allow_mirror: bool
    native_right_poses: set[str]
    avatar_path: Path | None
    pose_paths: dict[str, Path]
    variants: dict[str, tuple[str, ...]]
    clip_paths: dict[str, Path] = field(default_factory=dict)
    _generation: object = field(default_factory=object, init=False, repr=False, compare=False)

    def has_pose(self, name: str) -> bool:
        return name in self.pose_paths or name in self.variants or name in self.clip_paths

    def resolve_clip_path(self, pose_key: str) -> Optional[Path]:
        if not self.clip_paths:
            return None
        if pose_key in self.clip_paths:
            return self.clip_paths[pose_key]
        if pose_key.startswith("walk") and "walk" in self.clip_paths:
            return self.clip_paths["walk"]
        base = pose_key.split("-", 1)[0]
        if base in self.clip_paths:
            return self.clip_paths[base]
        return None

    @property
    def has_blink(self) -> bool:
        return "idle-blink" in self.pose_paths

    @property
    def has_walk4(self) -> bool:
        return all(self.has_pose(f"walk{i}") for i in range(1, 5))

    def resolve_semantic_pose(self, semantic: str, variant_seed: int = 0) -> str:
        fallbacks = _FALLBACKS.get(semantic, ())
        if semantic == "drag" and self.profile != "crosspet":
            fallbacks = ()
        for name in (semantic, *fallbacks):
            if name in self.clip_paths:
                return name
            pool = self.variants.get(name)
            if pool:
                return pool[variant_seed % len(pool)]
            if name in self.pose_paths:
                return name
        return "idle"


class AnimatedClipPlayer:
    """Single-frame-in-RAM streaming decoder for animated WebP/GIF clips (~0.5 MiB RAM)."""

    def __init__(self) -> None:
        self._path: Optional[Path] = None
        self._mirror: bool = False
        self._max_px: int = 256
        self._raw_bytes: Optional[QByteArray] = None
        self._buffer: Optional[QBuffer] = None
        self._reader: Optional[QImageReader] = None
        self._current: Optional[QImage] = None
        self._next_frame_at: float = 0.0
        self._frame_delay_sec: float = 0.083
        self._frame_index: int = 0

    @property
    def active_path(self) -> Optional[Path]:
        return self._path

    @property
    def is_active(self) -> bool:
        return self._path is not None and self._current is not None

    def release(self) -> None:
        """Immediately release decoded frame and compressed byte buffer."""
        self._path = None
        self._reader = None
        if self._buffer is not None:
            try:
                self._buffer.close()
            except Exception:
                pass
        self._buffer = None
        self._raw_bytes = None
        self._current = None
        self._next_frame_at = 0.0
        self._frame_index = 0

    def _open_reader(self) -> bool:
        if self._raw_bytes is None:
            return False
        if self._buffer is not None:
            try:
                self._buffer.close()
            except Exception:
                pass
        buf = QBuffer()
        buf.setData(self._raw_bytes)
        if not buf.open(QIODevice.ReadOnly):
            return False
        reader = QImageReader(buf)
        orig = reader.size()
        if orig.isValid() and max(orig.width(), orig.height()) > self._max_px:
            scaled = orig.scaled(QSize(self._max_px, self._max_px), 1)  # Qt.KeepAspectRatio == 1
            reader.setScaledSize(scaled)
        self._buffer = buf
        self._reader = reader
        return True

    def _read_next_frame(self, now: float) -> bool:
        if self._reader is None and not self._open_reader():
            return False
        assert self._reader is not None
        img = self._reader.read()
        if img.isNull():
            # End of animated WebP stream: rewind cheaply from in-RAM QBuffer (zero disk I/O)
            if not self._open_reader():
                return False
            assert self._reader is not None
            img = self._reader.read()
            if img.isNull():
                return False
            self._frame_index = 0
        else:
            self._frame_index += 1

        delay_ms = self._reader.nextImageDelay()
        if delay_ms <= 0:
            delay_ms = 83
        delay_ms = max(33, min(1000, delay_ms))
        self._frame_delay_sec = delay_ms / 1000.0
        self._next_frame_at = now + self._frame_delay_sec

        img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        if self._mirror:
            img = img.mirrored(True, False)
        self._current = img
        return True

    def get_frame(self, path: Path, now: float, mirror: bool = False, max_px: int = 256) -> tuple[Optional[QImage], bool]:
        """Return (current_frame, frame_advanced). Loads/switches clip on demand."""
        need_load = (self._path != path) or (self._max_px != max_px)
        if need_load:
            self.release()
            try:
                data = path.read_bytes()
            except OSError:
                return None, False
            self._path = path
            self._mirror = mirror
            self._max_px = max(64, max_px)
            self._raw_bytes = QByteArray(data)
            if not self._open_reader() or not self._read_next_frame(now):
                self.release()
                return None, False
            return self._current, True

        if mirror != self._mirror:
            self._mirror = mirror
            if self._current is not None:
                self._current = self._current.mirrored(True, False)
                return self._current, True

        if now >= self._next_frame_at:
            if self._read_next_frame(now):
                return self._current, True
        return self._current, False


def _is_animated_file(path: Path) -> bool:
    try:
        reader = QImageReader(str(path))
        return reader.supportsAnimation() and reader.imageCount() > 1
    except Exception:
        return False


class CharacterSpriteStore:
    def __init__(self, max_cache_bytes: int = 10 * 1024 * 1024):
        self.max_cache_bytes = max(0, max_cache_bytes)
        self._cache: OrderedDict[tuple[object, Path, bool, int], QImage] = OrderedDict()
        self._cache_bytes = 0
        self._decode_max_px: int = 280

    def set_decode_max_px(self, max_px: int) -> None:
        clamped = max(160, min(512, int(max_px)))
        if abs(clamped - self._decode_max_px) >= 16:
            self._decode_max_px = clamped
            self.trim_memory()

    def trim_memory(self) -> None:
        """Release all cached static sprites (called when pet hides or switches character)."""
        self._cache.clear()
        self._cache_bytes = 0

    def prepare_character(self, char_cfg: dict[str, Any], sprite_dir: Path,
                          char_dir: Path | None = None) -> "CharacterAssetPack":
        render = char_cfg.get("render") or {}
        crosspet = render.get("profile") == "crosspet"
        paths: dict[str, Path] = {}
        clips: dict[str, Path] = {}

        if sprite_dir.is_dir():
            for path in sprite_dir.iterdir():
                ext = path.suffix.lower()
                if ext in {".webp", ".png"} and path.is_file():
                    if ext == ".webp" and _is_animated_file(path):
                        clips[path.stem] = path
                    if ext == ".webp" or path.stem not in paths:
                        paths[path.stem] = path

        # Dedicated animated clips directory: characters/<id>/clips/<pose>.webp|.gif
        if char_dir is not None:
            clips_dir = char_dir / "clips"
            if clips_dir.is_dir():
                for path in sorted(clips_dir.iterdir()):
                    ext = path.suffix.lower()
                    if ext in {".webp", ".gif"} and path.is_file() and _is_animated_file(path):
                        clips[path.stem] = path

        groups: dict[str, list[tuple[int, str]]] = {}
        poses: dict[str, Path] = {}
        for name, path in paths.items():
            base, number = _VARIANT.fullmatch(name).groups()
            if base in _EXCLUDED or base.startswith("fest_"):
                continue
            poses[name] = path
            if base not in _EXACT:
                groups.setdefault(base, []).append((int(number) if number else -1, name))
        variants = {base: tuple(name for _, name in sorted(items))
                    for base, items in groups.items()}

        avatars = [sprite_dir / "avatar.webp", sprite_dir / "avatar.png"]
        if char_dir is not None and render.get("avatar"):
            avatars.insert(0, char_dir / render["avatar"])

        logical_size = int(render.get("logicalSize", 184 if crosspet else 160))
        body_height = int(render.get("bodyHeight", 156 if crosspet else 150))
        pack = CharacterAssetPack(
            profile="crosspet" if crosspet else "legacy",
            logical_size=logical_size,
            body_height=body_height,
            allow_mirror=bool(render.get("mirror", not crosspet)),
            native_right_poses=set(char_cfg.get("nativeRightPoses") or ()),
            avatar_path=next((p for p in avatars if p.is_file()), None),
            pose_paths=poses,
            variants=variants,
            clip_paths=clips,
        )
        if ("idle" not in poses and "idle" not in clips):
            raise ValueError(f"缺少 idle 立绘或动画片段: {sprite_dir}")
        if "idle" in poses and self.get_image(pack, "idle") is None:
            raise ValueError(f"无法解码 idle 立绘: {sprite_dir}")

        # Keep cache tight on character switch: drop previous character's sprites
        self.trim_memory()
        if "idle" in poses:
            self.get_image(pack, "idle")
        if pack.has_blink:
            self.get_image(pack, "idle-blink")
        return pack

    def _load(self, pack: CharacterAssetPack, path: Path, mirror: bool) -> Optional[QImage]:
        max_px = self._decode_max_px
        key = (pack._generation, path, mirror, max_px)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]

        if mirror:
            original = self._load(pack, path, False)
            if original is None:
                return None
            image = original.mirrored(True, False)
        else:
            reader = QImageReader(str(path))
            orig = reader.size()
            if orig.isValid() and max(orig.width(), orig.height()) > max_px:
                reader.setScaledSize(orig.scaled(QSize(max_px, max_px), 1))
            image = reader.read()
            if image.isNull():
                return None
            image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)

        if image.isNull():
            return None
        size = image.sizeInBytes()
        if size <= self.max_cache_bytes:
            while self._cache_bytes + size > self.max_cache_bytes and self._cache:
                _, evicted = self._cache.popitem(last=False)
                self._cache_bytes -= evicted.sizeInBytes()
            self._cache[key] = image
            self._cache_bytes += size
        return image

    def get_image(self, pack: CharacterAssetPack, pose_key: str,
                  facing_right: bool = True) -> Optional[QImage]:
        path = pack.pose_paths.get(pose_key)
        if path is None:
            return None
        mirror = pack.allow_mirror and ((pose_key in pack.native_right_poses) != facing_right)
        return self._load(pack, path, mirror)

    def get_avatar_image(self, pack: CharacterAssetPack) -> Optional[QImage]:
        if pack.avatar_path is not None:
            avatar = self._load(pack, pack.avatar_path, False)
            if avatar is not None:
                return avatar
        return self.get_image(pack, "idle")
