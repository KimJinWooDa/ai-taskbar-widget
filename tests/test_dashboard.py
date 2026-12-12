"""Interaction and navigation regressions without a visible desktop or real accounts."""

import ctypes
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import dashboard
import notifications
import window_layout


class UsageListTests(unittest.TestCase):
    readings = [
        ("claude", "A", 91, 800, 90, "api"),
        ("codex", "B", 100, 100, 88, "cache"),
        ("codex", "C", 89, 350, 60, "api"),
        ("kimi", "D", 90, None, 65, "api"),
        ("copilot", "E", 112, 580, 80, "api"),
    ]

    def names(self, service="", sort=0, urgent=False, order=()):
        rows = dashboard.usage_rows(self.readings, order, service, sort, urgent, 100)
        return "".join(row[1] for row in rows)

    def test_default_respects_provider_order_without_rewriting_readings(self):
        self.assertEqual(self.names(order=("codex", "kimi")), "BCDAE")
        self.assertEqual(self.names(), "ABCDE")
        self.assertEqual(self.names(service="codex"), "BC")

    def test_high_usage_skips_expired_and_includes_boundary_and_overage(self):
        self.assertEqual(self.names(sort=1), "EADCB")
        self.assertEqual(self.names(sort=1, urgent=True), "EAD")
        self.assertEqual(self.names(service="codex", urgent=True), "")

    def test_next_reset_orders_missing_and_expired_dates_last(self):
        self.assertEqual(self.names(sort=2), "CEABD")
        self.assertEqual(self.names(sort=2, urgent=True), "EAD")

    def test_copy_keeps_each_limit_in_one_cell_and_neutralizes_formulas(self):
        self.assertEqual(
            dashboard.table_text([("Service", "Limit"), ("Codex", " =1\n2\t3")]),
            "Service\tLimit\nCodex\t' =1 2 3",
        )


