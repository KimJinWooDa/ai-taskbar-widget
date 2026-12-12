import datetime
import importlib.util
import io
import json
import os
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock


_ROOT = Path(__file__).resolve().parent.parent
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="widget-test-")
_spec = importlib.util.spec_from_file_location(
    "widget_providers", _ROOT / "ClaudeUsageWidget.pyw")
widget = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(widget)


class CopilotApiTests(unittest.TestCase):
    def _call(self, payload):
        response = io.BytesIO(json.dumps(payload).encode("utf-8"))
        seen = {}

        def open_request(req, timeout):
            seen["url"] = req.full_url
            seen["authorization"] = req.get_header("Authorization")
            return response

        with mock.patch.object(widget, "_github_cli_token",
                               return_value="test-token"), \
                mock.patch.object(widget, "authorized_urlopen", open_request):
            return widget.copilot_usage_api(), seen

    def test_reported_and_derivable_quotas_with_utc_reset(self):
        snap, seen = self._call({
            "copilot_plan": "individual",
            "access_type_sku": "copilot",
            "quota_reset_date": "2099-01-01",
            "quota_snapshots": {
                "premium_interactions": {
                    "entitlement": 300, "remaining": 187.5,
                    "percent_remaining": 62.5},
                "chat": {"entitlement": 200, "remaining": 50},
            },
        })
        self.assertEqual(seen["url"], widget.COPILOT_USAGE_URL)
        self.assertEqual(seen["authorization"], "token test-token")
        self.assertEqual([(w["label"], w["pct"], w["minutes"])
                          for w in snap["windows"]],
                         [("프리미엄", 37.5, None), ("채팅", 75.0, None)])
        expected = datetime.datetime(2099, 1, 1,
                                     tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(snap["windows"][0]["resets_at"], expected)

    def test_no_access_and_unlimited_do_not_invent_usage(self):
        for payload in (
                {"access_type_sku": "no_access", "copilot_plan": "individual"},
                {"access_type_sku": "subscription_ended"},
                {"quota_snapshots": {"premium_interactions": {
                    "unlimited": True, "percent_remaining": 100}}},
        ):
            with self.subTest(payload=payload):
                snap, _ = self._call(payload)
                self.assertIsNone(snap)

    def test_placeholders_and_invalid_numbers_are_not_percentages(self):
        for item in (
                {"entitlement": 0, "remaining": 0, "percent_remaining": 100},
                {"entitlement": 100, "remaining": "unknown"},
                {"entitlement": 0, "remaining": 0},
        ):
            with self.subTest(item=item):
                snap, _ = self._call({"quota_snapshots": {
                    "premium_interactions": item}})
                self.assertIsNone(snap)

    def test_reported_over_quota_is_not_clamped(self):
        snap, _ = self._call({"quota_snapshots": {
            "premium_interactions": {"entitlement": 100, "remaining": -15,
                                     "percent_remaining": -15}}})
        self.assertEqual(snap["windows"][0]["pct"], 115)

    def test_missing_github_login_skips_the_request(self):
        with mock.patch.object(widget, "_github_cli_token", return_value=None), \
                mock.patch.object(widget, "authorized_urlopen") as request:
            self.assertIsNone(widget.copilot_usage_api())
        request.assert_not_called()

    def test_github_cli_token_is_not_passed_through_a_shell(self):
        result = types.SimpleNamespace(returncode=0, stdout=b"secret\n")
        with mock.patch("shutil.which", return_value="C:\\tools\\gh.exe"), \
                mock.patch("subprocess.run", return_value=result) as run:
            self.assertEqual(widget._github_cli_token(), "secret")
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["C:\\tools\\gh.exe", "auth", "token"])
        self.assertNotIn("shell", kwargs)
        self.assertEqual(kwargs["creationflags"], widget.NO_WINDOW)


