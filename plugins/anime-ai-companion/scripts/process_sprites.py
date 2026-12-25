"""Extract transparent RGBA Shimeji sprites and plugin logo from chroma-key green sheets."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from PIL import Image, ImageDraw

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SPRITE_DIR = PLUGIN_ROOT / "assets" / "sprites"
LOGO_PATH = PLUGIN_ROOT / "assets" / "logo.png"


def _is_green_key(r: int, g: int, b: int) -> bool:
    return g > 130 and (g - max(r, b)) > 40


def _is_soft_green(r: int, g: int, b: int) -> bool:
    return g > 95 and (g - max(r, b)) > 22


def remove_chroma_green(img: Image.Image) -> Image.Image:
    """Flood-fill remove outer green screen + despill edge fringe without touching white coat."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    px = rgba.load()

    visited = bytearray(w * h)
    q: deque[tuple[int, int]] = deque()

    def try_push(x: int, y: int) -> None:
        idx = y * w + x
        if not visited[idx]:
            r, g, b, _ = px[x, y]
            if _is_green_key(r, g, b):
                visited[idx] = 1
                q.append((x, y))

    for x in range(w):
        try_push(x, 0)
        try_push(x, h - 1)
    for y in range(h):
        try_push(0, y)
        try_push(w - 1, y)

    while q:
        x, y = q.popleft()
        px[x, y] = (0, 0, 0, 0)
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                try_push(nx, ny)

    # Second pass: catch isolated interior enclosed green gaps (e.g., between legs/arms)
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a > 0 and g > 175 and (g - max(r, b)) > 75:
                px[x, y] = (0, 0, 0, 0)

    # Third pass: anti-alias soft alpha + green despill on pixels adjacent to transparency
    orig = rgba.copy()
    opx = orig.load()
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            r, g, b, a = opx[x, y]
            if a == 0:
                continue
            has_trans_neighbor = any(
                opx[nx, ny][3] == 0
                for nx in (x - 1, x, x + 1)
                for ny in (y - 1, y, y + 1)
                if not (nx == x and ny == y)
            )
            if has_trans_neighbor:
                if _is_soft_green(r, g, b):
                    # Fade semi-green border pixel and despill green channel
                    diff = g - max(r, b)
                    new_a = max(0, min(255, int(255 - diff * 3.8)))
                    new_g = min(g, max(r, b))
                    px[x, y] = (r, new_g, b, new_a)
                elif g > max(r, b) + 8:
                    px[x, y] = (r, max(r, b), b, a)

    return rgba


def fit_to_canvas(sprite: Image.Image, canvas_size: int = 160, bottom_pad: int = 4, top_align: bool = False) -> Image.Image:
    bbox = sprite.getbbox()
    out = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    if not bbox:
        return out
    cropped = sprite.crop(bbox)
    cw, ch = cropped.size
    max_dim = canvas_size - 16
    scale = min(max_dim / cw, max_dim / ch)
    nw = max(1, int(round(cw * scale)))
    nh = max(1, int(round(ch * scale)))
    resized = cropped.resize((nw, nh), Image.Resampling.LANCZOS)
    ox = (canvas_size - nw) // 2
    oy = 8 if top_align else (canvas_size - bottom_pad - nh)
    out.alpha_composite(resized, (ox, oy))
    return out


def make_talk_variant(idle_sprite: Image.Image) -> Image.Image:
    """Create a lively speaking frame from idle with subtle upward bounce."""
    out = Image.new("RGBA", idle_sprite.size, (0, 0, 0, 0))
    out.alpha_composite(idle_sprite, (0, -2))
    return out


def make_think_variant(idle_sprite: Image.Image) -> Image.Image:
    """Create an analytical thinking frame from idle with subtle analytical accent."""
    out = idle_sprite.copy()
    draw = ImageDraw.Draw(out)
    # Subtle tiny analytical spark dot near temple
    draw.ellipse((118, 22, 125, 29), fill=(255, 222, 130, 235), outline=(140, 80, 30, 210))
    draw.ellipse((129, 14, 134, 19), fill=(255, 222, 130, 210))
    return out


def split_2x2(sheet: Image.Image) -> list[Image.Image]:
    w, h = sheet.size
    mw, mh = w // 2, h // 2
    return [
        sheet.crop((0, 0, mw, mh)),
        sheet.crop((mw, 0, w, mh)),
        sheet.crop((0, mh, mw, h)),
        sheet.crop((mw, mh, w, h)),
    ]


def build_all(sheet1_path: Path, sheet2_path: Path, logo_path: Path, preview_path: Path | None = None) -> None:
    SPRITE_DIR.mkdir(parents=True, exist_ok=True)
    LOGO_PATH.parent.mkdir(parents=True, exist_ok=True)

    s1 = split_2x2(Image.open(sheet1_path))
    s2 = split_2x2(Image.open(sheet2_path))

    poses = {
        "idle": fit_to_canvas(remove_chroma_green(s1[0]), bottom_pad=4),
        "walk1": fit_to_canvas(remove_chroma_green(s1[1]), bottom_pad=4),
        "walk2": fit_to_canvas(remove_chroma_green(s1[2]), bottom_pad=4),
        "sit": fit_to_canvas(remove_chroma_green(s1[3]), bottom_pad=2),
        "lie": fit_to_canvas(remove_chroma_green(s2[0]), bottom_pad=4),
        "blush": fit_to_canvas(remove_chroma_green(s2[1]), bottom_pad=4),
        "drink": fit_to_canvas(remove_chroma_green(s2[2]), bottom_pad=4),
        "drag": fit_to_canvas(remove_chroma_green(s2[3]), top_align=True),
    }
    poses["talk"] = make_talk_variant(poses["idle"])
    poses["think"] = make_think_variant(poses["idle"])

    for name, img in poses.items():
        img.save(SPRITE_DIR / f"{name}.png", "PNG")

    logo_rgba = remove_chroma_green(Image.open(logo_path))
    logo_final = fit_to_canvas(logo_rgba, canvas_size=256, bottom_pad=16)
    logo_final.save(LOGO_PATH, "PNG")

    if preview_path is not None:
        order = ["idle", "walk1", "walk2", "sit", "lie", "blush", "drink", "drag", "talk", "think"]
        cols = 5
        rows = 2
        cell = 160
        sheet = Image.new("RGBA", (cols * cell, rows * cell), (36, 38, 46, 255))
        draw = ImageDraw.Draw(sheet)
        for i, name in enumerate(order):
            cx = (i % cols) * cell
            cy = (i // cols) * cell
            sheet.alpha_composite(poses[name], (cx, cy))
            draw.text((cx + 6, cy + 4), name, fill=(240, 240, 240, 255))
        sheet.save(preview_path, "PNG")


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 4:
        raise SystemExit("Usage: process_sprites.py <sheet1> <sheet2> <logo> [preview_out]")
    build_all(
        Path(sys.argv[1]),
        Path(sys.argv[2]),
        Path(sys.argv[3]),
        Path(sys.argv[4]) if len(sys.argv) > 4 else None,
    )
