"""The floating mini player: cover, title, seek bar and transport buttons."""
from __future__ import annotations

import dataclasses
import time

from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter,
                           QPainterPath, QPen, QPixmap, QTransform)
from PySide6.QtWidgets import QAbstractButton, QMenu, QWidget

from .deskwindow import DesktopWindow
from .media import PlayState, Track
from .wallpaper import TEXT_FONT, make_font, pil_to_qimage

W, H = 400, 124
PAD = 14
COVER = 96
RADIUS = 18
TX = PAD + COVER + PAD          # text column x
TW = W - TX - PAD               # text column width
BAR_Y = 64


def fmt_time(s: float) -> str:
    s = int(max(0, s))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02}:{sec:02}" if h else f"{m}:{sec:02}"


def rounded(img: QImage, w: float, h: float, radius: float, dpr: float) -> QPixmap:
    """Scale/crop `img` to w x h logical px and round its corners, at device resolution."""
    pw, ph = max(1, round(w * dpr)), max(1, round(h * dpr))
    src = img.scaled(pw, ph, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                     Qt.TransformationMode.SmoothTransformation)
    src = src.copy((src.width() - pw) // 2, (src.height() - ph) // 2, pw, ph)
    out = QImage(pw, ph, QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, pw, ph), radius * dpr, radius * dpr)
    p.fillPath(path, QBrush(src))
    p.end()
    pix = QPixmap.fromImage(out)
    pix.setDevicePixelRatio(dpr)
    return pix


