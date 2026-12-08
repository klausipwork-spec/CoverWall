"""Talks to Wallpaper Engine through its command line (wallpaper64.exe -control stop / play).

Wallpaper Engine draws its own window over the Windows wallpaper, which hides the cover. "Pause"
would only freeze its picture on top, so while music plays we *stop* it (its windows go away, the
cover underneath shows and it frees its GPU memory) and send "play" afterwards to bring it back.
"""
from __future__ import annotations

import logging
import os
import subprocess
import winreg
from concurrent.futures import ThreadPoolExecutor

from . import winapi

log = logging.getLogger(__name__)

EXE_NAMES = ("wallpaper64.exe", "wallpaper32.exe")
REG_KEY = r"Software\WallpaperEngine"


def installed() -> bool:
    if winapi.find_process(EXE_NAMES)[0]:
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY) as k:
            return os.path.isfile(str(winreg.QueryValueEx(k, "installPath")[0]))
    except OSError:
        return False


def showing() -> str:
    """wallpaper64.exe's path while Wallpaper Engine has a wallpaper on screen ('' when it's stopped
    or not running). A paused wallpaper still counts: it stays on screen."""
    for pid in winapi.desktop_layer_pids():
        path = winapi.process_path(pid)
        if os.path.basename(path).lower() in EXE_NAMES:
            return path
    return ""


class WallpaperEngine:
    """Commands run one at a time on a worker thread, in the order they were given."""

    def __init__(self) -> None:
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wallpaper-engine")

    def stop(self, exe: str) -> None:
        self.pool.submit(self._run, exe, "stop")

    def play(self) -> None:
        self.pool.submit(self._play)

    def shutdown(self, play: bool) -> None:
        """Finish queued commands; with play=True also bring the wallpapers back before returning."""
        if play:
            self.pool.submit(self._play)
        self.pool.shutdown(wait=True)

    def _play(self) -> None:
        # Only a running copy: started with -control, a closed Wallpaper Engine would open itself.
        pid, exe = winapi.find_process(EXE_NAMES)
        if pid:
            self._run(exe, "play")

    def _run(self, exe: str, command: str) -> None:
        try:
            subprocess.run([exe, "-control", command], timeout=10,
                           creationflags=subprocess.CREATE_NO_WINDOW,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log.info("Wallpaper Engine: %s", command)
        except (OSError, subprocess.SubprocessError):
            log.exception("Wallpaper Engine %s failed", command)
