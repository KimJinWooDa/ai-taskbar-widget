"""Launch both packaged binaries without connecting to real accounts."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist").resolve()
    manifest = json.loads((dist / "build-manifest.json").read_text(encoding="utf-8-sig"))
    widget, hook = dist / "AI-Skill-Widget.exe", dist / "SkillEventHook.exe"
    for exe in (widget, hook):
        assert exe.stat().st_size >= 5000000 and exe.read_bytes()[:2] == b"MZ"
        assert manifest[exe.name] == "sha256:" + hashlib.sha256(exe.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        env = dict(
            os.environ,
            **dict.fromkeys(
                ("APPDATA", "USERPROFILE", "LOCALAPPDATA", "CODEX_HOME", "HOME", "TEMP", "TMP"), d
            ),
        )
        env.update(
            WIDGET_SELF_TEST_RESULT=str(folder / "result.txt"),
            WIDGET_TEST_NO_TOAST="1",
            SKILL_TRACKER_DB=str(folder / "widget.db"),
        )
        subprocess.run([widget, "--self-test"], env=env, timeout=60, check=True)
        assert (folder / "result.txt").read_text() == manifest["version"]
        payload = dict(
            hook_event_name="PreToolUse",
            tool_name="Skill",
            tool_input={"skill": "demo"},
            tool_use_id="sample",
            prompt="sensitive",
        )
        proc = subprocess.run(
            [hook, "--client", "claude"],
            env=env,
            timeout=45,
            check=True,
            input=json.dumps(payload).encode(),
            capture_output=True,
        )
        assert not proc.stdout
        text = (folder / "ClaudeUsageWidget" / "skill-events.jsonl").read_text(encoding="utf-8")
        assert json.loads(text)["s"] == "demo" and "sensitive" not in text
        print("Widget and hook passed", manifest["version"])


if __name__ == "__main__":
    main()
