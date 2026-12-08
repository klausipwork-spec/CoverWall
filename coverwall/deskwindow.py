"""A frameless, see-through window that can live on the desktop layer (behind every app window)."""
from __future__ import annotations

from ctypes import wintypes

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QWidget

from . import winapi


class DesktopWindow(QWidget):
    def __init__(self) -> None:
        super().__init__(None)
        self.mode = "desktop"
        self._raised = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("CoverWall")
        self._desk_timer = QTimer(self, interval=400, timeout=self._check_desktop)

    def set_mode(self, mode: str) -> None:
        """desktop = sits on the wallpaper behind windows; normal; top = always on top."""
        self.mode = mode
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool |
                 Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.NoDropShadowWindowHint)
        if mode == "top":
            flags |= Qt.WindowType.WindowStaysOnTopHint
        visible = self.isVisible()
        self.setWindowFlags(flags)
        self._raised = False
        if visible:
            self.show()
        if mode == "desktop":
            self._desk_timer.start()
            if visible:
                winapi.set_z(int(self.winId()), winapi.HWND_BOTTOM)
        else:
            self._desk_timer.stop()

    def showEvent(self, e):
        super().showEvent(e)
        if self.mode == "desktop":
            winapi.set_z(int(self.winId()), winapi.HWND_BOTTOM)

    def _check_desktop(self) -> None:
        """While the desktop itself has focus (Win+D, clicking the wallpaper) come forward;
        as soon as any app is focused again, drop back behind everything."""
        if not self.isVisible():
            return
        on_desk = winapi.desktop_is_foreground()
        hwnd = int(self.winId())
        if on_desk and not self._raised:
            self._raised = True
            winapi.set_z(hwnd, winapi.HWND_TOPMOST)
        elif not on_desk and self._raised:
            self._raised = False
            winapi.set_z(hwnd, winapi.HWND_NOTOPMOST)
            winapi.set_z(hwnd, winapi.HWND_BOTTOM)

    def nativeEvent(self, event_type, message):
        if self.mode == "desktop" and not self._raised:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == winapi.WM_WINDOWPOSCHANGING and msg.lParam:
                wp = winapi.WINDOWPOS.from_address(msg.lParam)
                wp.hwndInsertAfter = winapi.HWND_BOTTOM
                wp.flags &= ~winapi.SWP_NOZORDER
        return False, 0
