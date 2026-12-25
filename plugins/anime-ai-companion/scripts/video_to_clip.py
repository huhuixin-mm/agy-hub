"""Convert an AI-generated video (MP4/MOV/WebM/GIF) or image folder into a compact,
low-RAM transparent Animated WebP clip for Anime & AI Companion.

Usage examples:
  # Green-screen AI video -> DeepSeek idle animated clip (12fps, 224px, ~250KB)
  python scripts/video_to_clip.py input.mp4 --char deepseek --pose idle

  # Non-seamless video -> boomerang ping-pong loop + contact-sheet preview
  python scripts/video_to_clip.py wave.mp4 --char gemini --pose happy --pingpong --preview

  # Magenta screen (for green-haired/green-outfit characters)
  python scripts/video_to_clip.py clip.mp4 --char gpt --pose drink --bg magenta
"""

from __future__ import annotations

import argparse
from collections import deque
from pathlib import Path
from typing import Iterable

import imageio.v3 as iio
import numpy as np
from PIL import Image, ImageDraw

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def _border_flood_mask(is_bg: np.ndarray) -> np.ndarray:
    """Fast BFS flood-fill from all 4 borders on a 2D boolean mask."""
    h, w = is_bg.shape
    visited = np.zeros((h, w), dtype=np.bool_)
    q: deque[tuple[int, int]] = deque()

    def push(y: int, x: int) -> None:
        if is_bg[y, x] and not visited[y, x]:
            visited[y, x] = True
            q.append((y, x))

    for x in range(w):
        push(0, x)
        push(h - 1, x)
    for y in range(h):
        push(y, 0)
        push(y, w - 1)

    while q:
        y, x = q.popleft()
        if y > 0:
            push(y - 1, x)
        if y + 1 < h:
            push(y + 1, x)
        if x > 0:
            push(y, x - 1)
        if x + 1 < w:
            push(y, x + 1)
    return visited


def _dilate1(mask: np.ndarray) -> np.ndarray:
    """3x3 binary dilation using pure NumPy."""
    p = np.pad(mask, 1, mode="constant", constant_values=False)
    return (
        p[:-2, :-2] | p[:-2, 1:-1] | p[:-2, 2:]
        | p[1:-1, :-2] | p[1:-1, 1:-1] | p[1:-1, 2:]
        | p[2:, :-2] | p[2:, 1:-1] | p[2:, 2:]
    )


def key_out_background(rgb: np.ndarray, mode: str = "green", tolerance: float = 42.0) -> Image.Image:
    """Vectorized chroma-key / solid-bg removal with edge anti-aliasing and spill suppression."""
    r = rgb[:, :, 0].astype(np.float32)
    g = rgb[:, :, 1].astype(np.float32)
    b = rgb[:, :, 2].astype(np.float32)

    if mode == "green":
        dom = g - np.maximum(r, b)
        is_bg = (g > 115.0) & (dom > 32.0)
        outer = _border_flood_mask(is_bg)
        # Also remove enclosed interior pure-green gaps (e.g. between arms/legs)
        interior_bg = (g > 165.0) & (dom > 68.0)
        bg = outer | interior_bg

        alpha = np.where(bg, 0.0, 255.0)
        edge = _dilate1(bg) & (~bg)
        soft = edge & (dom > 16.0)
        alpha = np.where(soft, np.clip(255.0 - dom * 3.6, 0.0, 255.0), alpha)
        # Despill green fringe on boundary pixels
        despill = edge & (g > np.maximum(r, b) + 6.0)
        g = np.where(despill, np.minimum(g, np.maximum(r, b)), g)

    elif mode == "magenta":
        dom = np.minimum(r, b) - g
        is_bg = (r > 120.0) & (b > 120.0) & (dom > 34.0)
        outer = _border_flood_mask(is_bg)
        interior_bg = (r > 165.0) & (b > 165.0) & (dom > 68.0)
        bg = outer | interior_bg

        alpha = np.where(bg, 0.0, 255.0)
        edge = _dilate1(bg) & (~bg)
        soft = edge & (dom > 16.0)
        alpha = np.where(soft, np.clip(255.0 - dom * 3.6, 0.0, 255.0), alpha)
        despill = edge & (dom > 6.0)
        r = np.where(despill, np.minimum(r, g + 8.0), r)
        b = np.where(despill, np.minimum(b, g + 8.0), b)

    elif mode == "blue":
        dom = b - np.maximum(r, g)
        is_bg = (b > 115.0) & (dom > 34.0)
        outer = _border_flood_mask(is_bg)
        interior_bg = (b > 165.0) & (dom > 68.0)
        bg = outer | interior_bg

        alpha = np.where(bg, 0.0, 255.0)
        edge = _dilate1(bg) & (~bg)
        soft = edge & (dom > 16.0)
        alpha = np.where(soft, np.clip(255.0 - dom * 3.6, 0.0, 255.0), alpha)
        despill = edge & (b > np.maximum(r, g) + 6.0)
        b = np.where(despill, np.minimum(b, np.maximum(r, g)), b)

    else:
        # "auto": estimate background color from 4 corners and flood-fill
        h, w = r.shape
        corners = np.concatenate([
            rgb[:8, :8, :3].reshape(-1, 3),
            rgb[:8, max(0, w - 8):, :3].reshape(-1, 3),
            rgb[max(0, h - 8):, :8, :3].reshape(-1, 3),
            rgb[max(0, h - 8):, max(0, w - 8):, :3].reshape(-1, 3),
        ], axis=0).astype(np.float32)
        bg_col = np.median(corners, axis=0)
        dist = np.sqrt((r - bg_col[0]) ** 2 + (g - bg_col[1]) ** 2 + (b - bg_col[2]) ** 2)
        bg = _border_flood_mask(dist < tolerance)
        alpha = np.where(bg, 0.0, 255.0)
        edge = _dilate1(bg) & (~bg)
        soft = edge & (dist < tolerance * 1.6)
        alpha = np.where(soft, np.clip((dist - tolerance * 0.7) / (tolerance * 0.9) * 255.0, 0.0, 255.0), alpha)

    rgba = np.stack(
        [
            np.clip(r, 0, 255).astype(np.uint8),
            np.clip(g, 0, 255).astype(np.uint8),
            np.clip(b, 0, 255).astype(np.uint8),
            np.clip(alpha, 0, 255).astype(np.uint8),
        ],
        axis=-1,
    )
    return Image.fromarray(rgba, mode="RGBA")


