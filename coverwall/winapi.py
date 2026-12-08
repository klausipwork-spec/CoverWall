"""Small Win32 helpers (ctypes / winreg only)."""
from __future__ import annotations

import ctypes
import os
import winreg
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

SPI_GETDESKWALLPAPER = 0x0073
SPI_SETDESKWALLPAPER = 0x0014
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDWININICHANGE = 0x02

user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
user32.SystemParametersInfoW.restype = wintypes.BOOL

DESKTOP_KEY = r"Control Panel\Desktop"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

# Windows "Fill" = 10, "Fit" = 6, "Stretch" = 2, "Tile" = 0 + TileWallpaper 1, "Center" = 0, "Span" = 22
STYLE_FILL = "10"
STYLE_SPAN = "22"     # one image across the whole virtual desktop: lets us draw each monitor ourselves


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                      ctypes.POINTER(RECT), wintypes.LPARAM)
user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, _MONITORENUMPROC, wintypes.LPARAM]
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]


def monitors() -> list[dict]:
    """Every monitor in physical pixels (Qt has already made the process per-monitor DPI aware).
    Each item: x, y, w, h (whole monitor), work (x, y, w, h without taskbar), primary."""
    out: list[dict] = []

    def cb(hmon, hdc, rect, lparam):
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r, wk = mi.rcMonitor, mi.rcWork
            out.append({"x": r.left, "y": r.top, "w": r.right - r.left, "h": r.bottom - r.top,
                        "work": (wk.left, wk.top, wk.right - wk.left, wk.bottom - wk.top),
                        "primary": bool(mi.dwFlags & 1)})
        return True

    user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(cb), 0)
    return out or [{"x": 0, "y": 0, "w": 1920, "h": 1080, "work": (0, 0, 1920, 1040), "primary": True}]


# ---------------------------------------------------------------- wallpaper

def get_wallpaper() -> str:
    buf = ctypes.create_unicode_buffer(1024)
    if not user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, len(buf), buf, 0):
        return ""
    return buf.value


def get_wallpaper_style() -> tuple[str, str]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, DESKTOP_KEY) as k:
            style = str(winreg.QueryValueEx(k, "WallpaperStyle")[0])
            tile = str(winreg.QueryValueEx(k, "TileWallpaper")[0])
            return style, tile
    except OSError:
        return STYLE_FILL, "0"


def set_wallpaper(path: str, style: str = STYLE_FILL, tile: str = "0") -> None:
    """Set the desktop picture for every monitor. path="" removes the picture (solid colour)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, DESKTOP_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "WallpaperStyle", 0, winreg.REG_SZ, str(style))
            winreg.SetValueEx(k, "TileWallpaper", 0, winreg.REG_SZ, str(tile))
    except OSError:
        pass
    buf = ctypes.create_unicode_buffer(path)
    if not user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, buf,
                                        SPIF_UPDATEINIFILE | SPIF_SENDWININICHANGE):
        raise ctypes.WinError(ctypes.get_last_error())


# ---------------------------------------------------------------- region / startup

def region_code() -> str:
    """Two-letter region from Windows settings (e.g. 'HK'), '' if unknown."""
    try:
        fn = kernel32.GetUserDefaultGeoName
        fn.argtypes = [wintypes.LPWSTR, ctypes.c_int]
        fn.restype = ctypes.c_int
        buf = ctypes.create_unicode_buffer(16)
        if fn(buf, len(buf)) > 0 and len(buf.value) == 2 and buf.value.isalpha():
            return buf.value.upper()
    except (AttributeError, OSError):
        pass
    return ""


def get_run_at_startup(name: str) -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return str(winreg.QueryValueEx(k, name)[0])
    except OSError:
        return None


def set_run_at_startup(name: str, command: str | None) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if command:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass


kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def process_path(pid: int) -> str:
    """Full path of a process' executable ('' if it has exited or can't be read)."""
    h = kernel32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def process_exe(pid: int) -> str:
    """File name of a process' executable, e.g. 'AppleMusic.exe' ('' if unknown)."""
    return os.path.basename(process_path(pid))


kernel32.K32EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD)]


def find_process(names: tuple[str, ...]) -> tuple[int, str]:
    """(pid, full exe path) of a running process whose file name is one of `names` (lower case)."""
    arr = (wintypes.DWORD * 4096)()
    used = wintypes.DWORD()
    if not kernel32.K32EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(used)):
        return 0, ""
    for pid in arr[:used.value // ctypes.sizeof(wintypes.DWORD)]:
        if pid:
            path = process_path(pid)
            if path and os.path.basename(path).lower() in names:
                return pid, path
    return 0, ""


def open_app(aumid: str) -> None:
    os.startfile("shell:AppsFolder\\" + aumid)


# ---------------------------------------------------------------- window z-order

HWND_TOP = 0
HWND_BOTTOM = 1
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
WM_WINDOWPOSCHANGING = 0x0046

user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]


class WINDOWPOS(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("hwndInsertAfter", wintypes.HWND),
                ("x", ctypes.c_int), ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int),
                ("flags", wintypes.UINT)]


def set_z(hwnd: int, after: int) -> None:
    user32.SetWindowPos(hwnd, after, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
user32.EnumChildWindows.argtypes = [wintypes.HWND, _WNDENUMPROC, wintypes.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, len(buf))
    return buf.value


def desktop_layer_pids() -> set[int]:
    """Processes that own a visible window inside the desktop layer (Progman / WorkerW), i.e. the
    windows live-wallpaper apps draw in, between the wallpaper and the desktop icons."""
    hosts: list = []
    pids: set[int] = set()

    def top(hwnd, _):
        if _class_name(hwnd) in ("Progman", "WorkerW"):
            hosts.append(hwnd)
        return True

    def child(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pids.add(pid.value)
        return True

    user32.EnumWindows(_WNDENUMPROC(top), 0)
    cb = _WNDENUMPROC(child)
    for h in hosts:
        user32.EnumChildWindows(h, cb, 0)
    return pids


def desktop_is_foreground() -> bool:
    """True when the user is looking at the desktop itself (clicked it, or pressed Win+D)."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return True
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, len(buf))
    return buf.value in ("WorkerW", "Progman")
