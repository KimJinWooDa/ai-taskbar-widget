"""Geometry in physical pixels. Do not assume the primary monitor starts at the bar."""

import ctypes
from ctypes import wintypes as wt


class Info(ctypes.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("monitor", wt.RECT),
        ("work", wt.RECT),
        ("flags", wt.DWORD),
        ("name", wt.WCHAR * 32),
    ]


def monitor(x=None, y=None):
    user = ctypes.windll.user32
    if x is None or y is None:
        x, y = 0, 0
    try:
        user.MonitorFromPoint.restype = ctypes.c_void_p
        user.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
        handle = user.MonitorFromPoint(wt.POINT(int(x), int(y)), 2)
        info = Info()
        info.size = ctypes.sizeof(info)
        if handle and user.GetMonitorInfoW(ctypes.c_void_p(handle), ctypes.byref(info)):
            return info
    except (ValueError, TypeError, AttributeError, OSError):
        pass
    info = Info()
    info.monitor = wt.RECT(0, 0, user.GetSystemMetrics(0), user.GetSystemMetrics(1))
    info.work = info.monitor
    return info


def center(user, bounds):
    left, top, right, bottom = bounds or (0, 0, user.GetSystemMetrics(0), user.GetSystemMetrics(1))
    return wt.POINT((left + right) // 2, (top + bottom) // 2)


def taskbar(user, bounds):
    """Choose the shell tray that overlaps the widget's monitor."""
    primary = user.FindWindowW("Shell_TrayWnd", None)
    if not bounds:
        return primary
    left, top, right, bottom = bounds

    def overlaps(hwnd):
        rect = wt.RECT()
        return (
            hwnd
            and user.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect))
            and left <= (rect.left + rect.right) // 2 < right
            and top <= (rect.top + rect.bottom) // 2 < bottom
        )

    if overlaps(primary):
        return primary
    user.FindWindowExW.restype = ctypes.c_void_p
    hwnd = None
    for _ in range(32):
        hwnd = user.FindWindowExW(None, ctypes.c_void_p(hwnd), "Shell_SecondaryTrayWnd", None)
        if not hwnd:
            break
        if overlaps(hwnd):
            return hwnd
    return primary


def clamp(bounds, x, y, width, height):
    return (
        max(bounds.left, min(x, bounds.right - width)),
        max(bounds.top, min(y, bounds.bottom - height)),
    )


def popup(owner, win, width, height):
    x = owner.root.winfo_rootx() + owner._fix_w
    y = owner.root.winfo_rooty()
    r = monitor(x - 1, y).work
    w, h = min(width, r.right - r.left - 12), min(height, r.bottom - r.top - 12)
    left, top = clamp(r, x - w, y - h - 10, w, h)
    win.geometry(f"{w}x{h}+{left}+{top}")
    return w, h
