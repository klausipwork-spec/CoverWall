"""Wires the media reader, wallpaper builder, mini player and tray icon together."""
from __future__ import annotations

import dataclasses
import io
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QActionGroup, QColor, QGuiApplication, QIcon, QLinearGradient,
                           QPainter, QPainterPath, QPixmap, QTransform)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import artwork, wallpaperengine, winapi
from .config import APP_NAME, APPLE_MUSIC_AUMID, Config
from .media import Artwork, MediaWorker, PlayState, Track, is_apple
from .applemusic_ui import AppleMusicUI
from .controls import ALIGNS, DesktopControls
from .player import PlayerWidget
from .wallpaper import LAYOUTS, SPREADS, STYLES, WallpaperManager, compose_desktop

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(size / 256, size / 256)
        g = QLinearGradient(0, 0, 256, 256)
        g.setColorAt(0, QColor("#4F46E5"))
        g.setColorAt(1, QColor("#06B6D4"))
        bg = QPainterPath()
        bg.addRoundedRect(QRectF(8, 8, 240, 240), 56, 56)
        p.fillPath(bg, g)
        note = QPainterPath()
        for cx, cy in ((92, 182), (176, 160)):
            head = QPainterPath()
            head.addEllipse(QPointF(0, 0), 30, 22)
            note.addPath(QTransform().translate(cx, cy).rotate(-22).map(head))
        note.addRect(QRectF(110, 66, 14, 112))
        note.addRect(QRectF(194, 44, 14, 112))
        beam = QPainterPath()
        beam.moveTo(110, 66)
        beam.lineTo(208, 44)
        beam.lineTo(208, 80)
        beam.lineTo(110, 102)
        beam.closeSubpath()
        note.addPath(beam)
        note.setFillRule(Qt.FillRule.WindingFill)
        p.fillPath(note, QColor("white"))
        p.end()
        icon.addPixmap(pm)
    return icon


def startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pyw if pyw.exists() else sys.executable}" "{ROOT / "CoverWall.pyw"}"'


