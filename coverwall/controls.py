"""Controls drawn straight onto the desktop: no panel, just the song, a seek bar and big buttons.

The window is see-through. Only the text, the bar and the buttons take clicks; everywhere else
clicks fall through to the desktop and its icons.
"""
from __future__ import annotations

import dataclasses
import time

from PIL import Image, ImageFilter
from PySide6.QtCore import QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QMenu

from .deskwindow import DesktopWindow
from .media import PlayState, Track
from .player import IconButton, fmt_time
from .wallpaper import TEXT_FONT, TITLE_FONT, make_font, pil_to_qimage

HW, HH = 760, 250
BAR_W = 500
TIME_W = 58
BTN_Y = 194            # centre line of the button row
BAR_Y = 122
TEXT_H = 96            # title + subtitle block

ALIGNS = {"left": "Bottom left", "center": "Bottom centre", "right": "Bottom right"}


def _qt_align(align: str):
    h = {"left": Qt.AlignmentFlag.AlignLeft, "right": Qt.AlignmentFlag.AlignRight}.get(
        align, Qt.AlignmentFlag.AlignHCenter)
    return h | Qt.AlignmentFlag.AlignVCenter


class DesktopControls(DesktopWindow):
    play_clicked = Signal()
    prev_clicked = Signal()
    next_clicked = Signal()
    seek_requested = Signal(float)
    shuffle_clicked = Signal()

    def __init__(self, menu: QMenu) -> None:
        super().__init__()
        self.menu = menu
        self.align = "center"
        self.track: Track | None = None
        self.state = PlayState()
        self._seek_frac: float | None = None
        self._shadow: tuple | None = None          # (key, QPixmap)
        self.setFixedSize(HW, HH)
        self.setMouseTracking(True)

        self.btn_shuffle = IconButton("shuffle", 64, 28, self, shadow=True, circle=False)
        self.btn_shuffle.setToolTip("Shuffle")
        self.btn_shuffle.clicked.connect(self.shuffle_clicked)
        self.set_shuffle(None)
        self.btn_prev = IconButton("prev", 64, 30, self, shadow=True, circle=False)
        self.btn_play = IconButton("play", 88, 46, self, shadow=True, circle=False)
        self.btn_next = IconButton("next", 64, 30, self, shadow=True, circle=False)
        self.btn_play.clicked.connect(self.play_clicked)
        self.btn_prev.clicked.connect(self.prev_clicked)
        self.btn_next.clicked.connect(self.next_clicked)

        self._tick = QTimer(self, interval=250, timeout=self._on_tick)
        self._tick.start()
        self.set_align("center")
        self.set_state(self.state)

    # ------------------------------------------------------------ data
    def set_track(self, track: Track | None) -> None:
        self.track = track
        self._shadow = None
        self.update()

    def set_state(self, state: PlayState) -> None:
        self.state = state
        self.btn_play.set_kind("pause" if state.playing else "play")
        self.btn_prev.setEnabled(state.can_prev)
        self.btn_next.setEnabled(state.can_next)
        self.update()

    def set_shuffle(self, on: bool | None) -> None:
        """None = shuffle can't be controlled right now (button dimmed)."""
        self.btn_shuffle.active = bool(on) if on is not None else False
        self.btn_shuffle.setEnabled(on is not None)
        self.btn_shuffle.update()

    def set_cover(self, img) -> None:      # same interface as the card; the wallpaper is the cover
        pass

    # ------------------------------------------------------------ layout
    def _x(self, width: float) -> float:
        return {"left": 0.0, "right": HW - width}.get(self.align, (HW - width) / 2)

    def set_align(self, align: str) -> None:
        self.align = align
        gap = 28
        # [shuffle] [prev] [play] [next]; when centred, the play button sits in the middle
        play_x = {"left": 2 * (64 + gap), "right": HW - 64 - gap - 88}.get(self.align, HW / 2 - 44)
        self.btn_play.move(round(play_x), BTN_Y - 44)
        self.btn_prev.move(round(play_x - gap - 64), BTN_Y - 32)
        self.btn_shuffle.move(round(play_x - 2 * (gap + 64)), BTN_Y - 32)
        self.btn_next.move(round(play_x + 88 + gap), BTN_Y - 32)
        bx = self._x(TIME_W * 2 + 24 + BAR_W)
        self._time_l = QRectF(bx, BAR_Y - 9, TIME_W, 23)
        self._bar = QRectF(bx + TIME_W + 12, BAR_Y, BAR_W, 5)
        self._time_r = QRectF(bx + TIME_W + 24 + BAR_W, BAR_Y - 9, TIME_W, 23)
        self._shadow = None
        self.update()

    def place(self) -> None:
        geo = QGuiApplication.primaryScreen().availableGeometry()
        margin = max(48, round(geo.width() * 0.04))
        x = {"left": geo.left() + margin, "right": geo.right() - HW - margin}.get(
            self.align, geo.center().x() - HW // 2)
        self.move(x, geo.bottom() - HH - max(30, round(geo.height() * 0.045)))

    # ------------------------------------------------------------ text
    def _texts(self) -> tuple[str, str]:
        if self.track is None:
            return "Nothing playing", "Click ▶ to open Apple Music"
        sub = " · ".join(x for x in (self.track.artist, self.track.album) if x)
        return self.track.title or "Unknown title", sub

    def _fonts(self) -> tuple[QFont, QFont, QFont]:
        return (make_font(TITLE_FONT, 42, QFont.Weight.DemiBold), make_font(TEXT_FONT, 21),
                make_font(TEXT_FONT, 13, QFont.Weight.DemiBold))

    def _draw_text(self, p: QPainter, color: QColor | None) -> None:
        """Title, subtitle and times. color=None paints everything black (for the shadow layer)."""
        title, sub = self._texts()
        tf, sf, mf = self._fonts()
        al = _qt_align(self.align)
        black = QColor(0, 0, 0)
        p.setFont(tf)
        p.setPen(color or black)
        p.drawText(QRectF(0, 0, HW, 60), al,
                   QFontMetricsF(tf).elidedText(title, Qt.TextElideMode.ElideRight, HW))
        p.setFont(sf)
        p.setPen(QColor(255, 255, 255, 215) if color else black)
        p.drawText(QRectF(0, 60, HW, 34), al,
                   QFontMetricsF(sf).elidedText(sub, Qt.TextElideMode.ElideRight, HW))

    def _shadow_layer(self) -> QPixmap:
        """Soft blurred shadow behind the text, rebuilt only when the song or layout changes."""
        dpr = self.devicePixelRatioF()
        key = (self._texts(), self.align, dpr)
        if self._shadow is None or self._shadow[0] != key:
            w, h = round(HW * dpr), round((TEXT_H + 8) * dpr)
            img = QImage(w, h, QImage.Format.Format_ARGB32)
            img.fill(Qt.GlobalColor.transparent)
            img.setDevicePixelRatio(dpr)
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            p.translate(0, 2)
            self._draw_text(p, None)
            p.end()
            raw = img.convertToFormat(QImage.Format.Format_RGBA8888)
            pil = Image.frombuffer("RGBA", (w, h), bytes(raw.constBits()), "raw", "RGBA", 0, 1)
            alpha = pil.getchannel("A").filter(ImageFilter.GaussianBlur(6 * dpr)).point(lambda v: min(255, v * 2))
            shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            shadow.putalpha(alpha.point(lambda v: v * 150 // 255))
            pix = QPixmap.fromImage(pil_to_qimage(shadow))
            pix.setDevicePixelRatio(dpr)
            self._shadow = (key, pix)
        return self._shadow[1]

    # ------------------------------------------------------------ painting
    def _position(self) -> float:
        if self._seek_frac is not None:
            return self._seek_frac * self.state.duration
        return self.state.position_now()

    def _seek_zone(self) -> QRectF:
        return self._bar.adjusted(-6, -12, 6, 12)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing |
                         QPainter.RenderHint.SmoothPixmapTransform)
        # invisible (alpha 1) backing so the text itself can be right-clicked
        title, sub = self._texts()
        tf, sf, mf = self._fonts()
        tw = min(HW, max(QFontMetricsF(tf).horizontalAdvance(title), QFontMetricsF(sf).horizontalAdvance(sub)))
        p.fillRect(QRectF(self._x(tw), 0, tw, TEXT_H), QColor(0, 0, 0, 1))

        p.drawPixmap(0, 0, self._shadow_layer())
        self._draw_text(p, QColor(255, 255, 255, 250))

        st = self.state
        if self.track is not None and st.duration > 0:
            p.fillRect(self._seek_zone(), QColor(0, 0, 0, 1))
            bar = self._bar
            frac = min(1.0, self._position() / st.duration)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 70))
            p.drawRoundedRect(bar.translated(0, 1.5), 2.5, 2.5)
            p.setBrush(QColor(255, 255, 255, 80))
            p.drawRoundedRect(bar, 2.5, 2.5)
            p.setBrush(QColor(255, 255, 255, 245))
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(5.0, bar.width() * frac), bar.height()), 2.5, 2.5)
            if self._seek_frac is not None:
                p.drawEllipse(QRectF(bar.x() + bar.width() * frac - 8, bar.center().y() - 8, 16, 16))
            pos = self._position()
            p.setFont(mf)
            for dy, col in ((1.5, QColor(0, 0, 0, 120)), (0, QColor(255, 255, 255, 220))):
                p.setPen(col)
                p.drawText(self._time_l.translated(0, dy),
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, fmt_time(pos))
                p.drawText(self._time_r.translated(0, dy),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                           "-" + fmt_time(st.duration - pos))

    def _on_tick(self) -> None:
        if self.state.playing and self.isVisible():
            self.update(QRect(0, BAR_Y - 18, HW, 40))

    # ------------------------------------------------------------ mouse
    def _frac_at(self, x: float) -> float:
        return min(1.0, max(0.0, (x - self._bar.x()) / self._bar.width()))

    def _can_seek(self) -> bool:
        return self.track is not None and self.state.can_seek and self.state.duration > 0

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._can_seek() and self._seek_zone().contains(e.position()):
            self._seek_frac = self._frac_at(e.position().x())
            self.update()

    def mouseMoveEvent(self, e):
        if self._seek_frac is not None:
            self._seek_frac = self._frac_at(e.position().x())
            self.update()
        if self._can_seek() and self._seek_zone().contains(e.position()):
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

    def contextMenuEvent(self, e):
        self.menu.popup(e.globalPos())