def load_source_frames(
    src: Path,
    target_fps: float,
    trim_start: float,
    trim_end: float | None,
    max_frames: int,
    grid: tuple[int, int] | None = None,
) -> list[np.ndarray]:
    if grid is not None:
        cols, rows = grid
        im = Image.open(src).convert("RGBA")
        w, h = im.size
        cw, ch = w // cols, h // rows
        pad = 6
        out: list[np.ndarray] = []
        for r in range(rows):
            for c in range(cols):
                box = (c * cw + pad, r * ch + pad, (c + 1) * cw - pad, (r + 1) * ch - pad)
                out.append(np.array(im.crop(box)))
        return out[:max_frames]

    if src.is_dir():
        files = sorted(
            p for p in src.iterdir()
            if p.suffix.lower() in {".png", ".webp", ".jpg", ".jpeg"} and p.is_file()
        )
        return [np.array(Image.open(p).convert("RGBA")) for p in files[:max_frames]]

    if src.suffix.lower() in {".gif", ".webp"}:
        im = Image.open(src)
        out: list[np.ndarray] = []
        n = getattr(im, "n_frames", 1)
        for i in range(min(n, max_frames)):
            im.seek(i)
            out.append(np.array(im.convert("RGBA")))
        return out

    # Video file via imageio_ffmpeg
    meta = iio.immeta(src, plugin="pyav" if False else "FFMPEG")
    src_fps = float(meta.get("fps") or 24.0)
    step = max(1.0, src_fps / max(1.0, target_fps))
    start_idx = max(0, int(round(trim_start * src_fps)))
    end_idx = int(round(trim_end * src_fps)) if trim_end is not None else 10**9

    sampled: list[np.ndarray] = []
    next_pick = float(start_idx)
    for idx, frame in enumerate(iio.imiter(src, plugin="FFMPEG")):
        if idx < start_idx:
            continue
        if idx > end_idx or len(sampled) >= max_frames:
            break
        if idx + 1e-6 >= next_pick:
            sampled.append(frame)
            next_pick += step
    return sampled


def normalize_frames(frames: list[Image.Image], size: int, bottom_pad: int = 4) -> list[Image.Image]:
    """Use ONE shared union bounding box across all frames so feet never jitter."""
    union: list[int] | None = None
    for im in frames:
        bb = im.getbbox()
        if not bb:
            continue
        if union is None:
            union = list(bb)
        else:
            union[0] = min(union[0], bb[0])
            union[1] = min(union[1], bb[1])
            union[2] = max(union[2], bb[2])
            union[3] = max(union[3], bb[3])

    if union is None:
        return [Image.new("RGBA", (size, size), (0, 0, 0, 0)) for _ in frames]

    x0, y0, x1, y1 = union
    cw = max(1, x1 - x0)
    ch = max(1, y1 - y0)
    max_dim = size - 12
    scale = min(max_dim / cw, max_dim / ch)
    nw = max(1, int(round(cw * scale)))
    nh = max(1, int(round(ch * scale)))
    ox = (size - nw) // 2
    oy = size - bottom_pad - nh

    out: list[Image.Image] = []
    for im in frames:
        cropped = im.crop((x0, y0, x1, y1)).resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.alpha_composite(cropped, (ox, oy))
        out.append(canvas)
    return out


