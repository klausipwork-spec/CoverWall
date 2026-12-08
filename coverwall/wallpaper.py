"""Builds the wallpaper image from a cover and swaps the Windows desktop picture."""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QLinearGradient,
                           QPainter, QPainterPath, QPen, QTransform)

from . import winapi
from .config import DATA_DIR, WALLPAPER_DIR, Config

log = logging.getLogger(__name__)

STYLES = {"blur": "Square cover on frosted blur", "solid": "Square cover on its own colour",
          "fill": "Cover fills the screen"}
SPREADS = {"main": "Cover on the main screen, blur across the rest", "each": "Cover on every screen",
           "span": "One cover stretched across all screens"}
LAYOUTS = {"center": "Centered", "left": "Left, text beside"}

# Latin first, then CJK faces that have real bold weights (Traditional Chinese first)
CJK_FALLBACK = ["Microsoft JhengHei UI", "Microsoft YaHei UI", "Yu Gothic UI", "Malgun Gothic"]
TITLE_FONT = ["Segoe UI Variable Display", "Segoe UI", *CJK_FALLBACK]
TEXT_FONT = ["Segoe UI Variable Text", "Segoe UI", *CJK_FALLBACK]


# ------------------------------------------------------------------ image helpers

def pil_to_qimage(img: Image.Image) -> QImage:
    img = img.convert("RGBA")
    data = img.tobytes("raw", "RGBA")
    return QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888).copy()


def _grain(img: Image.Image, sigma: float = 3.0) -> Image.Image:
    """A touch of noise so smooth gradients don't band after JPEG compression."""
    n = Image.effect_noise(img.size, sigma)
    return ImageChops.add(img, Image.merge("RGB", (n, n, n)), 1.0, -128)


def _vignette(img: Image.Image, strength: float) -> Image.Image:
    mask = Image.radial_gradient("L").resize(img.size, Image.Resampling.BICUBIC)
    mask = mask.point(lambda v: int(v * strength))
    return Image.composite(Image.new("RGB", img.size), img, mask)


