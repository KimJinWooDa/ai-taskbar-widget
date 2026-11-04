import importlib.util
import json
import os
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock


_ROOT = Path(__file__).resolve().parent.parent
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="widget-test-")
_spec = importlib.util.spec_from_file_location("widget_kimi", _ROOT / "ClaudeUsageWidget.pyw")
widget = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(widget)


class KimiApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.instances = Path(self.temp.name) / "instances"
        self.instances.mkdir()
        self.token = Path(self.temp.name) / "server.token"
        self.token.write_text("local-test-token", encoding="utf-8")
        self.requests = []
        self.payload = {"code": 0, "data": {"kind": "ok", "quota": {
            "usages": {"limit5h": {"usedRatio": .125, "resetAt": "2099-01-01T00:00:00Z"},
                       "monthTotal": {"usedRatio": .6, "resetAt": "2099-02-01T00:00:00Z"},
                       "monthCode": {"usedRatio": .1}}}}}
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                test.requests.append((self.path, self.headers.get("Authorization")))
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/other")
                    self.end_headers()
                    return
                body = json.dumps(test.payload).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.patches = [mock.patch.object(widget, "KIMI_INSTANCES", str(self.instances)),
                        mock.patch.object(widget, "KIMI_SERVER_TOKEN", str(self.token))]
        for patch in self.patches:
            patch.start()
        self._instance()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def _instance(self, host="127.0.0.1", age=0):
        (self.instances / "server.json").write_text(json.dumps({
            "host": host, "port": self.server.server_port,
            "heartbeat_at": int((time.time() - age) * 1000)}), encoding="utf-8")

    def test_real_local_server_returns_only_actual_quota_windows(self):
        snap = widget.kimi_usage_api()
        self.assertEqual([(w["minutes"], w["pct"]) for w in snap["windows"]],
                         [(300, 12.5), (43200, 60)])
        self.assertEqual(self.requests,
                         [("/api/v1/oauth/usage", "Bearer local-test-token")])
        self.assertGreater(snap["windows"][0]["resets_at"], time.time())

    def test_stale_or_remote_instances_do_not_receive_token(self):
        for host, age in (("203.0.113.1", 0), ("127.0.0.1", 121)):
            self._instance(host, age)
            self.assertIsNone(widget.kimi_usage_api())
        self.assertEqual(self.requests, [])

    def test_failed_or_invalid_quota_is_not_invented(self):
        self.payload["data"]["quota"]["usages"] = {
            "limit5h": {"usedRatio": float("nan")},
            "limit7d": {"usedRatio": None}}
        self.assertIsNone(widget.kimi_usage_api())
        self.payload["data"] = {"kind": "error", "message": "unavailable"}
        self.assertIsNone(widget.kimi_usage_api())

    def test_redirect_is_not_followed(self):
        import urllib.error
        import urllib.request
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                             widget._NoRedirect())
        with self.assertRaises(urllib.error.HTTPError):
            opener.open(f"http://127.0.0.1:{self.server.server_port}/redirect")
        self.assertEqual([req[0] for req in self.requests], ["/redirect"])


