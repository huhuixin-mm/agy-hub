"""Ultra-fast stdlib-only Antigravity lifecycle hook for Multi-Character Anime Companion.

Avoids importing urllib.request (~91ms startup penalty) by sending lightweight raw TCP
HTTP/1.1 POST notifications via socket, and lazy-loads character_registry only when
PreInvocation detects an actual persona transition.
"""

from __future__ import annotations

import json
import socket
import sys
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SIDECAR_DIR = PLUGIN_ROOT / "sidecars" / "pet-companion"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from state_store import is_pid_alive, load_sessions, load_state, set_session_mode  # noqa: E402


def read_stdin_payload() -> dict[str, Any]:
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        if not raw.strip():
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def notify_pet(port: int, body: dict[str, Any], token: str = "") -> None:
    """Send a fire-and-forget JSON POST over localhost TCP without importing urllib."""
    if not isinstance(port, int) or port <= 0 or port > 65535:
        return
    try:
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = [
            "POST /event HTTP/1.1",
            f"Host: 127.0.0.1:{port}",
            "Content-Type: application/json; charset=utf-8",
            f"Content-Length: {len(payload)}",
            "Connection: close",
        ]
        if token:
            headers.append(f"X-Pet-Token: {token}")
        req = ("\r\n".join(headers) + "\r\n\r\n").encode("ascii") + payload
        with socket.create_connection(("127.0.0.1", port), timeout=0.12) as sock:
            sock.settimeout(0.12)
            sock.sendall(req)
            try:
                sock.recv(64)
            except OSError:
                pass
    except OSError:
        pass


def _extract_tool_meta(payload: dict[str, Any]) -> tuple[str, str]:
    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    tool_name = str(tool_call.get("name") or payload.get("toolName") or payload.get("tool") or "")
    tool_call_id = str(tool_call.get("id") or payload.get("toolCallId") or "")
    return tool_name, tool_call_id


def handle_pre_invocation(payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    cid = str(payload.get("conversationId") or "default")
    root_cid = str(payload.get("rootConversationId") or cid)
    pet_pid = state.get("petPid")
    pet_alive = is_pid_alive(pet_pid)
    persona_active = bool(state.get("personaActive", False)) and (pet_alive or pet_pid is None)
    if pet_pid is not None and not pet_alive:
        persona_active = False

    if pet_alive:
        notify_pet(
            int(state.get("port", 18765)),
            {
                "event": "thinking",
                "conversationId": cid,
                "rootConversationId": root_cid,
            },
            token=str(state.get("instanceToken") or ""),
        )

    char_id = str(state.get("activeCharacter") or "kurisu").strip().lower() or "kurisu"
    desired_mode = f"active:{char_id}" if persona_active else "standby"

    sessions = load_sessions()
    prev_mode = sessions.get(cid, "standby")
    if prev_mode == "active":
        prev_mode = "active:kurisu"

    if desired_mode == prev_mode:
        return {}

    from character_registry import build_standby_directive, build_wake_directive, get_character

    char = get_character(char_id)
    resolved_id = str(char.get("id") or "kurisu")
    desired_mode = f"active:{resolved_id}" if persona_active else "standby"
    if desired_mode == prev_mode:
        return {}

    set_session_mode(cid, desired_mode)

    if persona_active:
        wake_banner = str(
            char.get("wakeBanner")
            or f"{char.get('emoji', '✨')} *桌宠联动：{char.get('displayName', resolved_id)}已唤醒，搭档模式已开启*"
        )
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": build_wake_directive(char),
                        "metadata": {"user_markdown": wake_banner},
                    }
                }
            ]
        }

    standby_banner = str(
        char.get("standbyBanner")
        or f"💤 *桌宠联动：{char.get('displayName', resolved_id)}已切回待机模式*"
    )
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": build_standby_directive(char),
                    "metadata": {"user_markdown": standby_banner},
                }
            }
        ]
    }


def handle_pre_tool_use(payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    if is_pid_alive(state.get("petPid")):
        cid = str(payload.get("conversationId") or "default")
        root_cid = str(payload.get("rootConversationId") or cid)
        tool_name, tool_call_id = _extract_tool_meta(payload)
        notify_pet(
            int(state.get("port", 18765)),
            {
                "event": "tool_start",
                "conversationId": cid,
                "rootConversationId": root_cid,
                "toolCallId": tool_call_id,
                "stepIdx": int(payload.get("stepIdx") or 0),
                "tool": tool_name,
            },
            token=str(state.get("instanceToken") or ""),
        )
    return {}


def handle_post_tool_use(payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    if is_pid_alive(state.get("petPid")):
        cid = str(payload.get("conversationId") or "default")
        root_cid = str(payload.get("rootConversationId") or cid)
        tool_name, tool_call_id = _extract_tool_meta(payload)
        notify_pet(
            int(state.get("port", 18765)),
            {
                "event": "tool_done",
                "conversationId": cid,
                "rootConversationId": root_cid,
                "toolCallId": tool_call_id,
                "stepIdx": int(payload.get("stepIdx") or 0),
                "tool": tool_name,
                "hasError": bool(payload.get("error")),
            },
            token=str(state.get("instanceToken") or ""),
        )
    return {}


def handle_stop(payload: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    if is_pid_alive(state.get("petPid")):
        cid = str(payload.get("conversationId") or "default")
        root_cid = str(payload.get("rootConversationId") or cid)
        notify_pet(
            int(state.get("port", 18765)),
            {
                "event": "stop",
                "conversationId": cid,
                "rootConversationId": root_cid,
                "transcriptPath": str(payload.get("transcriptPath") or ""),
                "terminationReason": str(payload.get("terminationReason") or ""),
            },
            token=str(state.get("instanceToken") or ""),
        )
    return {}


def main() -> int:
    event_name = sys.argv[1] if len(sys.argv) > 1 else ""
    payload = read_stdin_payload()
    state = load_state()

    if event_name == "PreInvocation":
        out = handle_pre_invocation(payload, state)
    elif event_name == "PreToolUse":
        out = handle_pre_tool_use(payload, state)
    elif event_name == "PostToolUse":
        out = handle_post_tool_use(payload, state)
    elif event_name == "Stop":
        out = handle_stop(payload, state)
    else:
        out = {}

    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