def _blurred(cover: Image.Image, w: int, h: int) -> Image.Image:
    """Frosted glass: the cover's own colours, heavily blurred, kept light and vivid."""
    sw, sh = max(48, w // 8), max(27, h // 8)
    small = ImageOps.fit(cover, (sw, sh), Image.Resampling.BICUBIC)
    small = small.filter(ImageFilter.GaussianBlur(radius=max(sw, sh) * 0.045))
    small = ImageEnhance.Color(small).enhance(1.5)
    small = ImageEnhance.Brightness(small).enhance(0.8)
    small = Image.blend(small, Image.new("RGB", small.size, (255, 255, 255)), 0.07)   # milky glass
    return small.resize((w, h), Image.Resampling.BICUBIC)


def background(cover: Image.Image, w: int, h: int, style: str) -> Image.Image:
    bg = _solid(cover, w, h) if style == "solid" else _blurred(cover, w, h)
    return _vignette(bg, 0.28 if style == "blur" else 0.3)


def dominant_color(cover: Image.Image) -> tuple[int, int, int]:
    small = cover.convert("RGB").resize((64, 64), Image.Resampling.BOX)
    q = small.quantize(colors=6, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()
    best, best_score = (40, 40, 48), -1.0
    for count, idx in q.getcolors():
        r, g, b = pal[idx * 3: idx * 3 + 3]
        mx, mn = max(r, g, b), min(r, g, b)
        sat = (mx - mn) / mx if mx else 0
        score = count * (0.35 + sat) * (0.4 if mx < 25 else 1.0)
        if score > best_score:
            best, best_score = (r, g, b), score
    return best


def _solid(cover: Image.Image, w: int, h: int) -> Image.Image:
    r, g, b = dominant_color(cover)
    lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
    k = min(1.0, 0.34 / lum) if lum > 0 else 1.0
    top = tuple(int(c * k) for c in (r, g, b))
    bottom = tuple(int(c * 0.45) for c in top)
    grad = Image.linear_gradient("L").resize((1, 256))
    col = Image.merge("RGB", [grad.point(lambda v, a=a, z=z: int(a + (z - a) * v / 255))
                              for a, z in zip(top, bottom)])
    return col.resize((w, h), Image.Resampling.BICUBIC)


def _shadow(bg: Image.Image, x: float, y: float, fw: float, fh: float, radius: float) -> Image.Image:
    w, h = bg.size
    s = 4
    mask = Image.new("L", (max(1, w // s), max(1, h // s)), 0)
    off = fh * 0.035
    ImageDraw.Draw(mask).rounded_rectangle(
        [x / s, (y + off) / s, (x + fw) / s, (y + fh + off) / s], radius=radius / s, fill=150)
    mask = mask.filter(ImageFilter.GaussianBlur(fh * 0.055 / s)).resize((w, h), Image.Resampling.BICUBIC)
    return Image.composite(Image.new("RGB", (w, h)), bg, mask)


def make_font(families: list[str], px: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont()
    f.setFamilies(families)
    f.setPixelSize(max(8, int(px)))
    f.setWeight(weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def _draw_text(p: QPainter, text: str, font: QFont, color: QColor, rect: QRectF, align) -> float:
    fm = QFontMetricsF(font)
    p.setFont(font)
    p.setPen(color)
    p.drawText(QRectF(rect.x(), rect.y(), rect.width(), fm.height() * 1.15), align,
               fm.elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))
    return fm.height()


# ------------------------------------------------------------------ composition

def compose(cover: Image.Image, size: tuple[int, int], style: str, layout: str,
            title: str = "", subtitle: str = "", show_text: bool = True,
            bg: Image.Image | None = None, reserve: int = 0, shift: float = 0.0) -> QImage:
    """One screen. bg: ready-made background (a slice of a desktop-wide blur);
    reserve: pixels at the bottom kept free for the desktop controls."""
    w, h = size
    cover = cover.convert("RGB")
    show_text = show_text and bool(title or subtitle)

    if style == "fill":
        bg = _grain(ImageOps.fit(cover, (w, h), Image.Resampling.LANCZOS), 1.5)
        img = pil_to_qimage(bg)
        if show_text:
            p = QPainter(img)
            p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
            grad = QLinearGradient(0, h * 0.55, 0, h)
            grad.setColorAt(0, QColor(0, 0, 0, 0))
            grad.setColorAt(1, QColor(0, 0, 0, 170))
            p.fillRect(QRectF(0, h * 0.55, w, h * 0.45), grad)
            x, maxw = w * 0.045, w * 0.6
            tf = make_font(TITLE_FONT, h * 0.042, QFont.Weight.DemiBold)
            sf = make_font(TEXT_FONT, h * 0.024, QFont.Weight.Normal)
            th, sh = QFontMetricsF(tf).height(), QFontMetricsF(sf).height()
            y = h * 0.86 - th - sh
            left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            y += _draw_text(p, title, tf, QColor(255, 255, 255, 245), QRectF(x, y, maxw, th), left)
            _draw_text(p, subtitle, sf, QColor(255, 255, 255, 185), QRectF(x, y + h * 0.004, maxw, sh), left)
            p.end()
        return img

    if bg is None:
        bg = background(cover, w, h, style)
    avail = h - reserve - (h * 0.022 if reserve else 0)    # height the cover may use (sits just above the title)

    # foreground size: square covers become S x S; odd shapes (video thumbnails) keep their ratio
    big = 0.50 if layout == "left" else (0.46 if show_text else 0.52)
    fh = min(h * big, avail * 0.84)
    fw = min(fh * cover.width / max(1, cover.height), w * 0.55)
    if abs(fw - fh * cover.width / max(1, cover.height)) > 1:
        fh = fw * cover.height / max(1, cover.width)
    radius = min(fw, fh) * 0.028

    tf = make_font(TITLE_FONT, h * (0.046 if layout == "left" else 0.031), QFont.Weight.DemiBold)
    sf = make_font(TEXT_FONT, h * (0.026 if layout == "left" else 0.020), QFont.Weight.Normal)
    th, sh = QFontMetricsF(tf).height(), QFontMetricsF(sf).height()
    gap = h * 0.006

    if layout == "left":
        x = round(w * 0.10)
        y = round(min(avail - fh, (h - fh) / 2) if reserve else (h - fh) / 2 - h * 0.015)
        tx = x + fw + w * 0.035
        tw = w - tx - w * 0.07
        ty = y + fh / 2 - (th + gap + sh) / 2
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    else:
        block = fh + ((h * 0.035 + th + gap + sh) if show_text else 0)
        x = round((w - fw) / 2)
        # with desktop controls below: as close to the middle of the screen as the controls allow
        y = round(max(h * 0.04, min(avail - block, (h - block) / 2) if reserve
                      else (h - block) / 2 - h * 0.02))
        tw = min(w * 0.7, max(fw * 1.8, w * 0.4))
        tx = (w - tw) / 2
        ty = y + fh + h * 0.035
        align = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter

    if shift:                                               # the user's own nudge (menu)
        dy = round(shift * h)
        y = round(min(max(h * 0.01, y + dy), h - fh - h * 0.01))
        ty += dy
    bg = _grain(_shadow(bg, x, y, fw, fh, radius))
    img = pil_to_qimage(bg)

    fg = pil_to_qimage(cover.resize((round(fw), round(fh)), Image.Resampling.LANCZOS))
    p = QPainter(img)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing |
                     QPainter.RenderHint.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(x, y, round(fw), round(fh)), radius, radius)
    brush = QBrush(fg)
    brush.setTransform(QTransform.fromTranslate(x, y))
    p.fillPath(path, brush)
    p.setPen(QPen(QColor(255, 255, 255, 30), max(1.0, h / 1080)))
    p.drawPath(path)

    if show_text:
        ty += _draw_text(p, title, tf, QColor(255, 255, 255, 245), QRectF(tx, ty, tw, th), align)
        _draw_text(p, subtitle, sf, QColor(255, 255, 255, 170), QRectF(tx, ty + gap, tw, sh), align)
    p.end()
    return img


def _scrim(p: QPainter, x: float, y: float, w: float, h: float) -> None:
    """Darken the bottom of a screen so the desktop controls stay readable on any cover."""
    top = y + h * 0.45
    g = QLinearGradient(0, top, 0, y + h)
    g.setColorAt(0, QColor(0, 0, 0, 0))
    g.setColorAt(0.55, QColor(0, 0, 0, 95))
    g.setColorAt(1, QColor(0, 0, 0, 165))
    p.fillRect(QRectF(x, top, w, y + h - top), g)


def compose_desktop(cover: Image.Image, mons: list[dict], spread: str, style: str, layout: str,
                    title: str, subtitle: str, show_text: bool, scrim: bool, reserve: int = 0,
                    shift: float = 0.0) -> QImage:
    """One image for the whole virtual desktop (set with Windows' "Span"), drawn monitor by monitor."""
    bx, by = min(m["x"] for m in mons), min(m["y"] for m in mons)
    bw = max(m["x"] + m["w"] for m in mons) - bx
    bh = max(m["y"] + m["h"] for m in mons) - by
    primary = next((m for m in mons if m["primary"]), mons[0])
    canvas = QImage(bw, bh, QImage.Format.Format_RGB32)
    canvas.fill(QColor(0, 0, 0))
    p = QPainter(canvas)
    cover = cover.convert("RGB")
    if spread == "span":
        p.drawImage(0, 0, compose(cover, (bw, bh), style, layout, title, subtitle, show_text))
    elif spread == "main" and style != "fill":
        # one continuous frosted-glass field across every screen, the cover only on the main one
        field = background(cover, bw, bh, style)
        for m in mons:
            box = (m["x"] - bx, m["y"] - by, m["x"] - bx + m["w"], m["y"] - by + m["h"])
            part = field.crop(box)
            if m is primary:
                tile = compose(cover, (m["w"], m["h"]), style, layout, title, subtitle, show_text,
                               bg=part, reserve=reserve, shift=shift)
            else:
                tile = pil_to_qimage(_grain(part))
            p.drawImage(box[0], box[1], tile)
    else:
        for m in mons:
            main = m is primary
            if spread == "main" and not main:      # fill style: side screens get the blur
                tile = pil_to_qimage(_grain(background(cover, m["w"], m["h"], "blur")))
            else:
                tile = compose(cover, (m["w"], m["h"]), style, layout, title, subtitle, show_text and main,
                               reserve=reserve if main else 0, shift=shift if main else 0.0)
            p.drawImage(m["x"] - bx, m["y"] - by, tile)
    if scrim:
        _scrim(p, primary["x"] - bx, primary["y"] - by, primary["w"], primary["h"])
    p.end()
    return canvas


# ------------------------------------------------------------------ desktop

def _is_ours(path: str) -> bool:
    try:
        return Path(path).resolve().is_relative_to(WALLPAPER_DIR.resolve())
    except (OSError, ValueError):
        return False


class WallpaperManager:
    """Applies covers and remembers the user's own wallpaper so it can be put back."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self._flip = 0

    def is_ours(self) -> bool:
        return _is_ours(winapi.get_wallpaper())

    def _capture_original(self) -> None:
        cur = winapi.get_wallpaper()
        if cur and _is_ours(cur):
            return
        style, tile = winapi.get_wallpaper_style()
        backup = None
        if cur and os.path.isfile(cur):
            for old in DATA_DIR.glob("original_wallpaper.*"):
                old.unlink(missing_ok=True)
            dst = DATA_DIR / ("original_wallpaper" + (Path(cur).suffix or ".jpg"))
            try:
                shutil.copy2(cur, dst)
                backup = str(dst)
            except OSError:
                log.exception("could not back up the current wallpaper")
        self.cfg["original_wallpaper"] = {"path": cur, "style": style, "tile": tile, "backup": backup}
        log.info("remembered original wallpaper: %r", cur)

    def apply(self, img: QImage) -> None:
        self._capture_original()
        WALLPAPER_DIR.mkdir(parents=True, exist_ok=True)
        self._flip ^= 1      # alternate file names so Windows never serves a cached copy
        path = WALLPAPER_DIR / f"coverwall_{self._flip}.jpg"
        if not img.save(str(path), "JPG", 95):
            raise OSError(f"could not write {path}")
        winapi.set_wallpaper(str(path), winapi.STYLE_SPAN, "0")

    def restore(self) -> None:
        """Put the user's wallpaper back, unless they've already replaced ours themselves."""
        if not self.is_ours():
            return
        orig = self.cfg["original_wallpaper"]
        if not orig:
            return
        path = orig.get("path") or ""
        backup = orig.get("backup")
        # TranscodedWallpaper is Windows' own copy and now holds our cover: use the backup instead
        if path and (not os.path.isfile(path) or Path(path).name.lower().startswith("transcodedwallpaper")):
            path = backup if backup and os.path.isfile(backup) else ""
        winapi.set_wallpaper(path, orig.get("style") or winapi.STYLE_FILL, orig.get("tile") or "0")
        log.info("restored wallpaper %r", path)
