"""Pick a colour out of the cover art, for the tint of the glass panels and the highlights."""

from __future__ import annotations

import colorsys
from typing import Iterable

RGB = tuple[int, int, int]
DEFAULT_TINT: RGB = (30, 30, 46)        # Catppuccin base
DEFAULT_ACCENT: RGB = (203, 166, 247)   # Catppuccin mauve


def dominant(pixels: Iterable[RGB]) -> RGB | None:
    """The colour that stands out most: hues are bucketed finely, vivid and visible pixels count more."""
    nbins = 24
    bins = [[0.0, 0.0, 0.0, 0.0] for _ in range(nbins)]   # weight, r, g, b (weighted sums)
    all_r = all_g = all_b = n = 0
    for r, g, b in pixels:
        n += 1
        all_r += r
        all_g += g
        all_b += b
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        if s < 0.08 or v < 0.08:
            continue           # near-grey or near-black says nothing about the cover's hue
        w = (s ** 1.35) * (0.25 + 0.75 * v)
        i = min(nbins - 1, int(h * nbins))
        bins[i][0] += w
        bins[i][1] += r * w
        bins[i][2] += g * w
        bins[i][3] += b * w
    if n == 0:
        return None
    best_i = max(range(nbins), key=lambda i: bins[i][0] + 0.3 * (bins[(i - 1) % nbins][0] + bins[(i + 1) % nbins][0]))
    best = bins[best_i]
    if best[0] < 0.015 * n:    # monochrome / greyscale cover: the plain average is the honest answer
        return (round(all_r / n), round(all_g / n), round(all_b / n))
    return (round(best[1] / best[0]), round(best[2] / best[0]), round(best[3] / best[0]))


def _with(rgb: RGB, s_scale: float, s_min: float, s_max: float, v: float) -> RGB:
    h, s, _ = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
    s = min(s_max, max(s_min, s * s_scale))
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return (round(r * 255), round(g * 255), round(b * 255))


def tint_for(rgb: RGB | None) -> RGB:
    """Dark version of the cover colour: the body of the glass panels (white text stays readable)."""
    if rgb is None:
        return DEFAULT_TINT
    return _with(rgb, 1.0, 0.18, 0.85, 0.30)


def accent_for(rgb: RGB | None) -> RGB:
    """Light version of the cover colour: progress bars, active highlights and lyrics."""
    if rgb is None:
        return DEFAULT_ACCENT
    _, s, _ = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
    if s < 0.10:
        return _with(rgb, 1.0, 0.0, 0.10, 0.96)
    return _with(rgb, 0.95, 0.22, 0.82, 0.96)


def hex_of(rgb: RGB) -> str:
    return "#%02x%02x%02x" % rgb


def sample_pixbuf(pixbuf) -> list[RGB]:
    """RGB tuples of a (small) GdkPixbuf, skipping transparent pixels."""
    data = pixbuf.get_pixels()
    n = pixbuf.get_n_channels()
    stride = pixbuf.get_rowstride()
    width, height = pixbuf.get_width(), pixbuf.get_height()
    has_alpha = pixbuf.get_has_alpha()
    out: list[RGB] = []
    for y in range(height):
        row = y * stride
        for x in range(width):
            i = row + x * n
            if has_alpha and data[i + 3] < 128:
                continue
            out.append((data[i], data[i + 1], data[i + 2]))
    return out


def glow_for(accent: RGB) -> RGB:
    """The colour of the line being sung: faithful to the cover's hue, bright and vivid."""
    _, s, _ = colorsys.rgb_to_hsv(accent[0] / 255.0, accent[1] / 255.0, accent[2] / 255.0)
    if s < 0.12:
        return _with(accent, 1.0, 0.0, 0.12, 1.0)
    return _with(accent, 1.12, 0.28, 0.88, 1.0)
