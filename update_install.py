"""Stage and swap a matched Windows release. Preserve backups until a live UI confirms startup."""

import hashlib
import logging
import os
import subprocess
import base64
import shutil
import time
from pathlib import Path
from contextlib import suppress

log = logging.getLogger(__name__)


def valid_digest(path, expected):
    with open(path, "rb") as src:
        h = hashlib.sha256()
        for chunk in iter(lambda: src.read(256 * 1024), b""):
            h.update(chunk)
    return h.hexdigest() == expected.lower()


def swap_release(paths, rename, start):
    moved = []
    try:
        for path in paths:
            if os.path.exists(path + ".old"):
                raise RuntimeError("Previous backup still exists")
            rename(path, path + ".old")
            moved.append(path)
            rename(path + ".new", path)
        start()
    except Exception:
        for path in reversed(moved):
            if os.path.exists(path):
                rename(path, path + ".new")
            rename(path + ".old", path)
        raise


# A one-shot companion stays alive after the old bootloader exits. A ready file
# is only produced by the replacement after BOTH the tray and Tk have started.
_WATCH = r"""
$ErrorActionPreference = 'Stop'
$exe = $env:AI_WIDGET_RESTART_PATH
$task = 'AI Taskbar Widget'
$ready = "$exe.ready"
$token = $env:AI_WIDGET_RESTART_TOKEN
$paths = @($exe)
if ($env:AI_WIDGET_RESTART_HOOK -eq '1') {
    $paths += (Join-Path (Split-Path -Parent $exe) 'SkillEventHook.exe')
}
function Start-WidgetAfterUpdate {
    try {
        $entry = Get-ScheduledTask -TaskName $task -ErrorAction Stop
        if ($entry.Actions[0].Execute -eq $exe) {
            Start-ScheduledTask -TaskName $task -ErrorAction Stop
            return
        }
    } catch {}
    Start-Process -FilePath $exe -WindowStyle Hidden
}
function Test-WidgetReady {
    return ((Test-Path -LiteralPath $ready) -and
        ((Get-Content -LiteralPath $ready -Raw -ErrorAction SilentlyContinue) -eq $token))
}
Wait-Process -Id ([int]$env:AI_WIDGET_RESTART_PID) -Timeout 60 -ErrorAction SilentlyContinue
if (Get-Process -Id ([int]$env:AI_WIDGET_RESTART_PID) -ErrorAction SilentlyContinue) { exit 2 }
Start-Sleep -Seconds 2
try { Start-WidgetAfterUpdate } catch {}
for ($i=0; $i -lt 90; $i++) {
    if (Test-WidgetReady) { exit 0 }
    if ($i -eq 25) {
        $running = @(Get-Process -Name 'AI-Skill-Widget' -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -eq $exe })
        if (-not $running.Count) { try { Start-WidgetAfterUpdate } catch {} }
    }
    Start-Sleep -Seconds 1
}
if (Test-WidgetReady) { exit 0 }
foreach ($p in $paths) {
    if (-not (Test-Path -LiteralPath "$p.old")) { exit 3 }
}
foreach ($p in $paths) {
    $bad = "$p.failed-$token"
    [IO.File]::Move($p, $bad)
    try { [IO.File]::Move("$p.old", $p) }
    catch { [IO.File]::Move($bad, $p); throw }
    Remove-Item -LiteralPath $bad -ErrorAction SilentlyContinue
}
Remove-Item -LiteralPath "$exe.pending" -ErrorAction SilentlyContinue
Start-WidgetAfterUpdate
"""


def watch(exe, hook, version):
    import secrets

    token = secrets.token_hex(16)
    pending = Path(exe + ".pending")
    pending.write_text(version + "\n" + token, encoding="ascii")
    env = dict(
        os.environ,
        AI_WIDGET_RESTART_PID=str(os.getpid()),
        AI_WIDGET_RESTART_TOKEN=token,
        AI_WIDGET_RESTART_PATH=exe,
        AI_WIDGET_RESTART_HOOK=str(int(hook)),
    )
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    cmd = base64.b64encode(_WATCH.encode("utf-16-le")).decode("ascii")
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", cmd],
            env=env,
            creationflags=0x08000008,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
    except OSError:
        pending.unlink(missing_ok=True)
        raise


def ready(exe, version, hook_name):
    pending = Path(exe + ".pending")
    if pending.is_file():
        try:
            ver, token = pending.read_text(encoding="ascii").splitlines()
            if ver != version:
                return
            Path(exe + ".ready").write_text(token, encoding="ascii")
            pending.unlink()
        except (OSError, ValueError):
            log.warning("Update confirmation unavailable")
            return
    for path in (Path(exe), Path(exe).with_name(hook_name)):
        # An interrupted legacy update may have left an unverified staging file.
        for suffix in (".old", ".new"):
            with suppress(OSError):
                Path(str(path) + suffix).unlink(missing_ok=True)
    for suffix in (".ready",):
        marker = Path(exe + suffix)
        with suppress(OSError):
            if marker.exists() and time.time() - marker.stat().st_mtime > 180:
                marker.unlink()


def update_writer(source, installed, previous_hashes):
    """Only upgrade files that are known, untouched copies of our writer."""
    source, installed = Path(source), Path(installed)
    if not source.is_file() or not installed.is_file():
        return
    prior = hashlib.sha256(installed.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    new = hashlib.sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if prior == new:
        return
    marker = installed.with_suffix(".widget.sha256")
    if prior not in previous_hashes and not (
        marker.is_file() and marker.read_text(encoding="ascii").strip() == prior
    ):
        return
    tmp = installed.with_suffix(".widget.tmp")
    try:
        shutil.copyfile(source, tmp)
        os.replace(tmp, installed)
        marker.write_text(new, encoding="ascii")
    finally:
        tmp.unlink(missing_ok=True)