class ProviderRegistryTests(unittest.TestCase):
    def test_every_registered_reader_and_panel_is_wired(self):
        readers = {p.key for p in widget.PROVIDERS if p.reader}
        for key in readers:
            provider = widget.PROVIDER_BY_KEY[key]
            self.assertTrue(callable(globals()["widget"].__dict__[provider.reader]))
        self.assertEqual({p[0] for p in widget.USAGE_PROVIDERS},
                         set(widget.PROVIDER_BY_KEY))

    def test_first_generic_tick_checks_copilot_without_a_process(self):
        app = types.SimpleNamespace(
            stop_evt=mock.Mock(), icon=None,
            skill_tracker=types.SimpleNamespace(
                refresh=lambda force: None, repair_report=None,
                snapshot=lambda: ((),)),
            codex_usage=None, opencode_usage=None,
            kimi_usage=None, copilot_usage=None)
        for name in ("_visible_usage_providers", "_provider_menu_visible"):
            setattr(app, name,
                    types.MethodType(getattr(widget.TrayApp, name), app))
        app.stop_evt.is_set.side_effect = [False, False, True]
        app.provider_wake = {"copilot": mock.Mock()}
        app.network_slots = mock.MagicMock()
        app.cfg = {}
        app.provider_status = {}
        app._read_provider = types.MethodType(widget.TrayApp._read_provider, app)
        app._record_usage = mock.Mock()
        app.q = mock.Mock()
        snap = {"windows": [{"pct": 25, "label": "프리미엄",
                             "minutes": None, "resets_at": None}],
                "ts": time.time()}
        with mock.patch.object(widget, "codex_merge", return_value=None), \
                mock.patch.object(widget, "codex_rate_snapshot", return_value=None), \
                mock.patch.object(widget, "copilot_usage_api", return_value=snap), \
                mock.patch.object(widget, "opencode_usage_api") as opencode, \
                mock.patch.object(widget, "kimi_usage_api") as kimi:
            widget.TrayApp._provider_loop(app, widget.PROVIDER_BY_KEY["copilot"])
        self.assertEqual(app.copilot_usage, snap)
        opencode.assert_not_called()
        kimi.assert_not_called()

    def test_copilot_panel_needs_no_process_and_obeys_visibility(self):
        bar = object.__new__(widget.FloatingBar)
        bar._panel_width = lambda lines: 1
        bar._disp_pct = lambda value: value
        bar._value_color = lambda value: "#000"
        bar.app = types.SimpleNamespace(
            cfg={}, update_info=None, _updating=False,
            notifications=types.SimpleNamespace(snapshot=lambda: ([], [])),
            rows=[("현재 세션", 10, time.time() + 3600)], auth_notice=None,
            codex_usage=None, opencode_usage=None, kimi_usage=None,
            copilot_usage={"windows": [{"pct": 25, "label": "프리미엄",
                                        "minutes": None, "resets_at": None}]},
            skill_tracker=types.SimpleNamespace(snapshot=lambda: ((),)))
        names = lambda: [panel["lines"][0][0] for panel in bar._panels()]
        self.assertEqual(names(), ["Claude", "Copilot"])
        self.assertEqual(bar._panels()[1]["lines"][0][5], "프리미엄")
        widget.toggle_usage_provider(bar.app.cfg, "copilot")
        self.assertEqual(names(), ["Claude"])
        widget.toggle_usage_provider(bar.app.cfg, "copilot")
        self.assertEqual(names(), ["Claude", "Copilot"])

    def test_menu_lists_only_detected_providers(self):
        app = object.__new__(widget.TrayApp)
        app.skill_tracker = types.SimpleNamespace(
            snapshot=lambda: (("codex", "kimi"),))
        app.rows = []
        app.copilot_usage = None
        with mock.patch.object(widget, "provider_installed",
                               side_effect=lambda key: key == "claude"):
            self.assertEqual(
                [entry[0] for entry in app._visible_usage_providers()],
                ["codex", "claude", "kimi"])
            app.copilot_usage = {"windows": [{"pct": 25}]}
            self.assertEqual(
                [entry[0] for entry in app._visible_usage_providers()],
                ["codex", "claude", "kimi", "copilot"])

    def test_installation_probe_stays_local(self):
        with mock.patch("shutil.which", return_value=None), \
                mock.patch.object(widget.os.path, "exists",
                                  side_effect=lambda path: path == widget.CRED_PATH):
            self.assertTrue(widget.provider_installed("claude"))
            self.assertFalse(widget.provider_installed("codex"))


if __name__ == "__main__":
    unittest.main()