class PopupTests(unittest.TestCase):
    def setUp(self):
        self.bar = SimpleNamespace(root=mock.Mock(), _px=int, _fix_w=300)
        self.bar.root.winfo_rootx.return_value = 700
        self.bar.root.winfo_rooty.return_value = 800
        self.win = mock.Mock()
        self.monitor = SimpleNamespace(name="screen-1", work=ctypes.wintypes.RECT(0, 0, 1280, 840))
        self.saved = dict(monitor="screen-1", left=100, top=50, width=900, height=600)

    def test_saved_geometry_restored_on_same_display(self):
        with mock.patch.object(window_layout, "monitor", return_value=self.monitor):
            window_layout.position_dashboard(self.bar, self.win, self.saved)
        self.win.geometry.assert_called_once_with("900x600+100+50")

    def test_disconnected_display_and_corrupt_geometry_use_default_anchor(self):
        with mock.patch.object(window_layout, "monitor", return_value=self.monitor):
            for saved in (
                None,
                [],
                {},
                dict(self.saved, monitor="missing"),
                dict(self.saved, width="bad"),
                dict(self.saved, left=10**20),
                dict(self.saved, height=-1),
            ):
                window_layout.position_dashboard(self.bar, self.win, saved)
                self.win.geometry.assert_called_with("710x518+290+272")

    def test_smaller_and_left_monitors_clamp_size_and_title(self):
        bounds = ctypes.wintypes.RECT(-1024, -60, 0, 700)
        self.assertEqual(
            window_layout.fit_dashboard(bounds, -1600, -300, 2000, 1800, int),
            (-1024, -60, 1012, 748),
        )
        self.assertEqual(
            window_layout.fit_dashboard(bounds, 100, 800, 200, 200, int), (-600, 330, 600, 370)
        )


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.app = mock.Mock()
        self.app.cfg = {}
        self.d = dashboard.Dashboard(SimpleNamespace(app=self.app, _px=int))
        self.d.win = mock.Mock()
        self.d.tree = mock.Mock()
        self.d.desc = mock.Mock()

    def test_usage_toggle_requires_a_real_change_and_successful_write(self):
        self.d.cfg["usage_remaining"] = False
        with mock.patch.object(self.d, "render_usage") as draw:
            self.d.change_mode(False)
            self.app.change_settings.assert_not_called()
            with mock.patch.object(self.d, "commit", return_value=False):
                self.d.change_mode(True)
            draw.assert_not_called()
            self.d.change_mode(True)
            self.app.change_settings.assert_called_once_with({"usage_remaining": True})
            draw.assert_called_once_with()

    def test_busy_clipboard_never_reports_success(self):
        self.d.win.clipboard_clear.side_effect = dashboard.tk.TclError()
        self.d.usage_table = [("header",), ("value",)]
        with mock.patch.object(dashboard.messagebox, "showerror") as error:
            self.d.copy_usage()
            error.assert_called_once()
        self.d.win.clipboard_append.assert_not_called()

    def test_empty_table_does_not_replace_the_clipboard(self):
        self.d.usage_table = [("header",)]
        self.d.copy_usage()
        self.d.win.clipboard_clear.assert_not_called()

    def test_settings_page_keys_leave_entry_navigation_alone(self):
        self.d.scroller = mock.Mock()
        event = SimpleNamespace(widget=mock.Mock(), keysym="End")
        event.widget.winfo_class.return_value = "TCombobox"
        self.d.scroll_key(event)
        self.d.scroller.yview_moveto.assert_not_called()
        event.widget.winfo_class.return_value = "Toplevel"
        self.d.scroll_key(event)
        self.d.scroller.yview_moveto.assert_called_once_with(1)
        event.keysym = "Prior"
        self.d.scroll_key(event)
        self.d.scroller.yview_scroll.assert_called_once_with(-1, "pages")

    def test_escape_clears_search_before_closing(self):
        self.d.tab = "스킬"
        self.d.search_entry = mock.Mock()
        self.d.search_entry.get.side_effect = ["active", ""]
        with mock.patch.object(self.d, "close") as close:
            self.assertEqual(self.d.escape(), "break")
            self.d.search_entry.delete.assert_called_once_with(0, "end")
            close.assert_not_called()
            self.d.escape()
            close.assert_called_once_with()

    def test_escape_dismisses_chart_before_window(self):
        self.d.tab = "사용량"
        self.d.chart = ("codex", "5시간")
        with (
            mock.patch.object(self.d, "draw_chart") as chart,
            mock.patch.object(self.d, "close") as close,
        ):
            self.d.escape()
            chart.assert_called_once_with()
            close.assert_not_called()

    def test_tab_shortcuts_do_not_rebuild_the_active_tab(self):
        self.d.tab = "설정"
        with mock.patch.object(self.d, "show") as show:
            self.assertEqual(self.d.switch_tab("설정"), "break")
            show.assert_not_called()
            self.d.switch_tab("알림")
            show.assert_called_once_with("알림")

    def test_settings_scroll_retained_and_links_use_their_own_destination(self):
        self.d.tab = "설정"
        self.d.scroller = mock.Mock()
        self.d.scroller.yview.return_value = (0.45, 1)
        self.d.remember_tab()
        self.d.restore_tab(None)
        self.d.scroller.yview_moveto.assert_called_with(0.45)
        parent = SimpleNamespace(winfo_height=lambda: 1000)
        self.d.destinations = {
            "connections": SimpleNamespace(winfo_y=lambda: 330, master=parent),
            "alerts": SimpleNamespace(winfo_y=lambda: 105, master=parent),
        }
        for key, y in (("connections", 0.325), ("alerts", 0.1)):
            self.d.restore_tab(key)
            self.d.scroller.yview_moveto.assert_called_with(y)

    def test_refresh_is_scoped_to_current_tab(self):
        self.d.tab = "스킬"
        self.d.refresh()
        self.app.inventory_wake.set.assert_called_once_with()
        self.d.tab = "알림"
        with mock.patch.object(self.d, "load_alerts") as alerts:
            self.d.refresh()
            alerts.assert_called_once_with(force=True)
        self.app.refresh_usage.assert_not_called()
        self.d.tab = "사용량"
        self.d.refresh()
        self.app.refresh_usage.assert_called_once_with()

    def test_tree_copy_uses_selected_name_or_alert_body_only(self):
        self.d.tree.selection.return_value = ("codex|example",)
        self.d.tab = "스킬"
        self.d.copy_selection()
        self.d.win.clipboard_append.assert_called_once_with("example")
        self.d.tab = "알림"
        self.d.desc.get.return_value = "one alert"
        self.d.copy_selection()
        self.d.win.clipboard_append.assert_called_with("one alert")
        self.d.tree.selection.return_value = ()
        self.d.copy_selection()
        self.assertEqual(self.d.win.clipboard_clear.call_count, 2)

    def test_no_replacement_of_selected_text_during_idle_tick(self):
        self.d.desc.get.return_value = "same"
        self.d.description("same")
        self.d.desc.delete.assert_not_called()

    def test_clear_uses_only_matches_at_confirmation_time(self):
        matched = [{"id": "a"}]
        self.d.matching_alerts = matched
        self.d.active_alerts = matched + [{"id": "unrelated"}]

        def confirm(*args, **kwargs):
            matched.append({"id": "new"})
            return True

        with (
            mock.patch.object(dashboard.messagebox, "askyesno", side_effect=confirm),
            mock.patch.object(self.d, "alert_action") as action,
        ):
            self.d.clear_alerts()
            action.assert_called_once_with("clear", [{"id": "a"}])

    def test_alert_snapshot_reacts_to_new_logs_flags_and_deletion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "notes.log"
            with mock.patch.multiple(
                notifications,
                LOG_PATH=path,
                STATE_PATH=root / "read.json",
                _PACKAGES_DIR=root / "packages",
            ):
                service = notifications.NotificationService()
                path.write_text("first\n", encoding="utf-8")
                rev, rows = service.snapshot_since()
                self.assertEqual(service.snapshot_since(rev), (rev, None))
                service.change("read", rows)
                rev, rows = service.snapshot_since(rev)
                self.assertTrue(rows[0]["read"])
                path.write_text("first\nnew\n", encoding="utf-8")
                rev, rows = service.snapshot_since(rev)
                self.assertEqual([r["read"] for r in rows], [True, False])
                path.unlink()
                rev, rows = service.snapshot_since(rev)
                self.assertEqual(rows, [])
                self.assertEqual(service.snapshot_since(rev), (rev, None))
