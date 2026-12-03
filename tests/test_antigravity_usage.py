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
_spec = importlib.util.spec_from_file_location(
    "widget_antigravity", _ROOT / "ClaudeUsageWidget.pyw")
widget = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(widget)


def _model(label, quota, **extra):
    return {"label": label, "quotaInfo": quota, **extra}


def _status(*models):
    return {"userStatus": {"cascadeModelConfigData": {
        "clientModelConfigs": list(models)}}}


def _bucket(remaining, reset=None, **extra):
    bucket = {"bucketId": "weekly", "displayName": "Weekly Limit Remaining",
              "window": "weekly", "remainingFraction": remaining, **extra}
    if reset:
        bucket["resetTime"] = reset
    return bucket


def _group(name, *buckets):
    return {"displayName": name, "buckets": list(buckets)}


def _summary(*groups):
    return {"response": {"groups": list(groups)}}


class AntigravityApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.daemon = Path(self.temp.name) / "daemon"
        self.daemon.mkdir()
        self.requests = []
        self.payload = _status(
            _model("Gemini 4 Hydrogen (High)", {
                "remainingFraction": .75, "resetTime": "2099-01-01T00:00:00Z"}),
            _model("Gemini 4 Hydrogen (Low)", {
                "remainingFraction": .5, "resetTime": "2099-01-02T00:00:00Z"}),
            _model("Gemini 4 Carbon", {}, disabled=True),
            _model("Claude Opus 5.5", {"resetTime": "2099-01-03T00:00:00Z"}))
        self.summary = None         # an older server: no usage summary
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                test.requests.append((
                    self.path, self.headers.get("X-Codeium-Csrf-Token"),
                    self.rfile.read(length)))
                payload = test.payload
                if self.path == widget.ANTIGRAVITY_QUOTA_PATH:
                    payload = test.summary
                    if payload is None:
                        self.send_error(404)
                        return
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.exe = "language_server.exe"
        self.patches = [
            mock.patch.object(widget, "ANTIGRAVITY_DAEMON_DIRS",
                              (str(Path(self.temp.name) / "missing"),
                               str(self.daemon))),
            mock.patch.object(widget, "_pid_exe",
                              side_effect=lambda pid: self.exe)]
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

    def _instance(self, **changes):
        data = {"pid": 4321, "httpsPort": 1, "lsVersion": "2.37.0",
                "httpPort": self.server.server_port,
                "csrfToken": "local-test-token"}
        data.update(changes)
        (self.daemon / "hub_1.json").write_text(json.dumps(data),
                                                encoding="utf-8")

    def test_most_used_model_of_each_family_from_the_local_server(self):
        snap = widget.antigravity_usage_api()
        self.assertEqual([(w["label"], w["pct"], w["minutes"])
                          for w in snap["windows"]],
                         [("Gemini", 50, None), ("Claude", 100, None)])
        self.assertEqual(self.requests, [
            (widget.ANTIGRAVITY_QUOTA_PATH, "local-test-token", b"{}"),
            (widget.ANTIGRAVITY_STATUS_PATH, "local-test-token", b"{}")])
        expected = widget.reset_datetime("2099-01-02T00:00:00Z").timestamp()
        self.assertEqual(snap["windows"][0]["resets_at"], expected)

    def test_usage_page_groups_come_before_the_model_list(self):
        self.summary = _summary(
            _group("Gemini Models", _bucket(.75, "2099-01-01T00:00:00Z")),
            _group(" Claude and GPT models ",
                   _bucket(.5, "2099-01-02T00:00:00Z"),
                   _bucket(0, "2099-01-03T00:00:00Z"),
                   _bucket(0, "2099-01-04T00:00:00Z", disabled=True)),
            _group("Locked Models", _bucket(.5, disabled=True)),
            _group("Models", _bucket(1.5)))
        snap = widget.antigravity_usage_api()
        self.assertEqual([(w["label"], w["pct"], w["minutes"])
                          for w in snap["windows"]],
                         [("Gemini", 25, None), ("Claude and GPT", 100, None),
                          ("Models", 0, None)])
        self.assertEqual(self.requests, [(
            widget.ANTIGRAVITY_QUOTA_PATH, "local-test-token", b"{}")])
        expected = widget.reset_datetime("2099-01-03T00:00:00Z").timestamp()
        self.assertEqual([w["resets_at"] for w in snap["windows"]][1:],
                         [expected, None])

    def test_summary_without_usable_groups_falls_back_to_the_models(self):
        for summary in (
                _summary(_group("", _bucket(.5)), _group(None, _bucket(.5)),
                         _group("Gemini Models", _bucket("0.5"),
                                _bucket(float("nan")), _bucket(-1),
                                _bucket(True), {"remainingAmount": "12"},
                                "junk"),
                         _group("Claude Models"), "junk",
                         {"displayName": "GPT Models", "buckets": "junk"}),
                {"response": {"groups": "junk", "buckets": [_bucket(.5)]}},
                {"response": None}, {}, []):
            with self.subTest(summary=summary):
                self.summary = summary
                snap = widget.antigravity_usage_api()
                self.assertEqual([(w["label"], w["pct"])
                                  for w in snap["windows"]],
                                 [("Gemini", 50), ("Claude", 100)])

    def test_dead_or_foreign_process_does_not_receive_the_token(self):
        for exe in ("", "notepad.exe"):
            self.exe = exe
            self.assertIsNone(widget.antigravity_usage_api())
        self.exe = "language_server.exe"
        for changes in ({"httpPort": 0}, {"httpPort": "80"},
                        {"httpPort": True}, {"csrfToken": ""},
                        {"csrfToken": None}):
            self._instance(**changes)
            self.assertIsNone(widget.antigravity_usage_api())
        self.assertEqual(self.requests, [])

    def test_missing_or_invalid_quota_is_not_invented(self):
        for payload in (
                _status(_model("Gemini 4 Carbon", {}),
                        _model("Gemini 4 Neon", {
                            "remainingFraction": 0,
                            "resetTime": "2099-01-01T00:00:00Z"},
                            disabled=True),
                        _model("Claude Opus 5.5", {
                            "remainingFraction": float("nan")}),
                        _model("Claude Sonnet 5.5", {
                            "remainingFraction": "0.5"}),
                        _model("GPT", {"remainingFraction": -1}),
                        _model("", {"remainingFraction": .5}),
                        {"label": "No quota"}),
                {"userStatus": {}}, {"userStatus": None}, [], None):
            with self.subTest(payload=payload):
                self.payload = payload
                self.assertIsNone(widget.antigravity_usage_api())

    def test_fraction_above_one_is_not_negative_usage(self):
        self.payload = _status(_model("Gemini", {"remainingFraction": 1.5}))
        snap = widget.antigravity_usage_api()
        self.assertEqual([(w["pct"], w["resets_at"]) for w in snap["windows"]],
                         [(0, None)])