def save_preview_sheet(frames: list[Image.Image], out_path: Path, max_cols: int = 8) -> None:
    pick = frames if len(frames) <= 16 else [frames[int(i * len(frames) / 16)] for i in range(16)]
    cols = min(max_cols, len(pick))
    rows = (len(pick) + cols - 1) // cols
    w, h = pick[0].size
    sheet = Image.new("RGBA", (cols * w, rows * h), (32, 34, 42, 255))
    draw = ImageDraw.Draw(sheet)
    for i, im in enumerate(pick):
        cx = (i % cols) * w
        cy = (i // cols) * h
        sheet.alpha_composite(im, (cx, cy))
        draw.text((cx + 4, cy + 4), f"#{i}", fill=(240, 240, 240, 255))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, "PNG")


def main() -> int:
    ap = argparse.ArgumentParser(description="Convert AI video/frames to a low-RAM animated WebP pet clip.")
    ap.add_argument("input", type=Path, help="Input video (.mp4/.mov/.webm/.gif) or folder of PNGs")
    ap.add_argument("--char", required=True, help="Target character ID (e.g. deepseek, gemini, gpt, claude, kurisu, marin)")
    ap.add_argument("--pose", required=True, help="Target semantic pose name (e.g. idle, thinking, happy, pat, drink, sleeping, walk)")
    ap.add_argument("--bg", choices=["green", "magenta", "blue", "auto", "none"], default="green",
                    help="Background keying mode (default: green; use none if input already has alpha)")
    ap.add_argument("--tolerance", type=float, default=42.0, help="Color tolerance for --bg auto (default: 42)")
    ap.add_argument("--fps", type=float, default=12.0, help="Output FPS (recommended 12–15 for low CPU/size)")
    ap.add_argument("--size", type=int, default=224, help="Output square canvas px (recommended 200–256 for low RAM)")
    ap.add_argument("--quality", type=int, default=82, help="WebP quality 50–95 (default: 82)")
    ap.add_argument("--max-frames", type=int, default=48, help="Safety cap on frames to keep file & RAM tiny (default: 48)")
    ap.add_argument("--trim-start", type=float, default=0.0, help="Start trim in seconds")
    ap.add_argument("--trim-end", type=float, default=None, help="End trim in seconds")
    ap.add_argument("--pingpong", action="store_true", help="Append reversed frames for seamless boomerang loop")
    ap.add_argument("--grid", type=str, default=None, help="Split a single sprite-sheet image into COLSxROWS (e.g. 3x2)")
    ap.add_argument("--out", type=Path, default=None, help="Override output .webp path")
    ap.add_argument("--preview", action="store_true", help="Save a contact-sheet preview PNG next to output")
    args = ap.parse_args()

    grid_spec: tuple[int, int] | None = None
    if args.grid:
        parts = args.grid.lower().split("x")
        if len(parts) != 2 or not all(p.isdigit() and int(p) > 0 for p in parts):
            raise SystemExit(f"Invalid --grid '{args.grid}', expected e.g. 3x2")
        grid_spec = (int(parts[0]), int(parts[1]))

    raw_frames = load_source_frames(
        args.input, args.fps, args.trim_start, args.trim_end, args.max_frames, grid=grid_spec
    )
    if not raw_frames:
        raise SystemExit("No frames could be read from input.")

    rgba_frames: list[Image.Image] = []
    for arr in raw_frames:
        if args.bg == "none" and arr.ndim == 3 and arr.shape[2] == 4:
            rgba_frames.append(Image.fromarray(arr, mode="RGBA"))
        else:
            rgba_frames.append(key_out_background(arr[:, :, :3], mode=args.bg, tolerance=args.tolerance))

    if args.pingpong and len(rgba_frames) > 2:
        rgba_frames = rgba_frames + list(reversed(rgba_frames[1:-1]))

    normalized = normalize_frames(rgba_frames, size=args.size)
    duration_ms = max(33, int(round(1000.0 / max(1.0, args.fps))))

    out_path = args.out or (PLUGIN_ROOT / "characters" / args.char / "clips" / f"{args.pose}.webp")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    normalized[0].save(
        out_path,
        save_all=True,
        append_images=normalized[1:],
        duration=duration_ms,
        loop=0,
        lossless=False,
        quality=args.quality,
        method=5,
    )

    kb = out_path.stat().st_size / 1024.0
    est_ram_kb = kb + (args.size * args.size * 4) / 1024.0
    print(f"Saved animated clip: {out_path}")
    print(f"Frames: {len(normalized)} @ {args.fps:.1f} FPS ({duration_ms} ms/frame) | Size: {args.size}x{args.size}")
    print(f"Disk: {kb:.1f} KB | Estimated streaming RAM: ~{est_ram_kb/1024.0:.2f} MiB (1 frame in RAM)")

    if args.preview:
        prev_path = out_path.with_suffix(".preview.png")
        save_preview_sheet(normalized, prev_path)
        print(f"Preview sheet: {prev_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
