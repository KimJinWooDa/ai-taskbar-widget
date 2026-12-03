"""전체화면 판정 — 클릭 통과 오버레이는 전체화면 앱이 아니다 (화면 없이)."""
import importlib.util
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
# 위젯 모듈은 불러오는 순간 %APPDATA%에 로그를 연다 — 임시 폴더로 돌린다
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="widget-test-")
_spec = importlib.util.spec_from_file_location(
    "widget_main", _ROOT / "ClaudeUsageWidget.pyw")
widget = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(widget)

SCREEN = (0, 0, 2560, 1440)
MAXIMIZED = (-8, -8, 2568, 1400)    # 최대화 창 — 작업표시줄 높이만큼 모자란다
TOPMOST, TRANSPARENT, LAYERED, NOACTIVATE = 0x8, 0x20, 0x80000, 0x8000000
CLICK_THROUGH = TRANSPARENT | LAYERED


def _win(hwnd, cls, exe, rect, ex=0):
    return types.SimpleNamespace(hwnd=hwnd, cls=cls, exe=exe, rect=rect, ex=ex)


def _tray(topmost):
    return _win(1, "Shell_TrayWnd", "explorer.exe", (0, 1392, 2560, 1440),
                0x80 | (TOPMOST if topmost else 0))


# 2026-12-03 실측한 Claude 데스크톱 앱의 투명 창 — 화면 전체, 클릭 통과
OVERLAY = _win(2, "Chrome_WidgetWin_1", "claude.exe", SCREEN,
               TOPMOST | TRANSPARENT | LAYERED | NOACTIVATE)
APP = _win(3, "Chrome_WidgetWin_1", "claude.exe", MAXIMIZED, 0x100)
GAME = _win(4, "UnityWndClass", "game.exe", SCREEN)
VIDEO = _win(5, "Chrome_WidgetWin_1", "chrome.exe", SCREEN)
DESKTOP = _win(6, "Progman", "explorer.exe", SCREEN)


def _handle(h):
    return h.value if isinstance(h, widget.ctypes.c_void_p) else h


def _desktop(windows, foreground, hit_through=True):
    """가짜 화면 — 창 목록(위에서 아래 순)과 전면 창으로 user32 응답을 꾸민다.

    hit_through가 참이면 실제 Windows처럼 WindowFromPoint가 클릭 통과 창을
    건너뛰고 그 밑의 창을 돌려준다.
    """
    by = {w.hwnd: w for w in windows}

    def rect(hwnd, ref):
        r = ref._obj
        r.left, r.top, r.right, r.bottom = by[_handle(hwnd)].rect
        return 1

    def class_name(hwnd, buf, size):
        buf.value = by[_handle(hwnd)].cls
        return len(buf.value)

    def hit(pt):
        for w in windows:
            left, top, right, bottom = w.rect
            if not (left <= pt.x < right and top <= pt.y < bottom):
                continue
            if hit_through and w.ex & CLICK_THROUGH == CLICK_THROUGH:
                continue
            return w.hwnd
        return None

    user32 = types.SimpleNamespace(
        GetForegroundWindow=lambda: foreground.hwnd,
        GetAncestor=lambda hwnd, flag: _handle(hwnd),
        GetClassNameW=class_name,
        GetWindowRect=rect,
        GetWindowLongW=lambda hwnd, index: by[_handle(hwnd)].ex,
        FindWindowW=lambda cls, title: 1,
        GetSystemMetrics=lambda i: SCREEN[2 + i],
        WindowFromPoint=hit)
    stack = mock.patch.multiple(
        widget, _last_snip_at=0.0,
        _window_exe=lambda hwnd: by[_handle(hwnd)].exe if hwnd else "")
    return _Patches(stack,
                    mock.patch.object(widget.ctypes.windll, "user32", user32))


class _Patches:
    def __init__(self, *patches):
        self._patches = patches

    def __enter__(self):
        for p in self._patches:
            p.start()

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()


class ClickThroughOverlayTests(unittest.TestCase):
    """투명 오버레이가 전면이어도 바는 남는다 — 작업표시줄이 그대로 보인다."""

    def test_overlay_over_a_normal_window_does_not_hide(self):
        # Windows는 이 오버레이를 전체화면 앱으로 보고 작업표시줄 topmost를 뗀다
        with _desktop([OVERLAY, APP, _tray(False), DESKTOP], OVERLAY):
            self.assertFalse(widget._fullscreen_foreground())
            self.assertFalse(widget._fullscreen_now())

    def test_overlay_over_the_desktop_does_not_hide(self):
        # 밑에 깔린 바탕화면도 화면을 다 덮지만 셸 창이라 전체화면이 아니다
        with _desktop([OVERLAY, _tray(False), DESKTOP], OVERLAY):
            self.assertFalse(widget._fullscreen_now())

    def test_overlay_that_takes_the_hit_test_does_not_hide(self):
        # 창 찾기가 오버레이 자신을 돌려줘도 전체화면으로 치지 않는다
        with _desktop([OVERLAY, APP, _tray(False), DESKTOP], OVERLAY,
                      hit_through=False):
            self.assertFalse(widget._fullscreen_now())

    def test_overlay_over_a_fullscreen_game_still_hides(self):
        with _desktop([OVERLAY, GAME, _tray(False), DESKTOP], OVERLAY):
            self.assertTrue(widget._fullscreen_foreground())
            self.assertTrue(widget._fullscreen_now())


class FullscreenTests(unittest.TestCase):
    """진짜 전체화면에서는 지금처럼 숨는다."""

    def test_fullscreen_game_hides(self):
        with _desktop([GAME, _tray(False), DESKTOP], GAME):
            self.assertTrue(widget._fullscreen_now())

    def test_fullscreen_video_hides_before_the_topmost_bit_drops(self):
        # 작업표시줄 topmost는 몇 초 늦게 내려간다 — 전면 창만으로 숨는다
        with _desktop([VIDEO, _tray(True), DESKTOP], VIDEO):
            self.assertTrue(widget._fullscreen_now())

    def test_maximized_window_does_not_hide(self):
        with _desktop([APP, _tray(True), DESKTOP], APP):
            self.assertFalse(widget._fullscreen_now())


if __name__ == "__main__":
    unittest.main()