class AntigravityRegistryTests(unittest.TestCase):
    def test_pid_lookup_names_this_process_and_rejects_bad_ids(self):
        self.assertTrue(widget._pid_exe(os.getpid()).startswith("python"))
        for pid in (None, 0, -1, True, "4"):
            self.assertEqual(widget._pid_exe(pid), "")

    def test_row_shows_the_family_next_to_the_app_name(self):
        reset = time.time() + 3600
        bar = object.__new__(widget.FloatingBar)
        bar._panel_width = lambda lines: 1
        bar._disp_pct = lambda value: value
        bar._value_color = lambda value: "#000"
        bar.app = types.SimpleNamespace(antigravity_usage={"windows": [
            {"label": "Gemini", "minutes": None, "pct": 25,
             "resets_at": reset},
            {"label": "Claude", "minutes": None, "pct": 60,
             "resets_at": reset}]},
            skill_tracker=types.SimpleNamespace(
                snapshot=lambda: (("antigravity",),)))
        lines = bar._registered_panel("antigravity")["lines"]
        self.assertEqual([(row[0], row[1], row[5]) for row in lines[:2]],
                         [("AG", "25%", "Gemini"), ("Claude", "60%", "")])
        bar.app.skill_tracker = types.SimpleNamespace(snapshot=lambda: ((),))
        self.assertIsNone(bar._registered_panel("antigravity"))

    def test_installed_when_its_data_folder_exists(self):
        marker = widget.ANTIGRAVITY_DATA_DIRS[0]
        with mock.patch("shutil.which", return_value=None), \
                mock.patch.object(widget.os.path, "exists",
                                  side_effect=lambda path: path == marker):
            self.assertTrue(widget.provider_installed("antigravity"))
            self.assertFalse(widget.provider_installed("kimi"))

    def test_running_client_detection_accepts_antigravity(self):
        import skill_tracker
        with mock.patch.dict(os.environ,
                             {"SKILL_WIDGET_CLIENTS": "antigravity,claude"}):
            self.assertEqual(skill_tracker.running_clients(),
                             ("claude", "antigravity"))
        self.assertIn("antigravity.exe",
                      widget.PROVIDER_BY_KEY["antigravity"].process_names)


if __name__ == "__main__":
    unittest.main()