class IconButton(QAbstractButton):
    """Round transport button. filled=True draws a white disc with a dark glyph;
    shadow=True adds a soft drop shadow so it reads on top of any wallpaper;
    circle=False shows only the glyph (it grows a little on hover instead of a hover circle)."""

    def __init__(self, kind: str, box: int, glyph: int, parent: QWidget,
                 filled: bool = False, shadow: bool = False, circle: bool = True) -> None:
        super().__init__(parent)
        self.kind, self.glyph, self.filled, self.shadow = kind, glyph, filled, shadow
        self.circle = circle
        self.active: bool | None = None     # for toggles (shuffle): True on, False off
        self.setFixedSize(box, box)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._hover = False

    def set_kind(self, kind: str) -> None:
        if kind != self.kind:
            self.kind = kind
            self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def _glyph(self, c: QPointF) -> QPainterPath:
        s = float(self.glyph)
        path = QPainterPath()
        if self.kind == "play":
            path.moveTo(c.x() - s * 0.30, c.y() - s * 0.40)
            path.lineTo(c.x() + s * 0.42, c.y())
            path.lineTo(c.x() - s * 0.30, c.y() + s * 0.40)
            path.closeSubpath()
        elif self.kind == "pause":
            bw, bh, gap = s * 0.20, s * 0.72, s * 0.16
            path.addRoundedRect(QRectF(c.x() - gap / 2 - bw, c.y() - bh / 2, bw, bh), 1.5, 1.5)
            path.addRoundedRect(QRectF(c.x() + gap / 2, c.y() - bh / 2, bw, bh), 1.5, 1.5)
        elif self.kind in ("next", "prev"):
            d = 1 if self.kind == "next" else -1
            tw, th = s * 0.40, s * 0.50
            for i in (0, 1):
                x0 = c.x() + d * (-tw + i * tw)
                path.moveTo(x0, c.y() - th / 2)
                path.lineTo(x0 + d * tw, c.y())
                path.lineTo(x0, c.y() + th / 2)
                path.closeSubpath()
        elif self.kind == "menu":
            for dx in (-5, 0, 5):
                path.addEllipse(QPointF(c.x() + dx, c.y()), 1.6, 1.6)
        elif self.kind == "shuffle":       # two crossing arrows (drawn as strokes)
            x, y = c.x(), c.y()
            L, R, T, B, a = -0.44 * s, 0.42 * s, -0.27 * s, 0.27 * s, 0.14 * s
            for y0, y1 in ((T, B), (B, T)):
                path.moveTo(x + L, y + y0)
                path.lineTo(x - 0.20 * s, y + y0)
                path.cubicTo(x + 0.02 * s, y + y0, x + 0.02 * s, y + y1, x + 0.24 * s, y + y1)
                path.lineTo(x + R, y + y1)
                path.moveTo(x + R - a, y + y1 - a)
                path.lineTo(x + R, y + y1)
                path.lineTo(x + R - a, y + y1 + a)
        return path

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on = self.isEnabled()
        if self.filled:
            if self.shadow:
                p.setBrush(QColor(0, 0, 0, 70))
                p.drawEllipse(r.adjusted(2, 4, -2, 0))
            alpha = 255 if (self._hover and not self.isDown()) else (205 if self.isDown() else 232)
            p.setBrush(QColor(255, 255, 255, alpha if on else 90))
            p.drawEllipse(r.adjusted(2, 2, -2, -2))
            ink = QColor(17, 17, 20)
        else:
            hover = on and (self._hover or self.isDown())
            # alpha 1 is invisible but keeps the whole circle clickable on a see-through window
            show_circle = hover and self.circle
            p.setBrush(QColor(255, 255, 255, (60 if self.isDown() else 34) if show_circle else 1))
            p.drawEllipse(r)
            ink = QColor(255, 255, 255, (255 if hover else 232) if on else 80)
            if self.active is False and on:
                ink.setAlpha(150 if hover else 115)
        c = r.center()
        path = self._glyph(c)
        if not self.circle and on and (self._hover or self.isDown()):
            k = 0.92 if self.isDown() else 1.1
            path = QTransform().translate(c.x(), c.y()).scale(k, k).translate(-c.x(), -c.y()).map(path)
        stroke = self.kind == "shuffle"
        width = self.glyph * 0.085 if stroke else 1.6
        pen = QPen(ink, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        if self.shadow and not self.filled:
            sh = QColor(0, 0, 0, 120 if ink.alpha() > 200 else 70)
            p.setBrush(Qt.BrushStyle.NoBrush if stroke else sh)
            p.setPen(QPen(sh, width + 0.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path.translated(0, 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush if stroke else ink)
        p.setPen(Qt.PenStyle.NoPen if self.kind == "menu" else pen)
        p.drawPath(path)
        if self.active:                      # little dot under an active toggle
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ink)
            p.drawEllipse(QPointF(c.x(), c.y() + self.glyph * 0.62), 2.6, 2.6)


class PlayerWidget(DesktopWindow):
    play_clicked = Signal()
    prev_clicked = Signal()
    next_clicked = Signal()
    seek_requested = Signal(float)      # seconds
    cover_clicked = Signal()
    moved = Signal(list)                # [x, y]

    def __init__(self, menu: QMenu) -> None:
        super().__init__()
        self.menu = menu
        self.track: Track | None = None
        self.state = PlayState()
        self._cover_img: QImage | None = None
        self._bg_img: QImage | None = None
        self._cache: dict = {}
        self._seek_frac: float | None = None
        self._press: QPoint | None = None

        self.setFixedSize(W, H)
        self.setMouseTracking(True)

        mid = TX + TW // 2
        self.btn_prev = IconButton("prev", 34, 18, self)
        self.btn_play = IconButton("play", 42, 22, self)
        self.btn_next = IconButton("next", 34, 18, self)
        self.btn_menu = IconButton("menu", 24, 14, self)
        cy = 100
        self.btn_prev.move(mid - 54 - 17, cy - 17)
        self.btn_play.move(mid - 21, cy - 21)
        self.btn_next.move(mid + 54 - 17, cy - 17)
        self.btn_menu.move(W - PAD - 24 + 6, 8)
        self.btn_play.clicked.connect(self.play_clicked)
        self.btn_prev.clicked.connect(self.prev_clicked)
        self.btn_next.clicked.connect(self.next_clicked)
        self.btn_menu.clicked.connect(lambda: self.menu.popup(self.btn_menu.mapToGlobal(
            QPoint(0, self.btn_menu.height()))))

        self._tick = QTimer(self, interval=250, timeout=self._on_tick)
        self._tick.start()
        self._save_timer = QTimer(self, singleShot=True, interval=600)
        self._save_timer.timeout.connect(lambda: self.moved.emit([self.x(), self.y()]))
        self.set_state(self.state)

    # ------------------------------------------------------------ data
    def set_track(self, track: Track | None) -> None:
        self.track = track
        if track is None:
            self.set_cover(None)
        self.update()

    def set_state(self, state: PlayState) -> None:
        self.state = state
        self.btn_play.set_kind("pause" if state.playing else "play")
        self.btn_prev.setEnabled(state.can_prev)
        self.btn_next.setEnabled(state.can_next)
        self.update()

    def set_cover(self, img: Image.Image | None) -> None:
        if img is None:
            self._cover_img = self._bg_img = None
        else:
            img = img.convert("RGB")
            if max(img.size) > 400:
                img = img.copy()
                img.thumbnail((400, 400), Image.Resampling.LANCZOS)
            self._cover_img = pil_to_qimage(img)
            bg = ImageOps.fit(img, (W // 4, H // 4), Image.Resampling.BICUBIC)
            bg = bg.filter(ImageFilter.GaussianBlur(5))
            bg = ImageEnhance.Brightness(ImageEnhance.Color(bg).enhance(1.3)).enhance(0.62)
            self._bg_img = pil_to_qimage(bg)
        self._cache.clear()
        self.update()

    # ------------------------------------------------------------ window behaviour
    def place(self, pos: list | None) -> None:
        if pos and QGuiApplication.screenAt(QPoint(pos[0] + W // 2, pos[1] + H // 2)) is not None:
            self.move(pos[0], pos[1])
        else:
            geo = QGuiApplication.primaryScreen().availableGeometry()
            self.move(geo.right() - W - 24, geo.bottom() - H - 24)

    # ------------------------------------------------------------ painting
    def _pix(self, name: str, img: QImage, w: float, h: float, r: float) -> QPixmap:
        dpr = self.devicePixelRatioF()
        key = (name, dpr)
        if key not in self._cache:
            self._cache[key] = rounded(img, w, h, r, dpr)
        return self._cache[key]

    def _bar_rect(self) -> QRectF:
        return QRectF(TX, BAR_Y, TW, 4)

    def _position(self) -> float:
        if self._seek_frac is not None:
            return self._seek_frac * self.state.duration
        return self.state.position_now()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing |
                         QPainter.RenderHint.SmoothPixmapTransform)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), RADIUS, RADIUS)

        if self._bg_img is not None:
            p.drawPixmap(0, 0, self._pix("bg", self._bg_img, W, H, RADIUS))
            p.fillPath(outline, QColor(0, 0, 0, 60))
        else:
            p.fillPath(outline, QColor(28, 28, 32, 238))
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.drawPath(outline)

        # cover
        if self._cover_img is not None:
            p.drawPixmap(PAD, PAD, self._pix("cover", self._cover_img, COVER, COVER, 10))
        else:
            ph = QPainterPath()
            ph.addRoundedRect(QRectF(PAD, PAD, COVER, COVER), 10, 10)
            p.fillPath(ph, QColor(255, 255, 255, 22))
            f = QFont("Segoe UI Symbol")
            f.setPixelSize(40)
            p.setFont(f)
            p.setPen(QColor(255, 255, 255, 110))
            p.drawText(QRectF(PAD, PAD, COVER, COVER), Qt.AlignmentFlag.AlignCenter, "♫")

        # text
        if self.track is not None:
            title = self.track.title or "Unknown title"
            sub = " · ".join(x for x in (self.track.artist, self.track.album) if x)
        else:
            title, sub = "Nothing playing", "Press play to open Apple Music"
        left_mid = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        tf = make_font(TEXT_FONT, 15, QFont.Weight.DemiBold)
        sf = make_font(TEXT_FONT, 12)
        p.setFont(tf)
        p.setPen(QColor(255, 255, 255, 245))
        p.drawText(QRectF(TX, 12, TW - 22, 22), left_mid,
                   QFontMetricsF(tf).elidedText(title, Qt.TextElideMode.ElideRight, TW - 22))
        p.setFont(sf)
        p.setPen(QColor(255, 255, 255, 175))
        p.drawText(QRectF(TX, 34, TW, 18), left_mid,
                   QFontMetricsF(sf).elidedText(sub, Qt.TextElideMode.ElideRight, TW))

        # seek bar
        st = self.state
        bar = self._bar_rect()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 50))
        p.drawRoundedRect(bar, 2, 2)
        if st.duration > 0:
            frac = min(1.0, self._position() / st.duration)
            p.setBrush(QColor(255, 255, 255, 225))
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(4.0, bar.width() * frac), bar.height()), 2, 2)
            if self._seek_frac is not None:
                p.drawEllipse(QPointF(bar.x() + bar.width() * frac, bar.center().y()), 6, 6)
            tm = make_font(TEXT_FONT, 10)
            p.setFont(tm)
            p.setPen(QColor(255, 255, 255, 150))
            pos = self._position()
            p.drawText(QRectF(TX, BAR_Y + 7, TW, 14), left_mid, fmt_time(pos))
            p.drawText(QRectF(TX, BAR_Y + 7, TW, 14), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       "-" + fmt_time(st.duration - pos))

    def _on_tick(self) -> None:
        if self.state.playing and self.isVisible():
            self.update(QRect(TX - 8, BAR_Y - 8, TW + 16, 30))

    # ------------------------------------------------------------ mouse
    def _seek_zone(self) -> QRectF:
        b = self._bar_rect()
        return QRectF(b.x() - 6, b.y() - 9, b.width() + 12, b.height() + 18)

    def _frac_at(self, x: float) -> float:
        b = self._bar_rect()
        return min(1.0, max(0.0, (x - b.x()) / b.width()))

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pos = e.position()
        if self.state.can_seek and self.state.duration > 0 and self._seek_zone().contains(pos):
            self._seek_frac = self._frac_at(pos.x())
            self.update()
        elif QRectF(PAD, PAD, COVER, COVER).contains(pos):
            self._press = e.globalPosition().toPoint()
        elif self.windowHandle():
            self.windowHandle().startSystemMove()

    def mouseMoveEvent(self, e):
        if self._seek_frac is not None:
            self._seek_frac = self._frac_at(e.position().x())
            self.update()
        elif self._press is not None and \
                (e.globalPosition().toPoint() - self._press).manhattanLength() > 5:
            self._press = None
            if self.windowHandle():
                self.windowHandle().startSystemMove()
        if self.state.can_seek and self.state.duration > 0 and self._seek_zone().contains(e.position()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif QRectF(PAD, PAD, COVER, COVER).contains(e.position()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()

    def mouseReleaseEvent(self, e):
        if self._seek_frac is not None:
            target = self._seek_frac * self.state.duration
            self._seek_frac = None
            self.state = dataclasses.replace(self.state, position=target, stamp=time.time())
            self.seek_requested.emit(target)
            self.update()
        elif self._press is not None:
            self._press = None
            self.cover_clicked.emit()

    def moveEvent(self, e):
        super().moveEvent(e)
        self._save_timer.start()

    def contextMenuEvent(self, e):
        self.menu.popup(e.globalPos())

    def sizeHint(self) -> QSize:
        return QSize(W, H)