class Controller(QObject):
    cover_upgraded = Signal(object, object)      # (Track, PIL.Image) hi-res cover found
    shuffle_read = Signal(object)                # Apple Music's shuffle: True / False / None
    wallpaper_applied = Signal(object)           # Track whose cover is now the Windows wallpaper

    def __init__(self, qapp: QApplication) -> None:
        super().__init__()
        self.qapp = qapp
        self.cfg = Config()
        self.walls = WallpaperManager(self.cfg)
        self.we = wallpaperengine.WallpaperEngine()
        self.we_installed = wallpaperengine.installed()
        self._wall_track: Track | None = None
        self._music_since = 0.0                  # when music started playing (0 = not playing)
        self._music_seen = time.monotonic()      # last time music was seen playing
        self._we_stop_sent = 0.0
        self.media = MediaWorker(self.cfg["source"])
        self.am = AppleMusicUI()
        self._am_shuffle: bool | None = None
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wallpaper")
        self.track: Track | None = None
        self.state = PlayState()
        self._raw_state = PlayState()            # as the player reported it
        self._seek_ui = False                    # seek by moving Apple Music's own progress bar
        self.art: Artwork | None = None
        self.thumb: Image.Image | None = None
        self.gen = 0
        self._last_key = None
        self._closing = False
        self._stopped_hidden = False             # controls hidden because the music stopped
        self._stop_hide_armed = True             # False after the tray brings them back while stopped
        self.country = (self.cfg["store_country"] or winapi.region_code() or "us").lower()

        self.menu = QMenu()
        self.card = PlayerWidget(self.menu)          # compact mini player (optional)
        self.hud = DesktopControls(self.menu)        # controls drawn on the desktop (default)
        self.views = (self.card, self.hud)
        self.tray = QSystemTrayIcon(app_icon(), self)
        self._build_menu()

        self.idle_timer = QTimer(self, singleShot=True, interval=8000, timeout=self._on_idle)
        self.screen_timer = QTimer(self, singleShot=True, interval=1500, timeout=self._screens_changed)
        self.shuffle_timer = QTimer(self, interval=2500, timeout=self._poll_shuffle)
        self.we_timer = QTimer(self, interval=2000, timeout=self._sync_wallpaper_engine)
        self.stop_hide_timer = QTimer(self, singleShot=True, timeout=self._hide_when_stopped)

        self.media.track_changed.connect(self._on_track)
        self.media.state_changed.connect(self._on_state)
        self.media.artwork_ready.connect(self._on_artwork)
        self.cover_upgraded.connect(self._on_cover_upgraded)
        self.shuffle_read.connect(self._on_shuffle_read)
        self.wallpaper_applied.connect(self._on_wallpaper_applied)
        self.hud.shuffle_clicked.connect(self.toggle_shuffle)
        for v in self.views:
            v.play_clicked.connect(self.play_pause)
            v.prev_clicked.connect(self.media.previous)
            v.next_clicked.connect(self.media.next)
            v.seek_requested.connect(self.seek)
        self.card.cover_clicked.connect(self.open_player_app)
        self.card.moved.connect(lambda pos: self.cfg.__setitem__("player_pos", pos))
        self.tray.activated.connect(self._on_tray)
        qapp.screenAdded.connect(lambda *_: self.screen_timer.start())
        qapp.screenRemoved.connect(lambda *_: self.screen_timer.start())
        for s in qapp.screens():
            s.geometryChanged.connect(lambda *_: self.screen_timer.start())
        qapp.aboutToQuit.connect(self._shutdown)

        artwork.prune_cache()
        self.card.set_mode(self.cfg["player_mode"])
        self.card.place(self.cfg["player_pos"])
        self.hud.set_mode("desktop")
        self._apply_controls()
        self._sync_stopped()
        self.tray.setToolTip(APP_NAME)
        self.tray.show()
        self.media.start()
        self.shuffle_timer.start()
        if self.we_installed or self.cfg["wallpaper_engine_stopped"]:
            self.we_timer.start()
        self._poll_shuffle()          # also loads UI Automation up front, so the first click is instant
        self._sync_menu()

    # ------------------------------------------------------------------ menu
    def _build_menu(self) -> None:
        m = self.menu
        self.a_now = m.addAction("Nothing playing")
        self.a_now.setEnabled(False)
        m.addSeparator()
        self.a_play = m.addAction("Play", self.play_pause)
        self.a_next = m.addAction("Next", self.media.next)
        self.a_prev = m.addAction("Previous", self.media.previous)
        self.a_shuffle = m.addAction("Shuffle", self.toggle_shuffle)
        self.a_shuffle.setCheckable(True)
        m.addSeparator()

        sub = m.addMenu("Controls")
        self._radio(sub, "controls", {"desktop": "On the desktop", "card": "Mini player card",
                                      "hidden": "Hidden (tray menu only)"},
                    lambda v: (self._apply_controls(), self.rerender()))
        sub.addSeparator()
        self._check(sub, "Hide when the music stops", "hide_controls_when_stopped",
                    lambda v: (self._sync_stopped(), self._apply_controls()))
        sub = m.addMenu("Desktop controls position")
        self._radio(sub, "controls_align", ALIGNS, lambda v: self._apply_controls())
        sub = m.addMenu("Mini player card")
        self._radio(sub, "player_mode", {"desktop": "Behind windows", "normal": "Normal window",
                                         "top": "Always on top"},
                    lambda v: self.card.set_mode(v))
        m.addSeparator()

        self.a_wall = m.addAction("Use cover as wallpaper", self._toggle_wallpaper)
        self.a_wall.setCheckable(True)
        sub = m.addMenu("Wallpaper style")
        self._radio(sub, "style", STYLES, lambda v: self.rerender())
        sub = m.addMenu("Multiple screens")
        self._radio(sub, "spread", SPREADS, lambda v: self.rerender())
        sub = m.addMenu("Cover position (square-cover styles)")
        self._radio(sub, "layout", LAYOUTS, lambda v: self.rerender())
        sub.addSeparator()
        sub.addAction("Move cover up a little", lambda: self._nudge(-1))
        sub.addAction("Move cover down a little", lambda: self._nudge(1))
        sub.addAction("Reset cover height", lambda: self._nudge(0))
        self.a_text = self._check(m, "Song title in the picture (if controls aren't on the desktop)",
                                  "show_text", lambda v: self.rerender())
        self.a_hires = self._check(m, "High-resolution artwork (from Apple)", "hires_art",
                                   lambda v: self.rerender())
        sub = m.addMenu("When the music app is closed")
        self._radio(sub, "idle_action", {"keep": "Keep the last cover", "restore": "Put my wallpaper back"},
                    lambda v: None)
        self._check(m, "Put my wallpaper back when CoverWall exits", "restore_on_exit", lambda v: None)
        if self.we_installed:
            self._check(m, "Stop Wallpaper Engine while music plays", "stop_wallpaper_engine",
                        lambda v: self._sync_wallpaper_engine(now=True))
        m.addAction("Refresh wallpaper now", self.refresh_wallpaper)
        m.addSeparator()

        sub = m.addMenu("Follow")
        self._radio(sub, "source", {"apple": "Apple Music / iTunes only", "any": "Any media player"},
                    lambda v: self.media.set_source(v))
        m.addAction("Open Apple Music", lambda: winapi.open_app(APPLE_MUSIC_AUMID))
        self.a_startup = m.addAction("Start with Windows", self._toggle_startup)
        self.a_startup.setCheckable(True)
        m.addSeparator()
        m.addAction("Exit", self.quit)
        m.aboutToShow.connect(self._sync_menu)
        self.tray.setContextMenu(m)

    def _radio(self, menu: QMenu, key: str, options: dict, on_change) -> None:
        group = QActionGroup(menu)
        for value, label in options.items():
            a = QAction(label, menu, checkable=True, checked=self.cfg[key] == value)
            a.triggered.connect(lambda _=False, v=value: (self.cfg.__setitem__(key, v), on_change(v)))
            group.addAction(a)
            menu.addAction(a)

    def _check(self, menu: QMenu, label: str, key: str, on_change) -> QAction:
        a = QAction(label, menu, checkable=True, checked=bool(self.cfg[key]))
        a.toggled.connect(lambda v: (self.cfg.__setitem__(key, v), on_change(v)))
        menu.addAction(a)
        return a

    def _sync_menu(self) -> None:
        t = self.track
        self.a_now.setText(f"♪  {t.title} — {t.artist}" if t else "Nothing playing")
        self.a_play.setText("Pause" if self.state.playing else "Play")
        self.a_next.setEnabled(self.state.can_next)
        self.a_prev.setEnabled(self.state.can_prev)
        shuffle = self._shuffle()
        self.a_shuffle.setEnabled(shuffle is not None)
        self.a_shuffle.setChecked(bool(shuffle))
        self.a_wall.setChecked(bool(self.cfg["wallpaper_enabled"]))
        self.a_startup.setChecked(winapi.get_run_at_startup(APP_NAME) is not None)

    def _on_tray(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._toggle_controls()
        elif reason == QSystemTrayIcon.ActivationReason.MiddleClick:
            self.play_pause()

    # ------------------------------------------------------------------ actions
    def play_pause(self) -> None:
        if self.media.has_session():
            self.media.play_pause()
        else:
            self.open_player_app()

    def seek(self, seconds: float) -> None:
        if self._seek_ui:        # Apple Music ignores seeks sent through Windows: move its own bar
            self.am.seek(seconds, self.state.duration).add_done_callback(lambda f: self.media.poke())
        else:
            self.media.seek(seconds)

    def _wants_ui_seek(self) -> bool:
        return (self.track is not None and is_apple(self.track.app_id)
                and not self._raw_state.can_seek and self.am.seekable)

    # ------------------------------------------------------------------ shuffle
    def _shuffle(self) -> bool | None:
        """Current shuffle state, or None when it can't be controlled."""
        if self.track is None:
            return None
        if self.state.can_shuffle:
            return bool(self.state.shuffle)
        return self._am_shuffle

    def toggle_shuffle(self) -> None:
        current = self._shuffle()
        if current is None:
            return
        if self.state.can_shuffle:                 # players that publish shuffle to Windows
            self.media.set_shuffle(not current)
            self.state = dataclasses.replace(self.state, shuffle=not current)
        else:                                      # Apple Music: press its own Shuffle button
            self._am_shuffle = not current
            self.am.toggle_shuffle().add_done_callback(lambda f: self.shuffle_read.emit(f.result()))
        self.hud.set_shuffle(not current)

    def _poll_shuffle(self) -> None:
        if self.track is not None and is_apple(self.track.app_id) and not self.state.can_shuffle:
            self.am.shuffle_state().add_done_callback(lambda f: self.shuffle_read.emit(f.result()))
        elif self.track is None and self._am_shuffle is None:
            self.am.shuffle_state()                # warm-up only

    def _on_shuffle_read(self, value) -> None:
        self._am_shuffle = value if self.track is not None else None
        self.hud.set_shuffle(self._shuffle())
        if self._wants_ui_seek() != self._seek_ui:   # Apple Music's progress bar appeared / went
            self._apply_state()

    def open_player_app(self) -> None:
        app_id = self.media.current_app_id()
        try:
            if app_id and "!" in app_id:          # a Store app id like Apple Music's
                winapi.open_app(app_id)
            elif not app_id:
                winapi.open_app(APPLE_MUSIC_AUMID)
        except OSError:
            log.exception("could not open %s", app_id)

    def _apply_controls(self) -> None:
        mode = self.cfg["controls"]
        self.hud.set_align(self.cfg["controls_align"])
        self.hud.place()
        show = not (self._stopped_hidden and self.cfg["hide_controls_when_stopped"])
        self.hud.setVisible(show and mode == "desktop")
        self.card.setVisible(show and mode == "card")

    # ------------------------------------------------------------------ hide when stopped
    def _sync_stopped(self) -> None:
        """Music playing: controls back at once. Stopped, paused or closed: hide them after a
        few seconds (the same moment Wallpaper Engine comes back), so a quick pause can be undone."""
        if self._closing:
            return
        if self.track is not None and self.state.playing:
            self.stop_hide_timer.stop()
            self._stop_hide_armed = True
            if self._stopped_hidden:
                self._stopped_hidden = False
                self._apply_controls()
        elif (self.cfg["hide_controls_when_stopped"] and self._stop_hide_armed
              and not self._stopped_hidden and not self.stop_hide_timer.isActive()):
            self.stop_hide_timer.start(max(0, int(self.cfg["controls_hide_delay"] * 1000)))

    def _hide_when_stopped(self) -> None:
        if self.track is not None and self.state.playing:
            return
        self._stopped_hidden = True
        self._apply_controls()

    def _unhide_stopped(self) -> None:
        """Brought back by hand (tray click, opening CoverWall again): stay until music plays."""
        self.stop_hide_timer.stop()
        self._stopped_hidden = False
        self._stop_hide_armed = False

    def show_player(self) -> None:
        if self.cfg["controls"] == "hidden":
            self.cfg["controls"] = "desktop"
            self.rerender()
        self._unhide_stopped()
        self._apply_controls()

    def _toggle_controls(self) -> None:
        """Tray click: hide the controls, or bring them back."""
        if self.cfg["controls"] == "hidden" or self._stopped_hidden:
            self.show_player()
        else:
            view = self.hud if self.cfg["controls"] == "desktop" else self.card
            view.setVisible(not view.isVisible())

    def _screens_changed(self) -> None:
        self.hud.place()
        self.refresh_wallpaper()

    def _toggle_wallpaper(self) -> None:
        on = not self.cfg["wallpaper_enabled"]
        self.cfg["wallpaper_enabled"] = on
        if on:
            self.rerender()
        else:
            self.gen += 1
            self._last_key = None
            self._wall_track = None
            self.pool.submit(self._safe, self.walls.restore)
            self._sync_wallpaper_engine(now=True)

    def _toggle_startup(self) -> None:
        on = winapi.get_run_at_startup(APP_NAME) is None
        winapi.set_run_at_startup(APP_NAME, startup_command() if on else None)

    def refresh_wallpaper(self) -> None:
        self._last_key = None
        if self.art is not None:
            self.media.refetch_artwork()

    def quit(self) -> None:
        self.qapp.quit()

    def _shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        for v in self.views:
            v.hide()
        self.tray.hide()
        self.media.stop()
        self.shuffle_timer.stop()
        self.we_timer.stop()
        self.am.shutdown()
        owed = bool(self.cfg["wallpaper_engine_stopped"])
        self.we.shutdown(play=owed)               # the cover won't be kept up to date any more
        if owed:
            self.cfg["wallpaper_engine_stopped"] = False
        self.gen += 1
        self.pool.shutdown(wait=True, cancel_futures=True)
        if self.cfg["restore_on_exit"] and self.cfg["wallpaper_enabled"]:
            self._safe(self.walls.restore)

    # ------------------------------------------------------------------ media events
    def _on_track(self, track: Track | None) -> None:
        self.track = track
        for v in self.views:
            v.set_track(track)
        if track is None:
            self.art, self.thumb = None, None
            self.tray.setToolTip(APP_NAME)
            self.idle_timer.start()
        else:
            self.idle_timer.stop()
            self.tray.setToolTip(f"{track.title} — {track.artist}"[:120])
            self._poll_shuffle()
        self._apply_state()

    def _on_state(self, state: PlayState) -> None:
        self._raw_state = state
        self._apply_state()

    def _apply_state(self) -> None:
        self._seek_ui = self._wants_ui_seek()
        state = dataclasses.replace(self._raw_state, can_seek=True) if self._seek_ui else self._raw_state
        self.state = state
        for v in self.views:
            v.set_state(state)
        self.hud.set_shuffle(self._shuffle())
        self._sync_stopped()
        self._sync_wallpaper_engine()

    # ------------------------------------------------------------------ Wallpaper Engine
    def _on_wallpaper_applied(self, track: Track) -> None:
        self._wall_track = track
        self._sync_wallpaper_engine()

    def _sync_wallpaper_engine(self, now: bool = False) -> None:
        """While music plays, stop Wallpaper Engine so the cover shows; a few seconds after it
        stops (paused, closed), start Wallpaper Engine again. now=True skips that wait."""
        if self._closing:
            return
        t = time.monotonic()
        music = (self.we_installed and self.cfg["stop_wallpaper_engine"] and self.cfg["wallpaper_enabled"]
                 and self.track is not None and self.state.playing)
        if music:
            self._music_seen = t
            self._music_since = self._music_since or t
            # Wait until this song's cover is the Windows wallpaper (or give up waiting after 4 s),
            # so the switch goes straight from Wallpaper Engine to the right cover.
            ready = self.walls.is_ours() and (self._wall_track == self.track or t - self._music_since > 4)
            if ready and t - self._we_stop_sent > 5:
                exe = wallpaperengine.showing()   # also catches it coming back by itself (e.g. after sleep)
                if exe:
                    self._we_stop_sent = t
                    self.cfg["wallpaper_engine_stopped"] = True
                    self.we.stop(exe)
            return
        self._music_since = 0.0
        if self.cfg["wallpaper_engine_stopped"] and \
                (now or t - self._music_seen >= self.cfg["wallpaper_engine_resume_delay"]):
            self.cfg["wallpaper_engine_stopped"] = False
            self.we.play()

    def _on_artwork(self, art: Artwork) -> None:
        self.art = art
        self.thumb = None
        if art.data:
            try:
                self.thumb = Image.open(io.BytesIO(art.data)).convert("RGB")
            except Exception:
                log.info("player sent an unreadable thumbnail")
        self.card.set_cover(self.thumb)
        self.rerender()

    def _on_cover_upgraded(self, track: Track, img: Image.Image) -> None:
        if track == self.track:
            self.card.set_cover(img)

    def _on_idle(self) -> None:
        if self.track is None and self.cfg["idle_action"] == "restore" and self.cfg["wallpaper_enabled"]:
            self.gen += 1
            self._last_key = None
            self.pool.submit(self._safe, self.walls.restore)

    # ------------------------------------------------------------------ wallpaper jobs
    def rerender(self) -> None:
        if self.art is None or self._closing:
            return
        self.gen += 1
        job = dict(gen=self.gen, track=self.art.track, thumb=self.thumb, digest=self.art.digest,
                   mons=winapi.monitors(), spread=self.cfg["spread"],
                   style=self.cfg["style"], layout=self.cfg["layout"],
                   scrim=self.cfg["controls"] == "desktop", reserve=self._reserve(),
                   shift=self.cfg["cover_shift"] * 0.01,
                   show_text=self.cfg["show_text"] and self.cfg["controls"] != "desktop",
                   hires=self.cfg["hires_art"], wallpaper=self.cfg["wallpaper_enabled"])
        self.pool.submit(self._safe, self._render, job)

    def _nudge(self, step: int) -> None:
        self.cfg["cover_shift"] = max(-30, min(30, self.cfg["cover_shift"] + step)) if step else 0
        self.rerender()

    def _reserve(self) -> int:
        """Physical pixels at the bottom of the main screen taken by the desktop controls."""
        if self.cfg["controls"] != "desktop":
            return 0
        scr = QGuiApplication.primaryScreen()
        geo, dpr = scr.geometry(), scr.devicePixelRatio()
        return max(0, round((geo.bottom() + 1 - self.hud.y()) * dpr))

    def _safe(self, fn, *args) -> None:
        try:
            fn(*args)
        except Exception:
            log.exception("background job failed")

    def _render(self, job: dict) -> None:
        if job["gen"] != self.gen:
            return
        track, thumb = job["track"], job["thumb"]
        cover = None
        if job["hires"]:
            cover = artwork.find_hires(track, thumb, self.country)
            if cover is not None:
                small = cover.copy()
                small.thumbnail((400, 400), Image.Resampling.LANCZOS)
                self.cover_upgraded.emit(track, small)
        cover = cover or thumb
        if cover is None or not job["wallpaper"] or job["gen"] != self.gen:
            return
        subtitle = " · ".join(x for x in (track.artist, track.album) if x)
        key = (job["digest"], cover.size, track.title, subtitle, str(job["mons"]), job["spread"],
               job["style"], job["layout"], job["show_text"], job["scrim"], job["reserve"], job["shift"])
        if key == self._last_key and self.walls.is_ours():
            self.wallpaper_applied.emit(track)
            return
        img = compose_desktop(cover, job["mons"], job["spread"], job["style"], job["layout"],
                              track.title, subtitle, job["show_text"], job["scrim"], job["reserve"],
                              job["shift"])
        if job["gen"] != self.gen:
            return
        self.walls.apply(img)
        self._last_key = key
        self.wallpaper_applied.emit(track)
        log.info("wallpaper set: %s - %s (%s/%s, %dx%d, %d screens)", track.artist, track.title,
                 job["style"], job["spread"], img.width(), img.height(), len(job["mons"]))
