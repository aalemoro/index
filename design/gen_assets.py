#!/usr/bin/env python3
"""Render the Index app icon and README artwork.

Everything is drawn in software with Pillow: no design tool, no web fonts, no
network. Running this script reproduces every image in the repository byte for
byte, which is the same standard the rest of the project holds itself to.

    python design/gen_assets.py

Outputs:
    Index/Assets.xcassets/AppIcon.appiconset/   full macOS icon size set
    docs/icon-1024.png                          the icon at full size
    docs/hero.png                               README banner

The mark. A page, seen straight on, with its lines of text reduced to rules.
One rule is picked out in amber and runs past the edge of the page into a tab,
because that is what the software does: it finds the line a number came from
and marks it so you can go back to it. At 16 points the page and the amber
stripe are still legible, which is the only real constraint on an app icon.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
ICONSET = ROOT / "Index" / "Assets.xcassets" / "AppIcon.appiconset"
DOCS = ROOT / "docs"

RGB = Tuple[int, int, int]
RGBA = Tuple[int, int, int, int]

# -- palette ----------------------------------------------------------------
# Ink blue through to a deep indigo, with a single warm accent. Chosen to read
# as an instrument rather than a consumer app, and to stay legible against both
# the light and the dark macOS dock.
INK_TOP: RGB = (26, 38, 66)
INK_BOTTOM: RGB = (14, 20, 38)
PAGE: RGB = (247, 245, 240)
PAGE_SHADE: RGB = (226, 222, 214)
RULE: RGB = (150, 158, 176)
RULE_FAINT: RGB = (188, 194, 206)
AMBER: RGB = (232, 162, 58)
AMBER_DEEP: RGB = (206, 132, 32)

SUPERSAMPLE = 4  # render large, downsample once: cheap, effective anti-aliasing


# =============================================================================
# primitives
# =============================================================================


def vertical_gradient(size: int, top: RGB, bottom: RGB) -> Image.Image:
    """A smooth vertical gradient, drawn one row at a time."""
    image = Image.new("RGB", (1, size))
    pixels = image.load()
    for y in range(size):
        t = y / max(size - 1, 1)
        pixels[0, y] = tuple(
            round(top[i] + (bottom[i] - top[i]) * t) for i in range(3)
        )
    return image.resize((size, size), Image.Resampling.BILINEAR)


def squircle_mask(size: int, radius_ratio: float = 0.2237) -> Image.Image:
    """The macOS icon silhouette.

    Apple's mask is a superellipse rather than a rounded rectangle. Using a
    plain rounded rectangle is the single most common tell that an icon was not
    made for the platform, so the superellipse is drawn properly here:
    ``|x|^n + |y|^n = 1`` with ``n`` chosen to match the system shape.
    """
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    n = 5.0
    half = size / 2.0
    points = []
    steps = max(256, size)
    for i in range(steps + 1):
        theta = 2 * math.pi * i / steps
        cos_t, sin_t = math.cos(theta), math.sin(theta)
        x = math.copysign(abs(cos_t) ** (2 / n), cos_t)
        y = math.copysign(abs(sin_t) ** (2 / n), sin_t)
        points.append((half + x * half, half + y * half))
    draw.polygon(points, fill=255)
    return mask


def rounded_rect(
    draw: ImageDraw.ImageDraw,
    box: Sequence[float],
    radius: float,
    fill,
) -> None:
    draw.rounded_rectangle([round(v) for v in box], radius=max(1, round(radius)), fill=fill)


# =============================================================================
# the mark
# =============================================================================


def render_icon(size: int = 1024) -> Image.Image:
    """Draw the app icon at ``size`` points."""
    s = size * SUPERSAMPLE

    background = vertical_gradient(s, INK_TOP, INK_BOTTOM).convert("RGBA")

    # A soft highlight in the upper left keeps the flat gradient from reading
    # as dead space at large sizes.
    glow = Image.new("L", (s, s), 0)
    ImageDraw.Draw(glow).ellipse(
        [-s * 0.35, -s * 0.45, s * 0.75, s * 0.55], fill=48
    )
    glow = glow.filter(ImageFilter.GaussianBlur(s * 0.09))
    background = Image.composite(
        Image.new("RGBA", (s, s), (86, 108, 158, 255)), background, glow
    )

    canvas = background
    draw = ImageDraw.Draw(canvas)

    # -- the page -----------------------------------------------------------
    page_w, page_h = s * 0.470, s * 0.585
    page_x = (s - page_w) / 2 - s * 0.022  # nudged left to leave room for the tab
    page_y = (s - page_h) / 2
    corner = s * 0.030

    # Drop shadow, offset down and slightly right.
    shadow = Image.new("L", (s, s), 0)
    rounded_rect(
        ImageDraw.Draw(shadow),
        [page_x, page_y + s * 0.016, page_x + page_w, page_y + page_h + s * 0.016],
        corner,
        130,
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(s * 0.022))
    canvas = Image.composite(Image.new("RGBA", (s, s), (0, 0, 0, 255)), canvas, shadow)
    draw = ImageDraw.Draw(canvas)

    rounded_rect(draw, [page_x, page_y, page_x + page_w, page_y + page_h], corner, PAGE)
    # A thin shaded strip along the left edge suggests a bound sheet.
    rounded_rect(
        draw,
        [page_x, page_y, page_x + s * 0.030, page_y + page_h],
        corner,
        PAGE_SHADE,
    )
    draw.rectangle(
        [round(page_x + s * 0.018), round(page_y), round(page_x + s * 0.030), round(page_y + page_h)],
        fill=PAGE_SHADE,
    )

    # -- rules of text ------------------------------------------------------
    margin = s * 0.056
    left = page_x + margin
    right = page_x + page_w - s * 0.040
    rule_h = s * 0.0175
    gap = s * 0.0345
    first = page_y + s * 0.070
    highlighted = 3          # zero-based index of the marked line
    line_count = 9
    # The last line of a paragraph is short; varying the lengths stops the
    # block of rules reading as a barcode.
    widths = [1.0, 0.94, 1.0, 1.0, 0.63, 1.0, 0.88, 1.0, 0.45]

    for i in range(line_count):
        y = first + i * (rule_h + gap)
        if i == highlighted:
            continue
        colour = RULE if i % 3 else RULE_FAINT
        rounded_rect(
            draw,
            [left, y, left + (right - left) * widths[i], y + rule_h],
            rule_h / 2,
            colour,
        )

    # -- the marked line, running out into a tab ----------------------------
    y = first + highlighted * (rule_h + gap)
    band_h = rule_h * 2.35
    band_y = y - (band_h - rule_h) / 2
    tab_x = page_x + page_w + s * 0.055

    rounded_rect(draw, [left - s * 0.020, band_y, tab_x, band_y + band_h], band_h / 2, AMBER)
    # A deeper cap on the tab gives the shape depth without adding a stroke.
    rounded_rect(
        draw,
        [tab_x - s * 0.052, band_y, tab_x, band_y + band_h],
        band_h / 2,
        AMBER_DEEP,
    )

    # -- mask to the platform silhouette ------------------------------------
    canvas.putalpha(squircle_mask(s))
    return canvas.resize((size, size), Image.Resampling.LANCZOS)


# =============================================================================
# outputs
# =============================================================================

# macOS wants each size at 1x and 2x. The 2x of one size is the 1x pixel count
# of the next, so only these seven bitmaps are actually distinct.
MAC_SIZES: Sequence[Tuple[int, int]] = (
    (16, 1), (16, 2), (32, 1), (32, 2), (128, 1), (128, 2),
    (256, 1), (256, 2), (512, 1), (512, 2),
)


def write_iconset(master: Image.Image) -> int:
    ICONSET.mkdir(parents=True, exist_ok=True)
    images = []
    written = set()

    for point, scale in MAC_SIZES:
        pixels = point * scale
        filename = f"icon_{point}x{point}{'@2x' if scale == 2 else ''}.png"
        if pixels not in written:
            master.resize((pixels, pixels), Image.Resampling.LANCZOS).save(
                ICONSET / filename
            )
        else:
            # Same pixel count as an already-rendered size: render it again
            # rather than symlink, so the asset catalogue is self-contained.
            master.resize((pixels, pixels), Image.Resampling.LANCZOS).save(
                ICONSET / filename
            )
        written.add(pixels)
        images.append(
            {
                "size": f"{point}x{point}",
                "idiom": "mac",
                "filename": filename,
                "scale": f"{scale}x",
            }
        )

    import json

    (ICONSET / "Contents.json").write_text(
        json.dumps(
            {"images": images, "info": {"version": 1, "author": "xcode"}}, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    return len(images)


# -- typography --------------------------------------------------------------
# Poppins for display, Carlito for body, DejaVu Sans Mono for the citation.
# Each role has a fallback chain, so the script still renders on a machine with
# a different font set instead of failing.
FONT_CANDIDATES = {
    "display": [
        "/usr/share/fonts/truetype/google-fonts/Poppins-Medium.ttf",
        "/usr/share/fonts/truetype/crosextra/Carlito-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
    "body": [
        "/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf",
        "/usr/share/fonts/truetype/google-fonts/Poppins-Light.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
    "mono": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ],
}


def load_font(role: str, size: int):
    from PIL import ImageFont

    for path in FONT_CANDIDATES[role]:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def render_hero(width: int = 1280, height: int = 400) -> Image.Image:
    """README banner: the mark, the name, and what the tool actually returns.

    The citation chip at the bottom is the point of the banner. Every
    extraction tool claims to read documents; this one is worth a second look
    because its output names the page and the character range a number came
    from, so the banner shows that instead of asserting it.
    """
    s = 2
    W, H = width * s, height * s

    canvas = vertical_gradient(H, INK_TOP, INK_BOTTOM).resize((W, H)).convert("RGBA")

    # -- background motif ---------------------------------------------------
    # Drawn on its own layer and alpha-composited. ImageDraw writes RGBA fills
    # straight into the buffer rather than blending them, so a translucent
    # shape drawn onto the canvas directly comes out fully opaque.
    motif = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    motif_draw = ImageDraw.Draw(motif)
    rule_h, gap = H * 0.019, H * 0.043
    for i, ratio in enumerate((0.40, 0.34, 0.42, 0.27, 0.38, 0.42, 0.22, 0.36, 0.31)):
        y = H * 0.13 + i * (rule_h + gap)
        rounded_rect(
            motif_draw,
            [W * 0.615, y, W * 0.615 + W * ratio, y + rule_h],
            rule_h / 2,
            (214, 222, 240, 28),
        )
    marked = H * 0.13 + 3 * (rule_h + gap)
    rounded_rect(
        motif_draw,
        [W * 0.595, marked - rule_h * 0.55, W * 1.02, marked + rule_h * 1.55],
        rule_h,
        (246, 186, 88, 132),
    )
    canvas = Image.alpha_composite(canvas, motif)

    # -- icon ---------------------------------------------------------------
    icon_size = int(H * 0.40)
    icon_x, icon_y = int(W * 0.055), int((H - icon_size) / 2)

    shadow = Image.new("L", (W, H), 0)
    rounded_rect(
        ImageDraw.Draw(shadow),
        [icon_x, icon_y + H * 0.022, icon_x + icon_size, icon_y + icon_size + H * 0.022],
        icon_size * 0.22,
        95,
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(H * 0.022))
    canvas = Image.composite(Image.new("RGBA", (W, H), (0, 0, 0, 255)), canvas, shadow)
    canvas.alpha_composite(render_icon(icon_size), (icon_x, icon_y))

    # -- wordmark and tagline -----------------------------------------------
    draw = ImageDraw.Draw(canvas)
    text_x = icon_x + icon_size + int(W * 0.040)
    title_font = load_font("display", int(H * 0.145))
    body_font = load_font("body", int(H * 0.056))
    mono_font = load_font("mono", int(H * 0.040))

    draw.text((text_x, H * 0.225), "Index", font=title_font, fill=PAGE, anchor="lt")

    rule_y = H * 0.437
    rounded_rect(
        draw, [text_x, rule_y, text_x + W * 0.042, rule_y + H * 0.013], H * 0.007, AMBER
    )

    draw.text(
        (text_x, H * 0.512),
        "Auditable data extraction from financial and regulatory PDFs",
        font=body_font,
        fill=(184, 194, 214),
        anchor="lt",
    )

    # -- the citation chip --------------------------------------------------
    chip_y, chip_h = H * 0.665, H * 0.125
    runs = ("total_assets", "48,216.4", "alpha_bank.pdf  p.1  [481-574]")
    gap_w = draw.textlength("  ", font=mono_font) * 1.6
    chip_w = (
        W * 0.040
        + sum(draw.textlength(run, font=mono_font) for run in runs)
        + gap_w * (len(runs) - 1)
    )
    chip = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rounded_rect(
        ImageDraw.Draw(chip),
        [text_x, chip_y, text_x + chip_w, chip_y + chip_h],
        H * 0.026,
        (255, 255, 255, 20),
    )
    canvas = Image.alpha_composite(canvas, chip)
    draw = ImageDraw.Draw(canvas)

    # Laid out by measuring each run rather than by fixed offsets, so a font
    # substitution shifts the spacing instead of overlapping the columns.
    baseline = chip_y + chip_h / 2
    cursor = text_x + W * 0.020
    space = draw.textlength("  ", font=mono_font)
    for text, colour in (
        ("total_assets", (146, 158, 182)),
        ("48,216.4", PAGE),
        ("alpha_bank.pdf  p.1  [481-574]", AMBER),
    ):
        draw.text((cursor, baseline), text, font=mono_font, fill=colour, anchor="lm")
        cursor += draw.textlength(text, font=mono_font) + space * 1.6

    return canvas.resize((width, height), Image.Resampling.LANCZOS)


def main() -> None:
    DOCS.mkdir(parents=True, exist_ok=True)

    master = render_icon(1024)
    master.save(DOCS / "icon-1024.png")
    master.resize((256, 256), Image.Resampling.LANCZOS).save(DOCS / "icon-256.png")
    count = write_iconset(master)

    render_hero().save(DOCS / "hero.png")

    print(f"wrote {DOCS / 'icon-1024.png'}")
    print(f"wrote {DOCS / 'icon-256.png'}")
    print(f"wrote {DOCS / 'hero.png'}")
    print(f"wrote {count} entries into {ICONSET}")


if __name__ == "__main__":
    main()
