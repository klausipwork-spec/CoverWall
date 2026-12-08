"""Shuffle and seeking for Apple Music.

Apple Music for Windows doesn't publish shuffle to Windows' media controls, and it says it can't
seek (a seek sent through them is "accepted" and then ignored). So we work its own window through
UI Automation instead: the Shuffle toggle ("ShuffleButton") and the progress bar ("LCDScrubber",
a slider whose value is the position in seconds). Both are found by automation id, which doesn't
change with the display language, and both work while the window is in the background.
"""
from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor

from . import winapi

log = logging.getLogger(__name__)

WINDOW_CLASS = "WinUIDesktopWin32WindowClass"
EXE = "applemusic.exe"
SHUFFLE_ID = "ShuffleButton"
SCRUBBER_ID = "LCDScrubber"


class AppleMusicUI:
    def __init__(self) -> None:
        # UI Automation is COM: keep every call on one thread that owns its own COM setup
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="uia")
        self._auto = None
        self._init = None
        self._ctl: dict[str, object] = {}       # automation id -> control, found once
        self._logged: set[str] = set()
        self.seekable = False                   # Apple Music's progress bar was there last time we looked

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def shuffle_state(self) -> Future:
        """Future -> True / False, or None when Apple Music (or its button) isn't there.
        Also refreshes `seekable`."""
        return self._pool.submit(self._safe, self._read)

    def toggle_shuffle(self) -> Future:
        return self._pool.submit(self._safe, self._toggle)

    def seek(self, seconds: float, duration: float) -> Future:
        """Future -> True when Apple Music's progress bar was moved."""
        return self._pool.submit(self._safe, self._seek, seconds, duration)

    # ---------------------------------------------------------------- uia thread
    def _safe(self, fn, *args):
        try:
            if self._auto is None:
                import uiautomation as auto
                self._auto = auto
                self._init = auto.UIAutomationInitializerInThread()
            return fn(*args)
        except Exception:
            log.exception("Apple Music UI automation failed")
            self._ctl.clear()
            return None

    def _find(self, aid: str):
        auto = self._auto
        from uiautomation.uiautomation import _AutomationClient
        uia = _AutomationClient.instance().IUIAutomation
        cond = uia.CreatePropertyCondition(auto.PropertyId.AutomationIdProperty, aid)
        for win in auto.GetRootControl().GetChildren():
            if win.ClassName == WINDOW_CLASS and winapi.process_exe(win.ProcessId).lower() == EXE:
                # native search (FindFirst) takes milliseconds; walking the tree in Python takes seconds
                el = win.Element.FindFirst(4, cond)            # 4 = TreeScope_Descendants
                if el:
                    if aid not in self._logged:
                        log.info("found Apple Music's %s", aid)
                        self._logged.add(aid)
                    return auto.Control.CreateControlFromElement(el)
        return None

    def _pattern(self, aid: str, get, probe):
        """The control's pattern; finds the control again if Apple Music was restarted."""
        for attempt in (0, 1):
            ctl = self._ctl.get(aid)
            if ctl is None:
                ctl = self._find(aid)
                if ctl is None:
                    return None
                self._ctl[aid] = ctl
            try:
                pattern = get(ctl)
                probe(pattern)                    # fails if the control has gone away
                return pattern
            except Exception:
                self._ctl.pop(aid, None)
        return None

    def _toggle_pattern(self):
        return self._pattern(SHUFFLE_ID, lambda c: c.GetTogglePattern(), lambda p: p.ToggleState)

    def _scrubber(self):
        p = self._pattern(SCRUBBER_ID, lambda c: c.GetRangeValuePattern(), lambda p: p.Maximum)
        try:
            self.seekable = p is not None and not p.IsReadOnly and p.Maximum > p.Minimum
        except Exception:
            self.seekable = False
        return p if self.seekable else None

    def _read(self) -> bool | None:
        self._scrubber()
        pattern = self._toggle_pattern()
        return None if pattern is None else pattern.ToggleState == 1

    def _toggle(self) -> bool | None:
        pattern = self._toggle_pattern()
        if pattern is None:
            return None
        pattern.Toggle()
        return pattern.ToggleState == 1

    def _seek(self, seconds: float, duration: float) -> bool:
        p = self._scrubber()
        if p is None:
            return False
        lo, hi = p.Minimum, p.Maximum
        # the bar runs 0..song length in seconds; go by fraction in case that ever changes
        frac = max(0.0, min(1.0, seconds / duration)) if duration > 0 else 0.0
        p.SetValue(lo + frac * (hi - lo))
        return True
