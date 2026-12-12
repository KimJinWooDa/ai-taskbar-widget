"""Regression tests for snapshots, credential changes and release recovery."""

import ast
from contextlib import closing
import ctypes
import importlib.util
import io
import json
import os
from pathlib import Path
import string
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error

import dashboard
import notifications as nt
import skill_tracker as skills
import ui_strings as ui
import update_install as updater
import usage_history
import window_layout

ROOT = Path(__file__).resolve().parents[1]
with mock.patch.dict(os.environ, APPDATA=tempfile.mkdtemp(prefix="widget-test-")):
    spec = importlib.util.spec_from_file_location(
        "widget_regressions", ROOT / "ClaudeUsageWidget.pyw"
    )
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)


class Isolated(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        r = self.root = Path(temp.name)
        for patcher in (
            mock.patch.multiple(
                w,
                CRED_PATH=str(r / "auth"),
                USAGE_FILE=str(r / "hook"),
                CONFIG_PATH=str(r / "settings"),
                CACHE_PATH=str(r / "cache"),
                _mem_origin=None,
                _mem_oauth={},
                _tok_sig=None,
                _codex_last=None,
                _codex_plan=None,
                _codex_plan_ts=0,
            ),
            mock.patch.multiple(
                skills,
                DB_PATH=r / "skills.db",
                APPDATA_DIR=r,
                CODEX_SESSIONS=r / "sessions",
                PACKAGES_DIR=r / "packages",
            ),
            mock.patch.multiple(
                nt, LOG_PATH=r / "alerts", STATE_PATH=r / "read", _PACKAGES_DIR=r / "packages"
            ),
            mock.patch.object(
                w.urllib.request, "urlopen", side_effect=AssertionError("Unexpected network")
            ),
            mock.patch.object(
                w, "authorized_urlopen", side_effect=AssertionError("Unexpected API")
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)


class UsageTests(Isolated):
    def test_old_hook_never_overrides_newer_cache_or_api(self):
        app = object.__new__(w.TrayApp)
        app.cfg = {}
        app.updated_at = None
        app._claude_id = app._claude_marker()
        now = time.time()
        Path(w.USAGE_FILE).write_text(
            json.dumps(
                {
                    "written_at": now - 3 * 86400,
                    "rate_limits": {"five_hour": {"used_percentage": 98}},
                }
            )
        )
        self.assertIsNone(app._load_file(initial=True))
        self.assertTrue(app._accept_claude([("session", 14, None)], "api", now))
        self.assertFalse(app._accept_claude([("session", 98, None)], "hook", now - 2))
        self.assertFalse(app._accept_claude([("session", 73, None)], "cache", now - 1))
        self.assertFalse(app._accept_claude([("session", 50, None)], "api", now, "changed"))
        self.assertEqual(app.rows, [("session", 14, None)])

    def test_older_codex_on_same_plan_does_not_replace_api(self):
        now = time.time()

        def snap(at, pct):
            return {
                "ts": at,
                "plan": "pro",
                "windows": [dict(pct=pct, minutes=300, resets_at=now + 60)],
            }

        w.codex_merge(snap(now, 70))
        self.assertEqual(w.codex_merge(snap(now - 3600, 20))["windows"][0]["pct"], 70)

    def test_invalid_windows_are_skipped_and_overage_is_allowed(self):
        values = [None, False, -1, "bad", float("inf"), float("nan"), 115]
        self.assertEqual(
            [x[1] for x in w.rows_from_limits([{"percent": p} for p in values])], [115]
        )
        self.assertEqual(
            [
                x[1]
                for x in w.rows_from_windows(
                    {str(i): dict(used_percentage=p) for i, p in enumerate(values)}
                )
            ],
            [115],
        )

    def test_refresh_cannot_overwrite_replaced_credentials(self):
        file = Path(w.CRED_PATH)

        def login(name):
            return json.dumps(
                {"claudeAiOauth": {"accessToken": name, "refreshToken": "fake", "expiresAt": 0}}
            )

        file.write_text(login("a"))

        def switch(req, timeout):
            file.write_text(login("b"))
            return io.BytesIO(b'{"access_token":"refreshed-a","expires_in":3600}')

        w.authorized_urlopen.side_effect = switch
        with self.assertRaises(w.ApiDenied):
            w.get_access_token()
        self.assertEqual(file.read_text(), login("b"))
        self.assertFalse(w._mem_oauth)

    def test_unauthorized_only_retries_once_and_respects_retry_after(self):
        error = urllib.error.HTTPError(w.API_URL, 401, "auth", {"Retry-After": "1200"}, None)
        w.authorized_urlopen.side_effect = error
        with mock.patch.object(w, "get_access_token", return_value="temporary") as token:
            with self.assertRaises(w.ApiDenied):
                w.fetch_usage_api({})
        self.assertEqual(
            token.call_args_list, [mock.call(force_refresh=False), mock.call(force_refresh=True)]
        )
        self.assertEqual(w._retry_after(error), 1200)

    def test_failed_encryption_preserves_original_file(self):
        p = Path(w.CONFIG_PATH)
        p.write_text('{"old":1}')
        with mock.patch.object(w, "dpapi", side_effect=OSError):
            self.assertFalse(w.save_config({"setup_token": "do-not-save"}))
        self.assertEqual(p.read_text(), '{"old":1}')

    def test_disabled_provider_no_call(self):
        app = object.__new__(w.TrayApp)
        app.cfg = {"disabled_providers": ["copilot"]}
        app.stop_evt = threading.Event()
        app.provider_status = {}
        event = mock.Mock()
        event.wait.side_effect = lambda *_: app.stop_evt.set()
        app.provider_wake = {"copilot": event}
        app._read_provider = mock.Mock()
        app._provider_loop(w.PROVIDER_BY_KEY["copilot"])
        app._read_provider.assert_not_called()
        self.assertEqual(app.provider_status["copilot"], "off")

    def test_remainder_and_expired_values(self):
        app = object.__new__(w.TrayApp)
        app.cfg = {"usage_remaining": True}
        self.assertEqual(app.display_value(70, None), "30%")
        self.assertEqual(app.display_value(98, time.time() - 1), "—")

    def test_history_opt_out_covers_alerts(self):
        path = self.root / "history.db"
        history = usage_history.UsageHistory(path)

        def add(t, pct, r=100):
            return history.record("a", "b", t, [("limit", pct, r)], [70, 90], True, persist=False)

        self.assertEqual(add(1, 69), [])
        self.assertEqual(add(2, 91), [("limit", "threshold", 90)])
        self.assertEqual(add(3, 91), [])
        self.assertEqual(add(101, 0, 200), [("limit", "reset", 0)])
        self.assertFalse(path.exists())

    def test_forecast_needs_sustained_growth_and_must_precede_reset(self):
        now = int(time.time())
        history = usage_history.UsageHistory(self.root / "history.db")
        for t, pct in [(now - 1200, 10), (now - 600, 20), (now, 30)]:
            for name, reset in [("near", now + 10), ("far", now + 10000)]:
                history.record("a", "b", t, [(name, pct, reset)])
        self.assertIsNone(history.series("a", "b", "near")[1])
        self.assertEqual(history.series("a", "b", "far")[1], now + 4200)
        self.assertEqual(history.series("a", "other", "far"), ([], None))
        self.assertIsNone(usage_history.forecast([(0, 10), (600, 0), (1200, 30)], 1200))


class SkillTests(Isolated):
    def test_chunking_partial_line_nested_paths_and_additive_repair(self):
        skills.CODEX_SESSIONS.mkdir()
        file = skills.CODEX_SESSIONS / "rollout-test.jsonl"
        raw = []
        for i in range(6):
            msg = dict(
                type="message", role="user", content=[{"type": "input_text", "text": "hello"}]
            )
            call = dict(
                type="function_call",
                arguments={"command": "cat /home/me/skills/.system/sample/SKILL.md"},
            )
            raw.append(
                "[]\n"
                + "".join(
                    json.dumps(dict(type="response_item", payload=p)) + "\n" for p in (msg, call)
                )
            )
        for i, pair in enumerate(raw):
            with file.open("ab") as out:
                out.write(pair[:-2].encode())
            self.assertEqual(skills.scan_codex_sessions(), 0)
            with file.open("ab") as out:
                out.write(pair[-2:].encode())
            self.assertEqual(skills.scan_codex_sessions(), 1)
        self.assertEqual(skills.usage_rows("codex")[0]["estimated_count"], 6)
        added, backup = skills.rescan_codex()
        self.assertEqual(added, 0)
        self.assertTrue(backup.is_file())
        self.assertEqual(skills.usage_rows("codex")[0]["total_count"], 6)

    def test_manual_skill_excludes_automatic_read_in_later_scan(self):
        skills.CODEX_SESSIONS.mkdir()
        file = skills.CODEX_SESSIONS / "rollout-test.jsonl"
        with closing(skills._connect()) as con, con:
            con.execute("INSERT INTO skills VALUES('codex','demo','demo','local',1)")

        def add(payload):
            with file.open("ab") as out:
                out.write((json.dumps(dict(type="response_item", payload=payload)) + "\n").encode())
            return skills.scan_codex_sessions()

        self.assertEqual(
            add(
                dict(type="message", role="user", content=[{"type": "input_text", "text": "$demo"}])
            ),
            1,
        )
        self.assertEqual(
            add(dict(type="function_call", arguments="cat ~/.codex/skills/demo/SKILL.md")), 0
        )
        self.assertEqual(skills.usage_rows("codex")[0]["total_count"], 1)

    def test_repeated_slash_without_turn_metadata(self):
        event = dict(
            hook_event_name="UserPromptExpansion",
            session_id="test",
            expansion_type="slash_command",
            command_name="demo",
            prompt="/demo",
        )
        self.assertEqual([skills.record_hook_payload("claude", event) for _ in range(2)], [1, 1])

    def test_repeated_slash_command_in_distinct_turns(self):
        event = dict(
            hook_event_name="UserPromptExpansion",
            session_id="test",
            expansion_type="slash_command",
            command_name="demo",
            prompt="/demo",
        )
        self.assertEqual(
            [
                skills.record_hook_payload("claude", dict(event, turn_id=i))
                for i in ("one", "one", "two")
            ],
            [1, 0, 1],
        )


class NotificationTests(Isolated):
    def write(self, ids):
        nt.LOG_PATH.write_text(
            "".join(
                json.dumps(
                    {
                        "id": f"{i:032x}",
                        "v": 2,
                        "when": "2026-12-12 10:00:00",
                        "title": str(i),
                        "body": "hello | run: fake",
                        "status": "ok",
                    }
                )
                + "\n"
                for i in ids
            ),
            encoding="utf-8",
        )

    def test_rotation_then_transient_error_cannot_change_read_state(self):
        self.write(range(2000))
        service = nt.NotificationService()
        service.mark_all_read()
        self.write(range(1001, 2001))
        with mock.patch.object(nt, "_entries", side_effect=PermissionError):
            self.assertEqual(len(service.snapshot()[0]), 2000)
        visible, unread = nt.NotificationService().snapshot()
        self.assertEqual(len(visible), 1000)
        self.assertEqual([r["title"] for r in unread], ["2000"])
        self.assertFalse(unread[0]["run"])

    def test_confirm_clear_uses_frozen_selection(self):
        self.write(range(112))
        service = nt.NotificationService()
        selection = service.snapshot()[0]
        self.assertEqual(len(selection), 112)
        self.write(range(113))
        service.clear_all(selection)
        self.assertEqual([r["title"] for r in service.snapshot()[1]], ["112"])

    def test_individual_flags_persist(self):
        self.write(range(3))
        service = nt.NotificationService()
        rows = service.snapshot()[0]
        service.change("pin", rows[:1])
        service.change("read", rows[:2])
        service.change("unread", rows[:1])
        service.change("mute", rows[2:])
        visible, unread = nt.NotificationService().snapshot()
        self.assertEqual([r["title"] for r in unread], ["0"])
        self.assertTrue(visible[0]["pinned"])
        self.assertTrue(visible[-1]["muted"])


class ReleaseTests(Isolated):
    def test_missing_digest_does_not_download(self):
        with self.assertRaises(RuntimeError):
            w.download_file(
                w.ASSET_URL_PREFIX + "v1.2.3/" + w.WIDGET_ASSET, str(self.root / "file"), None
            )
        w.urllib.request.urlopen.assert_not_called()

    def test_second_file_or_launcher_failure_restores_both_files(self):
        paths = [str(self.root / name) for name in ("widget", "hook")]
        for fail in ("hook", "launch"):
            for p in paths:
                Path(p).write_bytes(b"old")
                Path(p + ".new").write_bytes(b"new")

            def move(a, b):
                if a == paths[1] + ".new" and fail == "hook":
                    raise PermissionError()
                os.replace(a, b)

            with self.assertRaises(OSError):
                updater.swap_release(paths, move, mock.Mock(side_effect=OSError()))
            self.assertEqual([Path(p).read_bytes() for p in paths], [b"old"] * 2)

    def test_failed_stage_is_removed_and_never_installed(self):
        exe = self.root / w.WIDGET_ASSET
        hook = self.root / w.HOOK_ASSET
        exe.write_bytes(b"original")
        hook.write_bytes(b"original-hook")
        Path(str(hook) + ".new").write_bytes(b"unsafe")
        app = object.__new__(w.TrayApp)
        app.stop_evt = threading.Event()
        app._install_lock = threading.Lock()
        app._restart_pending = False
        with mock.patch.object(w.sys, "executable", str(exe)):
            with self.assertRaises(RuntimeError):
                app._install_release("1.2.3", {}, {})
        self.assertFalse(Path(str(hook) + ".new").exists())
        self.assertEqual(hook.read_bytes(), b"original-hook")

    def test_pending_build_confirmation_owns_backups(self):
        exe = str(self.root / "app.exe")
        old = Path(exe + ".old")
        old.write_bytes(b"old")
        Path(exe + ".pending").write_text("1.2.3\ntoken", encoding="ascii")
        updater.ready(exe, "1.2.2", "hook.exe")
        self.assertTrue(old.is_file())
        updater.ready(exe, "1.2.3", "hook.exe")
        self.assertFalse(old.exists())
        self.assertEqual(Path(exe + ".ready").read_text(), "token")

    def test_missing_assets_cannot_be_reported_as_current(self):
        app = object.__new__(w.TrayApp)
        app._ui_ready = threading.Event()
        app.update_checked = True
        release = ((99, 0, 0), "99.0.0", "", {}, {})
        with (
            mock.patch.object(w.sys, "frozen", True, create=True),
            mock.patch.object(w, "fetch_latest_release", return_value=release),
        ):
            app._check_update()
        self.assertFalse(app.update_checked)
        self.assertTrue(app.update_error)


class InterfaceTests(unittest.TestCase):
    def test_export_settings_whitelist_keeps_secrets_out(self):
        selection = dashboard.validate_options(
            dict(language="ja", setup_token="key", claude_profiles={"test": "x"})
        )
        self.assertEqual(selection, {"language": "ja"})
        for bad in (
            {"language": "fr"},
            {"bar_locked": 1},
            {"font_size": 0},
            {"provider_order": ["codex", "codex"]},
        ):
            with self.assertRaises(ValueError):
                dashboard.validate_options(bad)

    def test_latest_notes_are_translated(self):
        latest = w.changelog_entries(w.local_changelog())[0]
        self.assertEqual(latest["v"], w.__version__)
        for item in latest["items"]:
            self.assertIn(item, ui.STRINGS)

    def test_every_literal_translation_and_format_token(self):
        for name in ("ClaudeUsageWidget.pyw", "dashboard.py"):
            tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
            for call in ast.walk(tree):
                if (
                    isinstance(call, ast.Call)
                    and getattr(call.func, "id", None) == "tr"
                    and isinstance(call.args[0], ast.Constant)
                ):
                    self.assertIn(call.args[0].value, ui.STRINGS)

        def slots(s):
            return sorted(k for _, k, _, _ in string.Formatter().parse(s) if k)

        for key, translations in ui.STRINGS.items():
            self.assertEqual(len(translations), 2)
            for text in translations:
                self.assertEqual(slots(key), slots(text))
                self.assertTrue(text)

    def test_negative_monitor_and_disconnected_position(self):
        monitor = ctypes.wintypes.RECT(-1280, 0, 0, 720)
        self.assertEqual(window_layout.clamp(monitor, 2050, 1040, 550, 80), (-550, 640))
        self.assertEqual(window_layout.clamp(monitor, -1580, 100, 500, 80), (-1280, 100))
