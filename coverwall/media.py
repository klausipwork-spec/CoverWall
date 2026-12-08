"""Reads Windows' "now playing" sessions (System Media Transport Controls) on a background thread.

Apple Music for Windows, iTunes, Spotify, browsers etc. all publish their track, cover art and
transport buttons through this API, so we never need to talk to Apple Music directly.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)

PLAYING = 4
PAUSED = 5


@dataclass(frozen=True)
class Track:
    app_id: str
    title: str
    artist: str
    album: str

    @property
    def key(self) -> tuple:
        return (self.app_id, self.title, self.artist, self.album)


@dataclass
class PlayState:
    status: int = 0                 # 4 playing, 5 paused, other = stopped/closed
    position: float = 0.0           # seconds, as of `stamp`
    duration: float = 0.0
    stamp: float = 0.0              # wall-clock time `position` refers to
    can_prev: bool = False
    can_next: bool = False
    can_toggle: bool = False
    can_seek: bool = False
    can_shuffle: bool = False       # the player accepts shuffle through Windows (Apple Music doesn't)
    shuffle: bool | None = None

    @property
    def playing(self) -> bool:
        return self.status == PLAYING

    def position_now(self) -> float:
        pos = self.position + (time.time() - self.stamp if self.playing else 0.0)
        if self.duration > 0:
            pos = min(pos, self.duration)
        return max(0.0, pos)


@dataclass
class Artwork:
    track: Track
    data: bytes | None       # encoded image straight from the player (often small)
    digest: str


def split_artist_album(artist: str, album: str) -> tuple[str, str]:
    """Apple Music for Windows reports 'Artist — Album' in the artist field and leaves album empty."""
    if not album:
        for sep in (" — ", " – "):
            if sep in artist:
                a, b = artist.split(sep, 1)
                return a.strip(), b.strip()
    return artist.strip(), album.strip()


def is_apple(app_id: str) -> bool:
    s = app_id.lower()
    return "applemusic" in s or "itunes" in s


class MediaWorker(QObject):
    track_changed = Signal(object)     # Track | None
    state_changed = Signal(object)     # PlayState
    artwork_ready = Signal(object)     # Artwork

    def __init__(self, source: str = "apple") -> None:
        super().__init__()
        self.source = source
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._session = None
        self._track: Track | None = None
        self._art_task: asyncio.Task | None = None
        self._last_art: Artwork | None = None
        self._running = True
        self._thread = threading.Thread(target=self._thread_main, name="media", daemon=True)

    # ------------------------------------------------------------ public (any thread)
    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self.poke()

    def set_source(self, source: str) -> None:
        self.source = source
        self.poke()

    def has_session(self) -> bool:
        return self._session is not None

    def current_app_id(self) -> str | None:
        return self._track.app_id if self._track else None

    def play_pause(self) -> None:
        self._submit(lambda s: s.try_toggle_play_pause_async())

    def next(self) -> None:
        self._submit(lambda s: s.try_skip_next_async())

    def previous(self) -> None:
        self._submit(lambda s: s.try_skip_previous_async())

    def seek(self, seconds: float) -> None:
        ticks = int(max(0.0, seconds) * 10_000_000)
        self._submit(lambda s: s.try_change_playback_position_async(ticks))

    def set_shuffle(self, on: bool) -> None:
        self._submit(lambda s: s.try_change_shuffle_active_async(on))

    def refetch_artwork(self) -> None:
        """Ask for the current cover again (used after a settings change)."""
        if self._loop:
            self._loop.call_soon_threadsafe(self._restart_art, 0.0)

    def poke(self) -> None:
        if self._loop and self._wake:
            self._loop.call_soon_threadsafe(self._wake.set)

    # ------------------------------------------------------------ thread
    def _submit(self, op) -> None:
        if not self._loop:
            return

        async def run():
            s = self._session
            if s is None:
                return
            try:
                await op(s)
            except Exception:
                log.exception("media command failed")
            await asyncio.sleep(0.15)
            self._wake.set()

        asyncio.run_coroutine_threadsafe(run(), self._loop)

    def _thread_main(self) -> None:
        try:
            from winrt.runtime import init_apartment, MTA
            try:
                init_apartment(MTA)
            except Exception:
                pass
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
        except Exception:
            log.exception("media thread could not start")
            return
        while self._running:
            try:
                self._loop.run_until_complete(self._main())
            except Exception:
                log.exception("media loop crashed, restarting in 5 s")
                time.sleep(5)

    async def _main(self) -> None:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager)
        self._wake = asyncio.Event()
        manager = await Manager.request_async()
        last_state = None
        while self._running:
            try:
                state = await self._tick(manager)
                if state != last_state:
                    self.state_changed.emit(state)
                    last_state = state
            except Exception:
                log.exception("media poll failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=0.75)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    def _pick(self, manager):
        sessions = list(manager.get_sessions())
        if self.source == "apple":
            sessions = [s for s in sessions if is_apple(s.source_app_user_model_id or "")]
        if not sessions:
            return None
        current = manager.get_current_session()
        if current is not None:
            for s in sessions:
                if s.source_app_user_model_id == current.source_app_user_model_id:
                    return s
        for s in sessions:
            info = s.get_playback_info()
            if info and info.playback_status == PLAYING:
                return s
        return sessions[0]

    async def _tick(self, manager) -> PlayState:
        session = self._pick(manager)
        self._session = session
        if session is None:
            self._set_track(None)
            return PlayState()

        props = await session.try_get_media_properties_async()
        artist, album = split_artist_album(props.artist or "", props.album_title or "")
        track = Track(session.source_app_user_model_id or "", (props.title or "").strip(), artist, album)
        idle = (not track.title and not track.artist) or \
            (not track.artist and (is_apple(track.app_id) or track.title.casefold() == "not playing"))
        if idle:      # Apple Music publishes a placeholder "Not Playing" entry when idle
            self._set_track(None)
        else:
            self._set_track(track)

        info = session.get_playback_info()
        tl = session.get_timeline_properties()
        state = PlayState(status=int(info.playback_status) if info else 0)
        if info and info.controls:
            c = info.controls
            state.can_prev = bool(c.is_previous_enabled)
            state.can_next = bool(c.is_next_enabled)
            state.can_toggle = bool(c.is_play_pause_toggle_enabled or c.is_play_enabled or c.is_pause_enabled)
            state.can_seek = bool(c.is_playback_position_enabled)
            state.can_shuffle = bool(c.is_shuffle_enabled)
            if info.is_shuffle_active is not None:
                state.shuffle = bool(info.is_shuffle_active)
        if tl:
            start = tl.start_time.total_seconds()
            state.duration = max(0.0, tl.end_time.total_seconds() - start)
            state.position = max(0.0, tl.position.total_seconds() - start)
            try:
                state.stamp = tl.last_updated_time.timestamp()
            except (OSError, OverflowError, ValueError, AttributeError):
                state.stamp = time.time()
            if state.stamp <= 0 or state.stamp > time.time() + 5:
                state.stamp = time.time()
        return state

    def _set_track(self, track: Track | None) -> None:
        if track == self._track:
            return
        old = self._track
        self._track = track
        self.track_changed.emit(track)
        if track is None:
            if self._art_task:
                self._art_task.cancel()
            return
        same_album = old is not None and (old.artist, old.album) == (track.artist, track.album) and track.album
        self._restart_art(0.2 if same_album else 0.6)

    def _restart_art(self, delay: float) -> None:
        if self._art_task:
            self._art_task.cancel()
        if self._track is not None:
            self._art_task = asyncio.ensure_future(self._fetch_art(self._track, delay))

    async def _fetch_art(self, track: Track, delay: float) -> None:
        """Read the cover once the player has had a moment to publish the new thumbnail."""
        from winrt.windows.storage.streams import Buffer, InputStreamOptions
        await asyncio.sleep(delay)
        prev = self._last_art
        same_album = prev is not None and (prev.track == track or bool(track.album) and
                                           (prev.track.artist, prev.track.album) == (track.artist, track.album))
        data, digest = None, ""
        for attempt in range(5):
            session = self._session
            if session is None or self._track != track:
                return
            try:
                props = await session.try_get_media_properties_async()
                if props.thumbnail is not None:
                    stream = await props.thumbnail.open_read_async()
                    size = int(stream.size)
                    if size > 0:
                        buf = Buffer(size)
                        await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
                        data = bytes(buf)
                        digest = hashlib.sha1(data).hexdigest()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("reading thumbnail failed")
            # A thumbnail identical to the previous track's (different album) is probably stale.
            stale = data is not None and prev is not None and digest == prev.digest and not same_album
            if data and not stale:
                break
            await asyncio.sleep(0.7)
        if self._track != track:
            return
        art = Artwork(track, data, digest)
        self._last_art = art
        self.artwork_ready.emit(art)
