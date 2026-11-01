import importlib.util
import io
import json
import os
import sqlite3
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
# 위젯 모듈은 불러오는 순간 %APPDATA%\ClaudeUsageWidget에 로그를 연다 —
# 테스트가 사용자의 실제 widget.log·설정에 흔적을 남기지 않게 임시 폴더로 돌린다
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="widget-test-")
_spec = importlib.util.spec_from_file_location(
    "widget_main", _ROOT / "ClaudeUsageWidget.pyw")
widget = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(widget)

_SCHEMA = """CREATE TABLE credential (
    id text PRIMARY KEY, integration_id text, label text NOT NULL,
    value text NOT NULL, connector_id text, method_id text, active integer,
    time_created integer NOT NULL, time_updated integer NOT NULL)"""


class OpenCodeKeyTests(unittest.TestCase):
    """OpenCode가 저장한 Go 키를 읽는 순서 — 실제 DB와 같은 표 구조로."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="opencode-test-")
        self.db = os.path.join(self.dir, "opencode.db")
        self.auth = os.path.join(self.dir, "auth.json")
        self.patches = [
            mock.patch.object(widget, "OPENCODE_DB_PATH", self.db),
            mock.patch.object(widget, "OPENCODE_AUTH_PATH", self.auth),
            mock.patch.dict(os.environ, {"OPENCODE_API_KEY": ""}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def _insert(self, integration, value, active=1):
        con = sqlite3.connect(self.db)
        con.execute(_SCHEMA.replace("CREATE TABLE",
                                    "CREATE TABLE IF NOT EXISTS"))
        con.execute("INSERT INTO credential VALUES (?, ?, 'x', ?, NULL, NULL,"
                    " ?, 0, 0)", (f"{integration}-{time.time_ns()}",
                                  integration, json.dumps(value), active))
        con.commit()
        con.close()

    def _write_auth(self, data):
        with open(self.auth, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_go_connection_beats_generic_login(self):
        self._insert("opencode", {"type": "key", "key": "generic"})
        self._insert("opencode-go", {"type": "api", "key": "go-key"})
        self.assertEqual(widget.opencode_go_key(), "go-key")

    def test_inactive_go_key_falls_back_to_generic_login(self):
        self._insert("opencode-go", {"type": "key", "key": "old"}, active=0)
        self._insert("opencode", {"type": "oauth", "access": "oauth-access",
                                  "expires": (time.time() + 3600) * 1000})
        self.assertEqual(widget.opencode_go_key(), "oauth-access")

    def test_expired_oauth_is_not_used(self):
        self._insert("opencode-go", {"type": "oauth", "access": "stale",
                                     "expires": (time.time() - 60) * 1000})
        self.assertIsNone(widget.opencode_go_key())

    def test_empty_credential_table_does_not_revive_legacy_auth(self):
        self._insert("other-provider", {"type": "key", "key": "nope"})
        self._write_auth({"opencode-go": {"type": "api", "key": "legacy"}})
        self.assertIsNone(widget.opencode_go_key())

    def test_legacy_auth_json_without_database(self):
        self._write_auth({"opencode-go": {"type": "api", "key": "legacy"}})
        self.assertEqual(widget.opencode_go_key(), "legacy")

    def test_environment_key_wins(self):
        self._insert("opencode-go", {"type": "api", "key": "go-key"})
        with mock.patch.dict(os.environ, {"OPENCODE_API_KEY": " env-key "}):
            self.assertEqual(widget.opencode_go_key(), "env-key")


class OpenCodeUsageApiTests(unittest.TestCase):
    def _call(self, body):
        resp = io.BytesIO(json.dumps(body).encode("utf-8"))
        seen = {}

        def fake_urlopen(req, timeout):
            seen["auth"] = req.get_header("Authorization")
            seen["url"] = req.full_url
            return resp

        with mock.patch.object(widget, "opencode_go_key",
                               return_value="go-key"), \
                mock.patch.object(widget.urllib.request, "urlopen",
                                  fake_urlopen):
            return widget.opencode_usage_api(), seen

    def test_percent_and_reset_time(self):
        snap, seen = self._call({"usage": {
            "rolling": {"percent": 12.5, "resetsAt": "2099-01-01T00:00:00Z"},
            "weekly": {"percent": 40, "resetsAt": "2099-01-02T00:00:00Z"},
            "monthly": {"percent": 3, "resetsAt": "2099-01-20T00:00:00Z"},
        }})
        self.assertEqual(seen["url"], "https://opencode.ai/zen/go/v1/usage")
        self.assertEqual(seen["auth"], "Bearer go-key")
        self.assertEqual([(w["minutes"], w["pct"]) for w in snap["windows"]],
                         [(300, 12.5), (10080, 40.0), (43200, 3.0)])
        self.assertGreater(snap["windows"][0]["resets_at"], time.time())

    def test_usage_percent_and_seconds_to_reset(self):
        snap, _ = self._call({"usage": {
            "rolling": {"usagePercent": 19.5, "resetInSec": 7200}}})
        win = snap["windows"][0]
        self.assertEqual((win["minutes"], win["pct"]), (300, 19.5))
        self.assertAlmostEqual(win["resets_at"], time.time() + 7200, delta=5)

    def test_no_windows_means_no_reading(self):
        snap, _ = self._call({"usage": None})
        self.assertIsNone(snap)

    def test_missing_key_means_no_reading(self):
        with mock.patch.object(widget, "opencode_go_key", return_value=None):
            self.assertIsNone(widget.opencode_usage_api())


class OpenCodePanelTests(unittest.TestCase):
    """Tk 없이 줄 구성만 본다 — 폰트가 필요한 폭 계산은 대역으로 막는다."""

    def _bar(self, windows, running=("opencode",)):
        bar = object.__new__(widget.FloatingBar)
        bar._panel_width = lambda lines: 0
        bar._disp_pct = lambda pct: pct
        bar._value_color = lambda pct: "#000000"
        bar.app = types.SimpleNamespace(
            cfg={},
            opencode_usage={"windows": windows, "ts": time.time()},
            skill_tracker=types.SimpleNamespace(
                snapshot=lambda: (running,)))
        return bar

    @staticmethod
    def _win(minutes, pct):
        return {"pct": float(pct), "minutes": minutes,
                "resets_at": time.time() + 3600}

    def test_three_windows_match_console_order(self):
        lines = self._bar([self._win(300, 0), self._win(10080, 25),
                           self._win(43200, 8)])._opencode_panel()["lines"]
        self.assertEqual([(l[0], l[1], l[5]) for l in lines],
                         [("OC", "0%", ""), ("주간", "25%", ""),
                          ("월간", "8%", "")])

    def test_first_row_tags_window_when_five_hour_missing(self):
        lines = self._bar([self._win(10080, 25),
                           self._win(43200, 8)])._opencode_panel()["lines"]
        self.assertEqual((lines[0][0], lines[0][1], lines[0][5]),
                         ("OC", "25%", "주간"))
        self.assertEqual(lines[1][0], "월간")

    def test_hidden_while_opencode_not_running(self):
        bar = self._bar([self._win(300, 0)], running=("claude",))
        self.assertIsNone(bar._opencode_panel())

    def test_sits_right_of_claude(self):
        bar = self._bar([self._win(300, 13)],
                        running=("claude", "codex", "opencode"))
        reset = time.time() + 3600
        bar.app.update_info = None
        bar.app.notifications = types.SimpleNamespace(
            snapshot=lambda: ([], []))
        bar.app.codex_usage = {"windows": [self._win(300, 47)],
                               "ts": time.time()}
        bar.app.rows = [("현재 세션", 41, reset)]
        bar.app.auth_notice = None
        self.assertEqual([p["lines"][0][0] for p in bar._panels()],
                         ["Codex", "Claude", "OC"])


class ClaudePanelTests(unittest.TestCase):
    """서버가 5시간 세션을 빼고 보내면(five_hour: null) 줄을 당겨 올린다."""

    def _lines(self, rows, notice=None):
        bar = object.__new__(widget.FloatingBar)
        bar._panel_width = lambda lines: 0
        bar._disp_pct = lambda pct: pct
        bar._value_color = lambda pct: "#000000"
        bar.app = types.SimpleNamespace(cfg={}, rows=rows,
                                        auth_notice=notice)
        return [(l[0], l[1], l[5]) for l in bar._usage_panel()["lines"]]

    def setUp(self):
        reset = time.time() + 3600
        self.sess = ("현재 세션", 41, reset)
        self.week = ("주간 (모든 모델)", 99, reset)
        self.model = ("주간 Fable", 0, reset)

    def test_full_layout_unchanged(self):
        self.assertEqual(self._lines([self.sess, self.week, self.model]),
                         [("Claude", "41%", ""), ("주간", "99%", ""),
                          ("Fable", "0%", "")])

    def test_missing_session_pulls_rows_up(self):
        self.assertEqual(self._lines([self.week, self.model]),
                         [("Claude", "99%", "주간"), ("Fable", "0%", ""),
                          ("", "", "")])

    def test_notice_keeps_last_line(self):
        lines = self._lines([self.week, self.model], notice="재로그인 필요")
        self.assertEqual(lines[0], ("Claude", "99%", "주간"))
        self.assertEqual(lines[2], ("재로그인 필요", "", ""))


class RunningClientTests(unittest.TestCase):
    def test_override_accepts_opencode(self):
        import skill_tracker
        with mock.patch.dict(os.environ,
                             {"SKILL_WIDGET_CLIENTS": "codex,opencode"}):
            self.assertEqual(skill_tracker.running_clients(),
                             ("codex", "opencode"))


if __name__ == "__main__":
    unittest.main()
