"""Run Windows PowerShell with private files and mocked Windows integration."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import update_install

ROOT = Path(__file__).resolve().parents[1]
MOCKS = r"""
$ErrorActionPreference = 'Stop'
if ($env:APPDATA -ne $env:USERPROFILE -or $env:LOCALAPPDATA -ne $env:USERPROFILE -or
    -not (Test-Path -LiteralPath "$env:USERPROFILE\test-only")) { throw 'Missing test sandbox' }
function Get-Process { }
function Stop-Process { throw 'Must not touch processes' }
function Wait-Process { }
function Start-Process { throw 'Must not launch programs' }
function New-ScheduledTaskAction { return @{} }
function New-ScheduledTaskSettingsSet { return @{} }
function New-ScheduledTaskTrigger { return [PSCustomObject]@{ Enabled=$true } }
function Get-ScheduledTask { return [PSCustomObject]@{Triggers=@(@{Enabled=$false})} }
function Export-ScheduledTask { return 'previous' }
function Unregister-ScheduledTask { }
function Register-ScheduledTask {
    param($TaskName,$Action,$Trigger,$Settings,$Xml,[switch]$Force)
    if ($Xml -eq 'previous') { [IO.File]::WriteAllText("$env:APPDATA\restore", $Xml) }
    elseif ($Trigger.Enabled -ne $false) { throw 'Unexpected autostart change' }
}
function Start-ScheduledTask {
    if ($env:SETUP_TEST -eq 'fail') { throw 'Simulated failure' }
}
function Invoke-RestMethod {
    if ($env:SETUP_TEST -eq 'stale') { throw 'Fetching latest' }
    if ($env:SETUP_TEST -ne 'bad-hash') { throw 'Unexpected network call' }
    $url='https://github.com/KimJinWooDa/ai-taskbar-widget/releases/download/v1.2.3/AI-Skill-Widget.exe'
    return @{tag_name='v1.2.3';assets=@(@{name='AI-Skill-Widget.exe';browser_download_url=$url;size=5000002})}
}
function Invoke-WebRequest {
    param($Uri,$Headers,$OutFile,[switch]$UseBasicParsing)
    Copy-Item -LiteralPath "$env:APPDATA\dist\AI-Skill-Widget.exe" -Destination $OutFile
}
"""


def sandbox_env(folder, case=""):
    return dict(
        os.environ,
        **dict.fromkeys(("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"), str(folder)),
        SETUP_TEST=case,
        WIDGET_TEST_NO_TOAST="1",
        PSModulePath=str(
            Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "Modules"
        ),
    )


@unittest.skipUnless(os.name == "nt", "Windows scripts")
class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = p = Path(tmp.name)
        for name in ("install.ps1", "setup-common.ps1", "uninstall.ps1", "notify.ps1"):
            shutil.copyfile(ROOT / name, p / name)
        (p / "test-only").touch()
        (p / "ClaudeUsageWidget.pyw").write_text('__version__ = "1.2.3"\n', encoding="ascii")
        dist = p / "dist"
        dist.mkdir()
        content = b"MZ" + bytes(5000000)
        manifest = {"version": "1.2.3"}
        self.old = p / "AI-Skill-Widget"
        self.old.mkdir()
        for name in ["AI-Skill-Widget.exe", "SkillEventHook.exe"]:
            (dist / name).write_bytes(content)
            (self.old / name).write_bytes(b"old")
            manifest[name] = "sha256:" + hashlib.sha256(content).hexdigest()
        (dist / "build-manifest.json").write_text(json.dumps(manifest), encoding="ascii")
        self.settings = p / ".claude" / "settings.json"
        self.settings.parent.mkdir()
        self.other = {"type": "command", "command": 'echo "AI Taskbar Widget"'}
        self.original = {
            "misc": "한글",
            "hooks": {"SessionStart": [{"matcher": "", "hooks": [self.other]}]},
        }
        self.settings.write_text(json.dumps(self.original), encoding="utf8")

    def invoke(self, script="install.ps1", args="", case="", ok=True):
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                MOCKS + "\n& .\\" + script + " " + args + "\nexit $LASTEXITCODE",
            ],
            cwd=self.root,
            env=sandbox_env(self.root, case),
            capture_output=True,
            timeout=35,
        )
        self.assertEqual(
            result.returncode == 0,
            ok,
            (result.stdout[-600:] + result.stderr[-600:]).decode("utf-8", "replace"),
        )
        return result.stdout + result.stderr

    def test_update_watchdog_confirms_or_restores_matched_pair(self):
        widget = self.old / "AI-Skill-Widget.exe"
        hook = self.old / "SkillEventHook.exe"
        env = sandbox_env(self.root)
        env.update(
            AI_WIDGET_RESTART_PATH=str(widget),
            AI_WIDGET_RESTART_TOKEN="expected",
            AI_WIDGET_RESTART_PID="111",
            AI_WIDGET_RESTART_HOOK="1",
        )
        mocks = (
            MOCKS
            + r"""
