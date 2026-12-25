"""Stdlib-only character registry for Multi-Character Anime Companion.

Imported by both agy_hook.py (fast CLI hook) and pet_app.py (PyQt5 desktop pet).
Uses an mtime-checked in-memory cache so lookups never rescan disk on every call.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
CHARACTERS_DIR = PLUGIN_ROOT / "characters"
LEGACY_SPRITE_DIR = PLUGIN_ROOT / "assets" / "sprites"
DEFAULT_CHARACTER_ID = "kurisu"

_FALLBACK_CHAR: dict[str, Any] = {
    "id": "kurisu",
    "order": 1,
    "displayName": "牧濑红莉栖",
    "englishName": "Makise Kurisu",
    "badgeLabel": "ON",
    "emoji": "🧪",
    "drinkLabel": "喝口 Dr Pepper",
    "theme": {
        "accent": "#b93a42",
        "bubbleBorder": "#dc786e",
        "menuSelect": "#9b3b42",
    },
    "nativeRightPoses": ["walk1", "walk2", "walk3", "walk4"],
    "lines": {
        "wake": ["干嘛突然戳我啊……算了，是代码出漏洞了还是实验卡住了？发过来吧。"],
        "poke": ["都说了别乱戳……刚才那个问题验证完了吗？"],
        "standby": ["好，那我先去旁边待机了，有需要随时再叫我。"],
        "drag": ["喂！别揪着白大褂领子拎我啊！"],
        "error": ["嗯？刚才那个步骤好像报错了，我看一眼。"],
        "switchIn": ["牧濑红莉栖，归位。有什么需要验证的？"],
    },
    "wakeBanner": "🧪 *桌宠联动：牧濑红莉栖已唤醒，搭档模式已开启*",
    "standbyBanner": "💤 *桌宠联动：牧濑红莉栖已切回待机模式*",
    "personaDirective": (
        "[桌宠联动：牧濑红莉栖搭档模式已激活]\n"
        "请在本会话后续轮次中保持牧濑红莉栖（18岁实证主义神经科学家、Lab Member 004）的人设与科研级工程协作风格，"
        "直至桌宠切回待机或切换角色。所有代码、注释、命令与技术文档必须保持 100% 专业规范中性。"
    ),
}

_CACHE_SIGNATURE: tuple[tuple[str, int], ...] | None = None
_CACHE_LIST: list[dict[str, Any]] = []
_CACHE_BY_ID: dict[str, dict[str, Any]] = {}


def _load_json(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and data.get("id"):
            return data
    except Exception:
        pass
    return None


def _scan_signature() -> tuple[tuple[str, int], ...]:
    if not CHARACTERS_DIR.is_dir():
        return ()
    sig: list[tuple[str, int]] = []
    for entry in sorted(CHARACTERS_DIR.iterdir()):
        if not entry.is_dir():
            continue
        cfg_path = entry / "character.json"
        if cfg_path.is_file():
            try:
                sig.append((entry.name, cfg_path.stat().st_mtime_ns))
            except OSError:
                pass
    return tuple(sig)


def _refresh_cache_if_needed(force: bool = False) -> None:
    global _CACHE_SIGNATURE, _CACHE_LIST, _CACHE_BY_ID
    sig = _scan_signature()
    if not force and sig == _CACHE_SIGNATURE and _CACHE_LIST:
        return

    chars: list[dict[str, Any]] = []
    if CHARACTERS_DIR.is_dir():
        for entry in sorted(CHARACTERS_DIR.iterdir()):
            if not entry.is_dir():
                continue
            cfg = _load_json(entry / "character.json")
            if cfg is not None:
                chars.append(cfg)
    if not chars:
        chars = [dict(_FALLBACK_CHAR)]
    chars.sort(key=lambda c: (int(c.get("order", 999)), str(c.get("id", ""))))
    _CACHE_SIGNATURE = sig
    _CACHE_LIST = chars
    _CACHE_BY_ID = {str(c.get("id", "")).lower(): c for c in chars}


def invalidate_cache() -> None:
    global _CACHE_SIGNATURE
    _CACHE_SIGNATURE = None


def list_characters() -> list[dict[str, Any]]:
    _refresh_cache_if_needed()
    return list(_CACHE_LIST)


def get_character(char_id: str | None) -> dict[str, Any]:
    _refresh_cache_if_needed()
    cid = (char_id or DEFAULT_CHARACTER_ID).strip().lower()
    if cid in _CACHE_BY_ID:
        return _CACHE_BY_ID[cid]
    if DEFAULT_CHARACTER_ID in _CACHE_BY_ID:
        return _CACHE_BY_ID[DEFAULT_CHARACTER_ID]
    return _CACHE_LIST[0]


def get_character_dir(char_id: str | None) -> Path:
    char = get_character(char_id)
    cid = str(char.get("id", DEFAULT_CHARACTER_ID))
    return CHARACTERS_DIR / cid


def get_sprite_dir(char_id: str | None) -> Path:
    char = get_character(char_id)
    cid = str(char.get("id", DEFAULT_CHARACTER_ID))
    candidate = CHARACTERS_DIR / cid / "sprites"
    if candidate.is_dir() and (any(candidate.glob("*.webp")) or any(candidate.glob("*.png"))):
        return candidate
    if cid == "kurisu" and LEGACY_SPRITE_DIR.is_dir():
        return LEGACY_SPRITE_DIR
    return candidate


def get_avatar_path(char_id: str | None) -> Path | None:
    char = get_character(char_id)
    cdir = get_character_dir(char_id)
    render = char.get("render") if isinstance(char.get("render"), dict) else {}
    rel_avatar = render.get("avatar")
    candidates: list[Path] = []
    if isinstance(rel_avatar, str) and rel_avatar.strip():
        candidates.append(cdir / rel_avatar.strip())
    candidates.extend([
        cdir / "avatar.webp",
        cdir / "avatar.png",
        get_sprite_dir(char_id) / "avatar.webp",
        get_sprite_dir(char_id) / "avatar.png",
        get_sprite_dir(char_id) / "idle.webp",
        get_sprite_dir(char_id) / "idle.png",
    ])
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def has_usable_sprites(char_id: str | None) -> bool:
    sdir = get_sprite_dir(char_id)
    return (sdir / "idle.webp").is_file() or (sdir / "idle.png").is_file()


def build_wake_directive(char: dict[str, Any]) -> str:
    directive = str(char.get("personaDirective") or "").strip()
    if directive:
        return directive
    name = char.get("displayName", "Companion")
    return (
        f"[桌宠联动：{name}搭档模式已激活]\n"
        f"请在本会话后续轮次中保持「{name}」的人设风格与用户协作，直至桌宠切回待机或切换角色。"
        "所有源代码、注释、命令、配置文件与技术文档正文必须保持 100% 专业、规范、客观、中性。"
    )


def build_standby_directive(char: dict[str, Any]) -> str:
    name = char.get("displayName", "桌宠")
    return (
        f"[桌宠状态变更] 用户已将「{name}」切换回待机模式（或桌宠已关闭）。"
        "请立即退出所有角色扮演，从本轮起恢复标准中性助手语气。"
    )
