"""Extract, chroma-key, fit, and head-pivot-align 12 sprites for a companion character."""

from __future__ import annotations

import sys
from pathlib import Path
from PIL import Image, ImageDraw

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
from process_sprites import fit_to_canvas, remove_chroma_green  # noqa: E402


def split_2x2_padded(sheet: Image.Image, margin: int = 8) -> list[Image.Image]:
    """Split a 2x2 sheet with inner margin to ignore any accidental faint border/center line."""
    w, h = sheet.size
    mw, mh = w // 2, h // 2
    return [
        sheet.crop((margin, margin, mw - margin, mh - margin)),
        sheet.crop((mw + margin, margin, w - margin, mh - margin)),
        sheet.crop((margin, mh + margin, mw - margin, h - margin)),
        sheet.crop((mw + margin, mh + margin, w - margin, h - margin)),
    ]


def head_cx(im: Image.Image) -> float:
    w, h = im.size
    xs = [x for y in range(12, 72) for x in range(w) if im.getpixel((x, y))[3] > 128]
    return sum(xs) / len(xs) if xs else w / 2.0


def shift_x(im: Image.Image, dx: int) -> Image.Image:
    if dx == 0:
        return im
    out = Image.new("RGBA", im.size, (0, 0, 0, 0))
    out.alpha_composite(im, (dx, 0))
    return out


def process_character(
    char_id: str,
    poses_sheet: Path,
    expr_sheet: Path,
    walk_sheet: Path,
    preview_out: Path | None = None,
) -> dict[str, tuple[int, int, int, int] | None]:
    dst = PLUGIN_ROOT / "characters" / char_id / "sprites"
    dst.mkdir(parents=True, exist_ok=True)

    p_cells = split_2x2_padded(Image.open(poses_sheet))
    e_cells = split_2x2_padded(Image.open(expr_sheet))
    w_cells = split_2x2_padded(Image.open(walk_sheet))

    raw_map = {
        "idle": (p_cells[0], 4, False),
        "sit": (p_cells[1], 2, False),
        "lie": (p_cells[2], 4, False),
        "drink": (p_cells[3], 4, False),
        "talk": (e_cells[0], 4, False),
        "think": (e_cells[1], 4, False),
        "blush": (e_cells[2], 4, False),
        "drag": (e_cells[3], 4, True),
        "walk1": (w_cells[0], 4, False),
        "walk2": (w_cells[1], 4, False),
        "walk3": (w_cells[2], 4, False),
        "walk4": (w_cells[3], 4, False),
    }

    processed: dict[str, Image.Image] = {}
    for name, (cell, bpad, top_align) in raw_map.items():
        rgba = remove_chroma_green(cell)
        fitted = fit_to_canvas(rgba, canvas_size=160, bottom_pad=bpad, top_align=top_align)
        if name in ("walk1", "walk2", "walk3", "walk4"):
            dx = int(round(80.0 - head_cx(fitted)))
            fitted = shift_x(fitted, dx)
        processed[name] = fitted
        fitted.save(dst / f"{name}.png", "PNG")

    if preview_out is not None:
        order = ["idle", "talk", "think", "blush", "drink", "sit", "lie", "drag", "walk1", "walk2", "walk3", "walk4"]
        sheet = Image.new("RGBA", (160 * 6, 160 * 2), (34, 36, 44, 255))
        draw = ImageDraw.Draw(sheet)
        for i, n in enumerate(order):
            x0 = (i % 6) * 160
            y0 = (i // 6) * 160
            sheet.alpha_composite(processed[n], (x0, y0))
            if n.startswith("walk") or n == "idle":
                draw.line([(x0 + 80, y0), (x0 + 80, y0 + 160)], fill=(255, 70, 70, 140), width=1)
            draw.text((x0 + 6, y0 + 4), f"{char_id}:{n}", fill=(245, 245, 245, 255))
        preview_out.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(preview_out, "PNG")

    return {k: v.getbbox() for k, v in processed.items()}


if __name__ == "__main__":
    if len(sys.argv) < 5:
        raise SystemExit("Usage: import_character_sheets.py <char_id> <poses> <expr> <walk> [preview_out]")
    res = process_character(
        sys.argv[1],
        Path(sys.argv[2]),
        Path(sys.argv[3]),
        Path(sys.argv[4]),
        Path(sys.argv[5]) if len(sys.argv) > 5 else None,
    )
    for k, bb in res.items():
        print(f"{k:6s} {bb}")
