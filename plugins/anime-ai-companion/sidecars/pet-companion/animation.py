"""双运动系统、姿态专属动感曲线、平滑过渡弹簧与分层状态机。"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from typing import Any

from sprite_store import CharacterAssetPack

_ANTICIPATION = 0.095
_LANDING = 0.115
_TOOL_POSES = {
    "read_file": "reading",
    "fast_read_slices": "reading",
    "fast_quick_outline": "reading",
    "write_file": "writing",
    "edit_file": "writing",
    "fast_apply_edits": "writing",
    "search_web": "searching",
    "fast_batch_search": "searching",
    "run_command": "running",
    "fast_run_checks": "running",
    "manage_task": "running",
    "invoke_subagent": "delegating",
    "run_workflow": "delegating",
}

# CrossPet-inspired motion recipe per semantic/pose stem
_POSE_MOTION: dict[str, str] = {
    "idle": "breathe",
    "reading": "bob",
    "writing": "bob",
    "running": "hop_light",
    "thinking": "sway_soft",
    "deepthink": "slow",
    "listening": "breathe",
    "asking": "bob",
    "searching": "sway",
    "delegating": "sway",
    "happy": "jump",
    "proud": "hop_light",
    "pat": "sway",
    "coaxed": "sway",
    "hum": "sway",
    "swim": "sway",
    "clawd": "sway",
    "drawing": "rock",
    "stretch": "squish",
    "yawn": "squish",
    "drink": "bob",
    "eat": "bob",
    "float": "float",
    "oops": "shake",
    "annoyed": "shake",
    "surprised": "jolt",
    "pout": "jolt",
    "puffed": "jolt",
    "blush": "sway",
    "sit": "sway_soft",
    "lie": "slow",
    "sleeping": "slow",
    "slack": "slow",
    "sulk": "slow",
    "dizzy": "dizzy",
}


@dataclass
class RenderPose:
    pose_key: str
    facing_right: bool
    scale_x: float
    scale_y: float
    angle_deg: float
    offset_x: float
    offset_y: float
    shadow_lift: float
    is_drag_anchor: bool
    is_talking: bool
    is_working: bool
    in_motion: bool


@dataclass
class _Hop:
    start: float
    start_x: float
    target_x: float
    height: float
    flight: float
    pause: float
    remaining: int

    @property
    def landed_at(self) -> float:
        return self.start + _ANTICIPATION + self.flight


def _deadline(now: float, duration: float) -> float:
    return now + max(0.0, duration) if math.isfinite(duration) else now


def _pose_stem(pose_key: str) -> str:
    if pose_key == "idle-blink":
        return "idle"
    base = pose_key.split("-", 1)[0]
    return base


class PetAnimator:
    def __init__(self):
        self.min_x = self.max_x = self.pet_x = 0.0
        self.ground_y = self.fall_y = 0.0
        self.facing_right = True
        self.dragging = self.falling = False
        self._geometry_dirty = False
        self._drag_x = self._drag_angle = self._drag_vel = self._drag_time = 0.0
        self._fall_start = self._fall_from = 0.0
        self._landed_at = -math.inf
        self.walk_target_x: float | None = None
        self._walk_speed = self._walk_phase = 0.0
        self._cruise_speed = 80.0
        self._last_turn = -math.inf
        self._hop: _Hop | None = None
        self._thinking: dict[str, float] = {}
        self._tools: dict[tuple[str, str], tuple[str, float]] = {}
        self._reaction = ""
        self._reaction_until = self._talk_until = 0.0
        self._manual_pose = ""
        self._manual_until = 0.0
        self._manual_move_until = 0.0
        self._poke_at = self._jump_at = -math.inf
        self._last_tick = time.monotonic()
        self._blink_until = 0.0
        self._next_blink = self._last_tick + random.uniform(3.2, 6.2)
        self._idle_seed = 0
        self._ambient_pool: list[str] = ["drink", "sit", "lie"]

        # Continuous motion smoothing & pose-change spring state
        self._last_pose_key = "idle"
        self._pose_changed_at = self._last_tick
        self._trans_sx = 0.0
        self._trans_vx = 0.0
        self._trans_sy = 0.0
        self._trans_vy = 0.0
        self._sm_sx = 1.0
        self._sm_sy = 1.0
        self._sm_angle = 0.0
        self._sm_lift = 0.0
        self._sm_mx = 0.0

        self._reset_ambient(self._last_tick)

    def _now(self) -> float:
        return max(self._last_tick, time.monotonic())

    def _trigger_transition(self, dsx: float, dsy: float) -> None:
        self._trans_sx = max(-0.16, min(0.16, self._trans_sx + dsx))
        self._trans_sy = max(-0.16, min(0.16, self._trans_sy + dsy))

    def _build_ambient_pool(self, pack: CharacterAssetPack) -> list[str]:
        if pack.profile == "crosspet":
            # Only include expressive poses this character actually owns
            candidates = [
                "drink", "stretch", "hum", "yawn", "reading",
                "float", "swim", "eat", "slack", "drawing", "clawd",
            ]
            owned = [c for c in candidates if pack.has_pose(c)]
            return owned or ["drink", "stretch", "hum"]
        return ["sit", "lie", "drink"]

    def configure_character(self, char_cfg: dict[str, Any], pack: CharacterAssetPack,
                            reset_pose: bool = True) -> None:
        self.pack = pack
        self._motion = char_cfg.get("motion") or {}
        self._crosspet = pack.profile == "crosspet"
        self._use_hop = (
            self._motion.get("type", "hop" if self._crosspet else "walk4") == "hop"
            or not pack.has_walk4
        )
        self._ambient_pool = self._build_ambient_pool(pack)
        if reset_pose:
            now = self._now()
            self._stop_moving()
            self._reset_ambient(now)
            self._last_tick = now
            self._last_turn = self._landed_at = -math.inf
            self._poke_at = self._jump_at = -math.inf
            self._reaction_until = self._talk_until = self._blink_until = 0.0
            self._manual_pose = ""
            self._manual_until = self._manual_move_until = 0.0
            self._next_blink = now + random.uniform(2.8, 5.5)
            self.dragging = self.falling = False
            self.fall_y = self.ground_y
            self._last_pose_key = "idle"
            self._pose_changed_at = now
            self._sm_sx = self._sm_sy = 1.0
            self._sm_angle = self._sm_lift = self._sm_mx = 0.0
            self._trigger_transition(-0.07, 0.09)

    def _clamp(self, x: float) -> float:
        return max(self.min_x, min(self.max_x, x))

    def set_bounds(self, min_x: float, max_x: float, ground_y: float,
                   remap_from: tuple[float, float] | None = None) -> None:
        self.min_x, self.max_x = min_x, max(min_x, max_x)

        def remap(x: float) -> float:
            if remap_from is not None:
                lo, hi = remap_from
                ratio = (x - lo) / (hi - lo) if hi > lo else 0.5
                x = self.min_x + ratio * (self.max_x - self.min_x)
            return self._clamp(x)

        old = (self.pet_x, self.ground_y)
        if not self.dragging:
            self.pet_x = remap(self.pet_x)
        if self.walk_target_x is not None:
            self.walk_target_x = remap(self.walk_target_x)
        if self._hop:
            self._hop.start_x = remap(self._hop.start_x)
            self._hop.target_x = remap(self._hop.target_x)
        self.ground_y = ground_y
        if not self.falling:
            self.fall_y = ground_y
        self._geometry_dirty |= old != (self.pet_x, ground_y)

    def set_position(self, pet_x: float, ground_y: float, facing_right: bool | None = None) -> None:
        self._stop_moving()
        self.dragging = self.falling = False
        self.pet_x = pet_x
        self.fall_y = self.ground_y = ground_y
        self._geometry_dirty = True
        if facing_right is not None:
            self.facing_right = facing_right

    def _reset_ambient(self, now: float) -> None:
        self._idle_since = now
        self._idle_seed = 0
        self._ambient = "idle"
        self._ambient_until = now
        self._next_variant = now + random.uniform(4.5, 8.5)
        self._next_patrol = now + random.uniform(4.5, 9.5)
        self._next_gesture = now + random.uniform(7.5, 14.5)

    def _stop_moving(self) -> None:
        self.walk_target_x = self._hop = None
        self._walk_speed = 0.0

    def _work_event(self, now: float) -> None:
        self._reset_ambient(now)
        if self._hop and now >= self._hop.start + _ANTICIPATION:
            self._hop.remaining = 0
        else:
            self._stop_moving()

    def on_thinking(self, conversation_id: str, ttl_sec: float = 45.0) -> None:
        now = self._now()
        self._work_event(now)
        self._thinking[conversation_id] = _deadline(now, ttl_sec)

    def on_tool_start(self, conversation_id: str, tool_call_id: str, tool_name: str,
                      ttl_sec: float = 90.0) -> None:
        now = self._now()
        self._work_event(now)
        key = (conversation_id, tool_call_id)
        self._tools.pop(key, None)
        self._tools[key] = (_TOOL_POSES.get(tool_name, "thinking"), _deadline(now, ttl_sec))

    def on_tool_done(self, conversation_id: str, tool_call_id: str, tool_name: str,
                     has_error: bool) -> None:
        now = self._now()
        self._tools.pop((conversation_id, tool_call_id), None)
        self._work_event(now)
        if has_error:
            self._reaction, self._reaction_until = "oops", now + 2.8

    def on_stop(self, conversation_id: str, termination_reason: str = "") -> None:
        now = self._now()
        self._work_event(now)
        self._thinking.pop(conversation_id, None)
        self._tools = {k: v for k, v in self._tools.items() if k[0] != conversation_id}
        if termination_reason == "ERROR":
            self._reaction, self._reaction_until = "oops", now + 2.8
        elif termination_reason == "USER_CANCELED":
            self._reaction_until = now
        else:
            self._reaction = random.choice(("happy", "proud"))
            self._reaction_until = now + 2.8

    def on_poke(self, now: float | None = None) -> None:
        now = self._now() if now is None else now
        self._stop_moving()
        self._reset_ambient(now)
        self._poke_at = self._jump_at = now
        self._trigger_transition(-0.07, 0.09)

    def on_wake(self) -> None:
        now = self._now()
        self._stop_moving()
        self._reset_ambient(now)
        self._jump_at = now
        self._reaction, self._reaction_until = "happy", now + 2.4
        self._trigger_transition(-0.08, 0.10)

    def on_standby(self) -> None:
        now = self._now()
        self._thinking.clear()
        self._tools.clear()
        self._stop_moving()
        self._reset_ambient(now)
        self._poke_at = self._jump_at = -math.inf
        self._talk_until = self._reaction_until = now
        calm = "yawn" if (self._crosspet and self.pack.has_pose("yawn")) else "sit"
        self._ambient, self._ambient_until = calm, now + 4.0
        self._trigger_transition(0.06, -0.07)

    def on_drag_start(self, global_x: float) -> None:
        self._stop_moving()
        self.dragging, self.falling = True, False
        self._drag_x, self._drag_angle, self._drag_vel, self._drag_time = global_x, 0.0, 0.0, self._now()
        self._jump_at = -math.inf
        self._trigger_transition(-0.06, 0.09)

    def on_drag_move(self, global_x: float) -> None:
        if self.dragging:
            delta = global_x - self._drag_x
            self._drag_x = global_x
            self.pet_x += delta
            self._geometry_dirty |= delta != 0
            # Feed mouse horizontal velocity into pendulum swing
            self._drag_vel = self._drag_vel * 0.5 + max(-90.0, min(90.0, -delta * 6.5)) * 0.5
            self._drag_time = self._now()

    def on_drag_drop(self, cur_x: float, cur_ground_y: float, target_ground_y: float) -> None:
        now = self._now()
        self._reset_ambient(now)
        self.dragging = False
        self.pet_x, self.ground_y = cur_x, target_ground_y
        self._fall_start, self._fall_from = now, cur_ground_y
        self.falling = cur_ground_y < target_ground_y - 4
        self.fall_y = min(cur_ground_y, target_ground_y)
        if not self.falling:
            self._landed_at = now
            self._trigger_transition(0.09, -0.10)
        self._geometry_dirty = True

    def on_talk_start(self, duration_sec: float) -> None:
        now = self._now()
        self._talk_until = _deadline(now, duration_sec)
        self._idle_since = now

    def on_talk_stop(self) -> None:
        self._talk_until = self._now()

    def force_action(self, action: str) -> None:
        now = self._now()
        self._stop_moving()
        self._reset_ambient(now)
        self._reaction_until = now
        self._poke_at = -math.inf
        self._manual_pose = ""
        self._manual_until = now
        self._manual_move_until = now

        if action in ("walk", "hop"):
            self._manual_move_until = now + 4.5
            self._patrol(now, action == "hop" or self._use_hop, force_manual=True)
            if self._hop is None and self.walk_target_x is None:
                # Even if window ledge is very narrow, give a cheerful in-place hop
                self._jump_at = now
                self._trigger_transition(-0.07, 0.09)
        elif action == "pat":
            self.on_poke(now)
        elif action in ("happy", "proud", "oops", "blush"):
            self._manual_pose = action
            self._manual_until = now + 4.2
            if action in ("happy", "proud"):
                self._jump_at = now
            self._trigger_transition(-0.07, 0.09)
        elif action in ("thinking", "think"):
            self._manual_pose = action
            self._manual_until = now + 6.0
            self._trigger_transition(-0.04, 0.05)
        else:
            self._manual_pose = action
            self._manual_until = now + 7.0
            self._trigger_transition(-0.06, 0.08)

    def _sample(self, key: str, lo: float, hi: float) -> float:
        a, b = self._motion.get(key, (lo, hi))
        return random.uniform(max(lo, min(hi, a)), max(lo, min(hi, b)))

    def _patrol(self, now: float, hop: bool, force_manual: bool = False) -> None:
        self._next_patrol = now + random.uniform(4.5, 9.5)
        left, right = self.pet_x - self.min_x, self.max_x - self.pet_x
        ahead, behind = (right, left) if self.facing_right else (left, right)
        min_need = 44 if (hop and force_manual) else (88 if hop else 1)
        if max(ahead, behind) < min_need:
            return
        can_turn = force_manual or (now - self._last_turn >= 5.5)
        if can_turn and (
            (ahead < (min_need if force_manual else 120) and behind > ahead)
            or (not force_manual and behind >= 120 and random.random() < 0.25)
        ):
            self.facing_right = not self.facing_right
            self._last_turn = now
            ahead = behind
        if hop and ahead >= min_need:
            self._start_hop(now, random.randint(2, 4))
        elif not hop and ahead > 0:
            distance = min(ahead, random.uniform(160, 420))
            self.walk_target_x = self.pet_x + (distance if self.facing_right else -distance)
            self._walk_speed = 0.0
            self._cruise_speed = random.uniform(74, 96)
            self._walk_phase = 0.0

    def _start_hop(self, now: float, count: int) -> None:
        room = self.max_x - self.pet_x if self.facing_right else self.pet_x - self.min_x
        if room < 44:
            self._hop = None
            return
        count = min(count, int(room // 44))
        distance = min(room - (count - 1) * 44, self._sample("distance", 44, 80))
        target = self.pet_x + (distance if self.facing_right else -distance)
        duration = self._sample("durationMs", 420, 560) / 1000.0
        flight = max(0.22, duration - _ANTICIPATION - _LANDING)
        # Short 60–120ms rhythm pause makes consecutive hops feel like one fluid skip
        self._hop = _Hop(
            now,
            self.pet_x,
            target,
            self._sample("height", 10, 16),
            flight,
            random.uniform(0.06, 0.12),
            count - 1,
        )

    def _step_hop(self, now: float) -> tuple[float, float, float]:
        """Return (lift, squash, lean_deg) with anticipation squash, launch stretch, and landing rebound."""
        while self._hop:
            hop = self._hop
            elapsed = now - hop.start
            lean_dir = 1.0 if self.facing_right else -1.0
            if elapsed < _ANTICIPATION:
                u = elapsed / _ANTICIPATION
                # Anticipation crouch leaning slightly into the jump
                return 0.0, 0.075 * math.sin(math.pi * u), -lean_dir * 2.0 * math.sin(math.pi * u)
            if now < hop.landed_at:
                u = (elapsed - _ANTICIPATION) / hop.flight
                self.pet_x = hop.start_x + (hop.target_x - hop.start_x) * u * u * (3 - 2 * u)
                # Stretch upward on launch & descent, relax near apex
                stretch = -0.055 * math.sin(math.pi * u)
                lean = lean_dir * 4.2 * math.sin(math.pi * u)
                return 4.0 * hop.height * u * (1.0 - u), stretch, lean
            self.pet_x = hop.target_x
            if now < hop.landed_at + _LANDING:
                u = (now - hop.landed_at) / _LANDING
                return 0.0, 0.075 * math.sin(math.pi * u), lean_dir * 1.6 * (1.0 - u)
            if not hop.remaining:
                self._hop = None
                self._next_patrol = now + random.uniform(4.5, 9.5)
                break
            next_start = hop.landed_at + _LANDING + hop.pause
            if now < next_start:
                break
            self._start_hop(next_start, hop.remaining)
        return 0.0, 0.0, 0.0

    def _step_walk(self, now: float, dt: float) -> None:
        remaining = self.walk_target_x - self.pet_x
        speed = min(self._cruise_speed, math.sqrt(2 * 400 * abs(remaining)))
        self._walk_speed = min(speed, self._walk_speed + 400 * dt)
        step = min(abs(remaining), self._walk_speed * dt)
        self.pet_x += math.copysign(step, remaining)
        self._walk_phase = (self._walk_phase + step / 56.0) % 1.0
        if step >= abs(remaining):
            self.walk_target_x = None
            self._next_patrol = now + random.uniform(4.5, 9.5)

    def _work_pose(self, now: float) -> str:
        for key, (_, until) in list(self._tools.items()):
            if now >= until:
                del self._tools[key]
                self._idle_since = max(self._idle_since, until)
        for cid, until in list(self._thinking.items()):
            if now >= until:
                del self._thinking[cid]
                self._idle_since = max(self._idle_since, until)
        if self._tools:
            return next(reversed(self._tools.values()))[0]
        return "thinking" if self._thinking else ""

    def _priority_pose(self, now: float, work: str) -> str:
        if self.dragging or self.falling:
            return "drag"
        if self._manual_pose and now < self._manual_until:
            return self._manual_pose
        if now < self._manual_move_until and (self._hop is not None or self.walk_target_x is not None):
            return ""
        since_poke = now - self._poke_at
        if self._crosspet and 0 <= since_poke < 3.0:
            return "pat" if since_poke < 1.4 else "coaxed"
        if not self._crosspet and 0 <= since_poke < 2.5:
            return "blush"
        if now < self._reaction_until:
            return self._reaction
        return work

    def _ambient_pose(self, now: float, active: bool) -> str:
        if now < self._ambient_until:
            return self._ambient
        if now - self._idle_since >= 90:
            return "sleeping"
        if now >= self._next_gesture:
            self._next_gesture = now + random.uniform(8.5, 16.5)
            self._ambient = random.choice(self._ambient_pool)
            self._ambient_until = now + random.uniform(3.8, 6.2)
            return self._ambient
        if now >= self._next_variant:
            self._next_variant = now + random.uniform(5.0, 9.5)
            self._idle_seed += 1
        if now >= self._next_patrol:
            self._patrol(now, self._use_hop)
        return "idle"

    def _resolve(self, semantic: str, now: float, talking: bool) -> str:
        if semantic == "idle" and talking and not self._crosspet and int(now * 5) % 2:
            semantic = "talk"
        seed = self._idle_seed if semantic == "idle" and not self._hop else 0
        pose = self.pack.resolve_semantic_pose(semantic, seed)
        can_blink = pose == semantic == "idle" and self.pack.has_blink and not self._hop
        if now >= self._next_blink:
            self._next_blink = now + random.uniform(3.2, 6.2)
            if can_blink:
                self._blink_until = now + random.uniform(0.11, 0.14)
        if not can_blink:
            self._blink_until = 0.0
        elif now < self._blink_until:
            return "idle-blink"
        return pose

    def _pose_motion_curve(self, pose_key: str, now: float) -> tuple[float, float, float, float]:
        """Return lively continuous (lift, squash, angle_deg, motion_ox) matched to pose mood."""
        stem = _pose_stem(pose_key)
        recipe = _POSE_MOTION.get(stem, "breathe")
        elapsed = now - self._pose_changed_at

        if recipe == "float":
            # Anti-gravity levitation (Gemini float!)
            lift = 11.0 + 6.5 * math.sin(now * 1.9)
            angle = 2.6 * math.sin(now * 1.5)
            squash = -0.015 * math.sin(now * 1.9)
            return lift, squash, angle, 2.0 * math.sin(now * 1.1)

        if recipe == "jump":
            # Joyful rhythmic bouncing (happy)
            w = abs(math.sin(now * 6.2))
            lift = 11.0 * w
            squash = 0.055 * math.cos(now * 12.4)
            angle = 3.2 * math.sin(now * 6.2)
            return lift, squash, angle, 0.0

        if recipe == "hop_light":
            # Brisk upbeat bob (running / proud)
            w = abs(math.sin(now * 5.2))
            lift = 6.5 * w
            squash = 0.035 * math.cos(now * 10.4)
            angle = 2.2 * math.sin(now * 5.2)
            return lift, squash, angle, 0.0

        if recipe == "sway":
            # Playful continuous rock (pat / coaxed / hum / swim / searching / delegating)
            angle = 3.6 * math.sin(now * 3.4)
            lift = 2.2 * (0.5 + 0.5 * math.sin(now * 6.8))
            squash = 0.022 * math.sin(now * 3.4 + 0.6)
            return lift, squash, angle, 0.0

        if recipe == "sway_soft":
            # Contemplative rhythmic sway + breathing (thinking / sit)
            angle = 2.4 * math.sin(now * 2.1)
            squash = 0.024 * math.sin(now * 2.4)
            lift = 1.4 * (0.5 + 0.5 * math.sin(now * 2.4))
            return lift, squash, angle, 0.0

        if recipe == "rock":
            angle = 3.0 * math.sin(now * 4.2)
            squash = 0.022 * math.sin(now * 4.2)
            return 1.5 * abs(math.sin(now * 4.2)), squash, angle, 0.0

        if recipe == "squish":
            # Expressive stretch / yawn elongation
            s = math.sin(now * 2.6)
            squash = -0.055 * (0.5 + 0.5 * s)
            lift = 2.5 * (0.5 + 0.5 * s)
            angle = 1.6 * math.sin(now * 1.8)
            return lift, squash, angle, 0.0

        if recipe == "bob":
            # Lively reading / writing / drink / eat beat
            w = 0.5 + 0.5 * math.sin(now * 4.2)
            lift = 3.8 * w
            squash = 0.028 * math.sin(now * 4.2 + math.pi * 0.5)
            angle = 1.8 * math.sin(now * 2.1)
            return lift, squash, angle, 0.0

        if recipe == "shake":
            # Error / oops damped horizontal tremor
            decay = math.exp(-1.2 * max(0.0, elapsed))
            mx = 5.5 * math.sin(now * 28.0) * max(0.25, decay)
            angle = 3.5 * math.sin(now * 24.0) * max(0.25, decay)
            return 1.0, 0.025, angle, mx

        if recipe == "jolt":
            # Surprised / pout micro-recoil
            decay = math.exp(-2.8 * max(0.0, elapsed))
            lift = 7.0 * math.sin(min(math.pi, elapsed * 10.0)) * decay
            angle = -4.5 * math.sin(elapsed * 14.0) * decay
            squash = -0.05 * decay
            return lift, squash, angle, 0.0

        if recipe == "dizzy":
            angle = 6.5 * math.sin(now * 7.5)
            return 2.0 * abs(math.sin(now * 7.5)), 0.02 * math.sin(now * 7.5), angle, 0.0

        if recipe == "slow":
            # Deep slow relaxed breathing (sleeping / lie / slack / deepthink)
            b = math.sin(now * 1.75)
            squash = 0.032 * b
            lift = 1.0 * (0.5 - 0.5 * b)
            angle = 0.9 * math.sin(now * 0.9)
            return lift, squash, angle, 0.0

        # Default "breathe" (idle / listening): clearly visible natural life + gentle sway
        b = math.sin(now * 2.5)
        squash = 0.026 * b
        lift = 2.0 * (0.5 - 0.5 * b)
        angle = 1.6 * math.sin(now * 1.25)
        return lift, squash, angle, 0.0

    def tick(self, now: float, win_x: int, persona_active: bool) -> tuple[RenderPose, bool]:
        dt = max(0.004, min(0.08, now - self._last_tick))
        self._last_tick = now
        old = (self.pet_x, self.fall_y)

        if self.falling:
            self.fall_y = min(self.ground_y, self._fall_from + 1100.0 * (now - self._fall_start) ** 2)
            if self.fall_y >= self.ground_y:
                self.falling = False
                self._landed_at = now
                self._trigger_transition(0.11, -0.12)

        work = self._work_pose(now)
        talking = now < self._talk_until
        anchor = self.dragging or self.falling
        priority = self._priority_pose(now, work)
        if priority or talking:
            self._idle_since = now
        if priority and self.walk_target_x is not None:
            self._stop_moving()

        semantic = priority
        if not priority and not self._hop and self.walk_target_x is None:
            semantic = self._ambient_pose(now, persona_active)

        target_lift = target_squash = target_angle = target_mx = 0.0
        locomoting = False

        if self._hop:
            locomoting = True
            target_lift, target_squash, target_angle = self._step_hop(now)
            if self._hop and now < self._hop.landed_at and work and priority == work:
                semantic = "idle"
        elif self.walk_target_x is not None:
            locomoting = True
            self._step_walk(now, dt)
            semantic = f"walk{1 + int(self._walk_phase * 4)}"
            step_sin = math.sin(math.tau * self._walk_phase)
            target_lift = 5.2 * abs(step_sin)
            target_squash = 0.032 * math.cos(2.0 * math.tau * self._walk_phase)
            lean_dir = 1.0 if self.facing_right else -1.0
            target_angle = lean_dir * 2.6 + step_sin * 2.0

        key = self._resolve(semantic or "idle", now, talking)

        # Trigger subtle tactile spring on real pose switches (skip blink & walk stride swaps)
        if key != self._last_pose_key:
            is_blink = {key, self._last_pose_key} == {"idle", "idle-blink"}
            is_walk_swap = key.startswith("walk") and self._last_pose_key.startswith("walk")
            if not is_blink and not is_walk_swap:
                self._pose_changed_at = now
                stem = _pose_stem(key)
                if stem in ("sleeping", "lie", "sit", "slack"):
                    self._trigger_transition(0.07, -0.08)
                elif stem in ("happy", "proud", "surprised", "pat", "float"):
                    self._trigger_transition(-0.06, 0.08)
                else:
                    self._trigger_transition(0.045, -0.05)
            self._last_pose_key = key

        # Damped transition spring update
        k_sp, c_dp = 190.0, 15.5
        self._trans_vx += (-k_sp * self._trans_sx - c_dp * self._trans_vx) * dt
        self._trans_sx += self._trans_vx * dt
        self._trans_vy += (-k_sp * self._trans_sy - c_dp * self._trans_vy) * dt
        self._trans_sy += self._trans_vy * dt

        if anchor:
            # Smooth damped pendulum while dragged/falling
            ang_acc = self._drag_vel - 34.0 * self._drag_angle - 6.0 * (self._drag_angle * 0.2)
            self._drag_angle = max(-20.0, min(20.0, self._drag_angle + ang_acc * dt * 0.35))
            self._drag_vel *= math.exp(-9.0 * dt)
            target_angle = self._drag_angle
            target_squash = -0.04
        else:
            has_native_clip = self.pack.resolve_clip_path(key) is not None
            if not locomoting:
                if has_native_clip:
                    # Clip already contains rich native 12-16fps motion: keep synthetic transform minimal
                    target_squash += 0.004 * math.sin(now * 2.2)
                else:
                    c_lift, c_sq, c_ang, c_mx = self._pose_motion_curve(key, now)
                    target_lift += c_lift
                    target_squash += c_sq
                    target_angle += c_ang
                    target_mx += c_mx

            # Cheerful poke / wake impulse arc
            u = (now - self._jump_at) / 0.36
            if 0.0 <= u < 1.0:
                target_lift += (13.0 if self._crosspet else 9.5) * 4.0 * u * (1.0 - u)
                target_angle += 3.6 * math.sin(math.tau * u)

            # Soft landing compression
            landing = (now - self._landed_at) / 0.18
            if 0.0 <= landing < 1.0:
                target_squash += 0.075 * math.sin(math.pi * landing)

            # Lively speech bounce overlay (preserves underlying expression)
            if talking:
                tw = math.sin(14.5 * now)
                target_lift += 2.6 * abs(tw)
                target_squash -= 0.022 * tw
                target_angle += 1.4 * math.sin(7.2 * now)

        # Exponential smoothing across every transform channel for buttery continuity
        raw_sx = max(0.80, min(1.22, 1.0 + target_squash * 0.72 + self._trans_sx))
        raw_sy = max(0.80, min(1.22, 1.0 - target_squash * 0.95 + self._trans_sy))
        blend = min(1.0, dt * (24.0 if (locomoting or anchor) else 15.0))
        self._sm_sx += (raw_sx - self._sm_sx) * blend
        self._sm_sy += (raw_sy - self._sm_sy) * blend
        self._sm_angle += (target_angle - self._sm_angle) * blend
        self._sm_lift += (target_lift - self._sm_lift) * blend
        self._sm_mx += (target_mx - self._sm_mx) * min(1.0, dt * 22.0)

        moving = (
            anchor
            or locomoting
            or talking
            or (now - self._jump_at) < 0.42
            or (now - self._landed_at) < 0.22
            or abs(self._trans_sx) > 0.004
            or abs(self._trans_sy) > 0.004
            or key == "idle-blink"
        )
        dirty = self._geometry_dirty or old != (self.pet_x, self.fall_y)
        self._geometry_dirty = False

        sub_x = max(-0.6, min(0.6, self.pet_x - float(win_x))) if not self.dragging else 0.0
        pose = RenderPose(
            pose_key=key,
            facing_right=self.facing_right,
            scale_x=self._sm_sx,
            scale_y=self._sm_sy,
            angle_deg=self._sm_angle,
            offset_x=sub_x + self._sm_mx,
            offset_y=-self._sm_lift,
            shadow_lift=max(0.0, self._sm_lift),
            is_drag_anchor=anchor,
            is_talking=talking,
            is_working=bool(work),
            in_motion=moving,
        )
        return pose, dirty
