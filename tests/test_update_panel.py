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

    def test_only_update_presence_disables_native_click_through(self):
        bar = self._bar()
        user32 = widget.ctypes.windll.user32
        with mock.patch.object(user32, "GetParent", return_value=42), \
                mock.patch.object(user32, "GetWindowLongW", return_value=0x20), \
                mock.patch.object(user32, "SetWindowLongW") as set_style:
            bar._apply_lock()
        style = set_style.call_args.args[2]
        self.assertEqual(style & 0x20, 0)
        with mock.patch.object(user32, "GetParent", return_value=42), \
                mock.patch.object(user32, "GetWindowLongW", return_value=0), \
                mock.patch.object(user32, "SetWindowLongW") as set_style:
            bar._update_mode.return_value = None
            bar._apply_lock()
        style = set_style.call_args.args[2]
        self.assertEqual(style & 0x20, 0x20)


if __name__ == "__main__":
    unittest.main()
