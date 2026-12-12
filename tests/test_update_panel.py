import importlib.util
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


_ROOT = Path(__file__).resolve().parent.parent
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="widget-test-")
_spec = importlib.util.spec_from_file_location(
    "widget_update_panel", _ROOT / "ClaudeUsageWidget.pyw")
widget = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(widget)


class UpdatePanelClickTests(unittest.TestCase):
    def _bar(self, kind="update"):
        bar = object.__new__(widget.FloatingBar)
        bar.app = types.SimpleNamespace(
            cfg={"bar_locked": True, "bar_visible": True},
            update_info=None, _updating=False,
            notifications=types.SimpleNamespace(mark_all_read=mock.Mock()),
            mark_whats_new_seen=mock.Mock())
        bar.root = types.SimpleNamespace(
            winfo_x=lambda: 100, winfo_y=lambda: 1000, winfo_id=lambda: 42)
        bar._update_mode = mock.Mock(return_value="installed")
        bar._panel_kind_at = lambda x: kind
        bar._toggle_whats_new = mock.Mock()
        bar._toggle_notifications = mock.Mock()
        bar._toggle_details = mock.Mock()
        bar._show = mock.Mock()
        bar._dragged = False
        return bar

    @staticmethod
    def _event():
        return types.SimpleNamespace(x_root=110, y_root=1005)

    def test_locked_update_click_opens_notes(self):
        bar = self._bar()
        self.assertEqual(bar._press(self._event()), "break")
        self.assertEqual(bar._dx, 10)
        self.assertEqual(bar._save_pos(self._event()), "break")
        bar._toggle_whats_new.assert_called_once_with()
        bar._toggle_details.assert_not_called()

    def test_locked_other_panels_remain_click_through(self):
        bar = self._bar("usage")
        bar._dx = 10
        bar._save_pos(self._event())
        bar._hide_click(self._event())
        bar._toggle_details.assert_not_called()
        bar._toggle_notifications.assert_not_called()
        bar._show.assert_not_called()
        self.assertTrue(bar.app.cfg["bar_visible"])
        bar._update_mode.return_value = None
        bar._press(self._event())
        self.assertFalse(hasattr(bar, "_press_xy"))

    def test_unlocked_normal_click_still_opens_details(self):
        bar = self._bar("usage")
        bar.app.cfg["bar_locked"] = False
        bar._dx = 10
        bar._save_pos(self._event())
        bar._toggle_details.assert_called_once_with()

    def test_usage_right_click_posts_to_existing_tray_and_keeps_bar_visible(self):
        from pystray._win32 import win32
        bar = self._bar("usage")
        bar.app.cfg["bar_locked"] = False
        bar.app.icon = types.SimpleNamespace(_hwnd=123, _menu_handle=(456, []))
        with mock.patch.object(win32, "PostMessage", return_value=1) as post:
            self.assertEqual(bar._hide_click(self._event()), "break")
            post.assert_called_once_with(123, win32.WM_NOTIFY, 0, win32.WM_RBUTTONUP)
        bar._show.assert_not_called()
        self.assertTrue(bar.app.cfg["bar_visible"])

    def test_missing_tray_or_failed_message_preserves_access_to_settings(self):
        from pystray._win32 import win32
        bar = self._bar("usage")
        bar.app.cfg["bar_locked"] = False
        bar.dashboard = mock.Mock()
        for icon in (None, types.SimpleNamespace(_hwnd=123, _menu_handle=(456, []))):
            bar.app.icon = icon
            with mock.patch.object(win32, "PostMessage", return_value=0):
                bar._hide_click(self._event())
            bar.dashboard.show.assert_called_with("설정")
        self.assertEqual(bar.dashboard.show.call_count, 2)
        self.assertTrue(bar.app.cfg["bar_visible"])

    def test_alert_and_update_right_click_keep_their_own_actions(self):
        for kind in ("notify", "update"):
            bar = self._bar(kind)
            bar.app.cfg["bar_locked"] = False
            bar._hide_click(self._event())
            if kind == "notify":
                bar.app.notifications.mark_all_read.assert_called_once_with()
                bar.app.mark_whats_new_seen.assert_not_called()
            else:
                bar.app.mark_whats_new_seen.assert_called_once_with("installed")
                bar.app.notifications.mark_all_read.assert_not_called()
            self.assertTrue(bar.app.cfg["bar_visible"])

    def test_locked_bar_keeps_native_click_through_with_only_update_hitbox(self):
        bar = self._bar()
        bar._shown = True
        bar._update_hitbox = mock.Mock()
        user32 = widget.ctypes.windll.user32
        with mock.patch.object(user32, "GetParent", return_value=42), \
                mock.patch.object(user32, "GetWindowLongW", return_value=0), \
                mock.patch.object(user32, "SetLayeredWindowAttributes"), \
                mock.patch.object(user32, "SetWindowLongW") as set_style:
            for mode in ("installed", "available", None):
                bar._update_mode.return_value = mode
                bar._apply_lock()
                self.assertEqual(set_style.call_args.args[2] & 0x80020, 0x80020)
                bar._update_hitbox.assert_called_with(mode is not None)


if __name__ == "__main__":
    unittest.main()
