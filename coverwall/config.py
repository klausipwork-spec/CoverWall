"""Settings and file locations."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

APP_NAME = "CoverWall"

CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME
ART_CACHE_DIR = DATA_DIR / "art"
WALLPAPER_DIR = DATA_DIR / "wallpapers"
LOG_FILE = DATA_DIR / "coverwall.log"
CONFIG_FILE = CONFIG_DIR / "config.json"

APPLE_MUSIC_AUMID = "AppleInc.AppleMusicWin_nzyj5cx40ttqa!App"

CONFIG_VERSION = 3

DEFAULTS: dict = {
    "config_version": CONFIG_VERSION,
    # wallpaper
    "wallpaper_enabled": True,
    "style": "blur",            # blur | solid | fill
    "spread": "main",           # main | each | span   (multiple monitors)
    "layout": "center",         # center | left
    "cover_shift": 0,           # nudge the square cover: steps of 1% of screen height, negative = up
    "show_text": True,
    "hires_art": True,          # look up full-size artwork on Apple's public iTunes Search API
    "store_country": "",        # "" = take it from the Windows region setting
    "idle_action": "keep",      # keep | restore   (when the player is closed)
    "restore_on_exit": True,
    # Wallpaper Engine draws over the Windows wallpaper: stop it while music plays, start it after
    "stop_wallpaper_engine": True,
    "wallpaper_engine_resume_delay": 5,   # seconds of no music before it comes back
    # controls
    "source": "apple",          # apple | any
    "controls": "desktop",      # desktop (drawn on the desktop) | card (mini player) | hidden
    "controls_align": "center", # left | center | right
    "hide_controls_when_stopped": True,   # hide them once music has been stopped/paused this long:
    "controls_hide_delay": 5,             # seconds (same as Wallpaper Engine's comeback by default)
    "player_visible": True,     # (v1 setting, kept for migration)
    "player_mode": "desktop",   # mini player card: desktop | normal | top
    "player_pos": None,         # [x, y] in logical pixels
    # bookkeeping: the user's own wallpaper, captured before we first replace it
    "original_wallpaper": None,  # {"path", "style", "tile", "backup"}
    "wallpaper_engine_stopped": False,  # we stopped it and still owe it a "play" (survives a crash)
}

log = logging.getLogger(__name__)


class Config:
    def __init__(self) -> None:
        self._data = dict(DEFAULTS)
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                self._data.update({k: v for k, v in stored.items() if k in DEFAULTS})
                if "config_version" not in stored:
                    self._data["config_version"] = 1
        except FileNotFoundError:
            pass
        except Exception:
            log.exception("could not read %s, using defaults", CONFIG_FILE)
        if self._data.get("config_version", 1) < 2:
            # v2: the desktop itself is the player - full-screen cover + controls on the desktop
            self._data["style"] = "fill"
            self._data["controls"] = "desktop" if self._data.get("player_visible", True) else "hidden"
        if self._data.get("config_version", 1) < 3:
            # v3: square cover on the main screen, frosted blur of its colours everywhere else
            self._data["style"] = "blur"
            self._data["spread"] = "main"
            self._data["config_version"] = CONFIG_VERSION
            try:
                self.save()
            except OSError:
                log.exception("could not save migrated settings")

    def __getitem__(self, key: str):
        return self._data[key]

    def __setitem__(self, key: str, value) -> None:
        if self._data.get(key) != value:
            self._data[key] = value
            self.save()

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, CONFIG_FILE)


def ensure_dirs() -> None:
    for d in (CONFIG_DIR, DATA_DIR, ART_CACHE_DIR, WALLPAPER_DIR):
        d.mkdir(parents=True, exist_ok=True)