class DisplayTests(unittest.TestCase):
    def test_visibility_defaults_on_and_survives_config_round_trip(self):
        cfg = {"unrelated": 3}
        self.assertTrue(all(widget.usage_provider_visible(cfg, p[0])
                            for p in widget.USAGE_PROVIDERS))
        widget.toggle_usage_provider(cfg, "kimi")
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(widget, "CONFIG_PATH", os.path.join(temp, "config.json")):
                widget.save_config(cfg)
                reloaded = widget.load_config()
        self.assertFalse(widget.usage_provider_visible(reloaded, "kimi"))
        self.assertTrue(widget.usage_provider_visible(reloaded, "codex"))
        self.assertEqual(reloaded["unrelated"], 3)
        widget.toggle_usage_provider(reloaded, "kimi")
        self.assertTrue(widget.usage_provider_visible(reloaded, "kimi"))

    def test_kimi_row_keeps_its_own_reset_timestamp(self):
        reset = time.time() + 3600
        bar = object.__new__(widget.FloatingBar)
        bar._panel_width = lambda lines: 1
        bar._disp_pct = lambda value: value
        bar._value_color = lambda value: "#000"
        bar.app = types.SimpleNamespace(kimi_usage={"windows": [{
            "label": "주간", "minutes": 10080, "pct": 20, "resets_at": reset}]},
            skill_tracker=types.SimpleNamespace(snapshot=lambda: (("kimi",),)))
        row = bar._kimi_panel()["lines"][0]
        self.assertEqual((row[0], row[1], row[5], row[6]),
                         ("Kimi", "20%", "주간", reset))

    def test_visibility_toggle_removes_and_restores_only_selected_panel(self):
        reset = time.time() + 3600
        bar = object.__new__(widget.FloatingBar)
        bar._panel_width = lambda lines: 1
        bar._disp_pct = lambda value: value
        bar._value_color = lambda value: "#000"
        bar.app = types.SimpleNamespace(
            cfg={}, update_info=None, _updating=False,
            notifications=types.SimpleNamespace(snapshot=lambda: ([], [])),
            rows=[("현재 세션", 10, reset)], auth_notice=None,
            codex_usage=None, opencode_usage=None,
            kimi_usage={"windows": [{"label": "5시간", "minutes": 300,
                                      "pct": 20, "resets_at": reset}]},
            skill_tracker=types.SimpleNamespace(snapshot=lambda: (("kimi",),)))
        names = lambda: [panel["lines"][0][0] for panel in bar._panels()]
        self.assertEqual(names(), ["Claude", "Kimi"])
        widget.toggle_usage_provider(bar.app.cfg, "kimi")
        self.assertEqual(names(), ["Claude"])
        widget.toggle_usage_provider(bar.app.cfg, "kimi")
        self.assertEqual(names(), ["Claude", "Kimi"])

    def test_hover_tracks_each_row_and_hides_after_leaving(self):
        bar = object.__new__(widget.FloatingBar)
        bar.root = types.SimpleNamespace(winfo_rootx=lambda: 100,
                                         winfo_rooty=lambda: 200)
        bar._fix_h, bar._panel_widths, bar.PANEL_GAP = 30, [100], 5
        bar._tip_window = None
        bar._tip_key = None
        bar._tip_since = 0
        shown = []
        def show(text, x):
            shown.append(text)
            bar._tip_window = mock.Mock()
        bar._show_reset_tip = show
        panels = [{"lines": [("a", "", "", None, None, "", 4070908800),
                              ("b", "", "", None, None, "", 4070995200),
                              ("", "", "", None, None, "")]}]
        point = [150, 205]
        def cursor(ptr):
            ptr._obj.x, ptr._obj.y = point
            return 1
        with mock.patch.object(widget.ctypes.windll.user32, "GetCursorPos", cursor), \
                mock.patch.object(widget.time, "monotonic", side_effect=[1, 2, 3, 4]):
            bar._update_reset_tip(panels)
            bar._update_reset_tip(panels)
            self.assertEqual(shown, [widget.reset_absolute(4070908800)])
            point[1] = 215
            bar._update_reset_tip(panels)
            bar._update_reset_tip(panels)
            self.assertEqual(shown[-1], widget.reset_absolute(4070995200))
            point[0] = 90
            bar._update_reset_tip(panels)
            self.assertIsNone(bar._tip_window)

    def test_absolute_time_uses_local_timezone_and_rejects_unknown(self):
        epoch = 4070908800  # 2099-01-01 00:00 UTC
        local = widget.datetime.datetime.fromtimestamp(epoch).astimezone()
        self.assertEqual(widget.reset_absolute(epoch),
                         f"{local.year}년 {local.month}월 {local.day}일 {local:%H:%M} 재설정")
        self.assertEqual(widget.reset_absolute("invalid"), "")

    def test_running_client_override_accepts_kimi(self):
        import skill_tracker
        with mock.patch.dict(os.environ, {"SKILL_WIDGET_CLIENTS": "kimi,codex"}):
            self.assertEqual(skill_tracker.running_clients(), ("codex", "kimi"))


if __name__ == "__main__":
    unittest.main()