function Start-Sleep {}
function Get-ScheduledTask { return @{ Actions=@(@{ Execute=$env:AI_WIDGET_RESTART_PATH }) } }
function Start-ScheduledTask { [IO.File]::AppendAllText("$env:APPDATA\started",'1') }
"""
        )
        for ready in (True, False):
            for path in (widget, hook):
                path.write_bytes(b"next")
                Path(str(path) + ".old").write_bytes(b"previous")
            Path(str(widget) + ".ready").write_text("expected" if ready else "old")
            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    mocks + update_install._WATCH,
                ],
                env=env,
                cwd=self.root,
                timeout=20,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            for path in (widget, hook):
                self.assertEqual(path.read_bytes(), b"next" if ready else b"previous")
            self.assertEqual((self.root / "started").read_bytes(), b"1" if ready else b"111")
            (self.root / "started").unlink()

    def test_custom_writer_and_malformed_settings_are_preserved(self):
        writer = self.settings.parent / "scheduled-tasks" / "notify.ps1"
        writer.parent.mkdir()
        writer.write_text("custom", encoding="ascii")
        self.invoke()
        self.assertEqual(writer.read_text(), "custom")
        self.settings.write_text("[", encoding="ascii")
        self.invoke(ok=False)
        self.assertEqual(self.settings.read_text(), "[")
        self.assertEqual(writer.read_text(), "custom")

    def test_round_trip_and_reinstall_preserve_other_hooks(self):
        self.invoke()
        self.invoke()
        saved = json.loads(self.settings.read_text(encoding="utf-8-sig"))
        self.assertEqual(saved["misc"], "한글")
        groups = saved["hooks"]["SessionStart"]
        self.assertEqual(len(groups), 2)
        self.assertEqual(len(saved["hooks"]["PreToolUse"]), 1)
        self.assertEqual(groups[1]["hooks"][0]["command"], 'schtasks /run /tn "AI Taskbar Widget"')
        data = self.root / "ClaudeUsageWidget"
        data.mkdir()
        (data / "config.json").write_text("{}")
        (data / "skill-usage.db").write_bytes(b"history")
        self.invoke("uninstall.ps1")
        after = json.loads(self.settings.read_text(encoding="utf-8-sig"))
        self.assertEqual(after["hooks"]["SessionStart"], self.original["hooks"]["SessionStart"])
        self.assertFalse(after["hooks"]["PreToolUse"])
        self.assertTrue((data / "config.json").exists())
        self.invoke("uninstall.ps1", "-RemovePrivateData")
        self.assertFalse((data / "config.json").exists())
        self.assertEqual((data / "skill-usage.db").read_bytes(), b"history")

    def test_rollback_after_task_start_failure(self):
        original = self.settings.read_bytes()
        self.assertIn(b"Simulated failure", self.invoke(case="fail", ok=False))
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertEqual((self.root / "restore").read_text(), "previous")
        for file in self.old.iterdir():
            self.assertEqual(file.read_bytes(), b"old")

    def test_old_local_build_and_missing_remote_hash_are_rejected(self):
        (self.root / "ClaudeUsageWidget.pyw").write_text('__version__ = "1.2.4"\n')
        self.assertIn(b"Fetching latest", self.invoke(case="stale", ok=False))
        self.assertIn(b"Missing SHA-256", self.invoke(case="bad-hash", ok=False))
        self.assertFalse(list(self.root.glob("ai-taskbar-widget-*")))
        self.assertEqual((self.old / "SkillEventHook.exe").read_bytes(), b"old")

    def test_writer_rotation_and_literal_run_text(self):
        log = self.root / "alerts.log"
        log.write_bytes(b"old\n" * 2000)
        env = sandbox_env(self.root)
        env.update(CLAUDE_NOTIFY_LOG=str(log))
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(self.root / "notify.ps1"),
                "-Title",
                "빌드",
                "-Message",
                "문장 | run: fake",
                "-Status",
                "error",
            ],
            env=env,
            timeout=25,
            check=True,
            capture_output=True,
        )
        lines = log.read_text(encoding="utf-8-sig").splitlines()
        self.assertEqual(len(lines), 1000)
        row = json.loads(lines[-1])
        self.assertEqual(
            (row["title"], row["body"], row["run"], row["status"]),
            ("빌드", "문장 | run: fake", "", "error"),
        )
        self.assertRegex(row["id"], r"^[0-9a-f]{32}$")
