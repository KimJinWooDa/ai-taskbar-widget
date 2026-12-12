# -*- coding: utf-8 -*-
"""Unread routine notifications for the taskbar bar.

Scheduled tasks ("routines") run unattended, and their result is easy to miss:
the built-in push notification is suppressed while the user is sitting at the
app, and a toast is gone once it fades. Tasks therefore append one line per
result to a plain text log, and this module turns that log into an unread
count the bar can show until it is actually read.

Nothing here is tied to one machine or one set of tasks. Any task that appends
a line participates -- see notify.ps1 for the writer side and README for the
one-line contract. The log is read-only here; the widget never writes it.
"""
from __future__ import annotations

import json
import hashlib
import logging
import os
import re
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)


HOME = Path.home()
# 루틴이 결과를 적는 곳 — Claude Code가 예약 작업을 두는 디렉터리와 같다.
NOTIFY_DIR = Path(os.environ.get(
    "CLAUDE_NOTIFY_DIR", HOME / ".claude" / "scheduled-tasks"))
LOG_PATH = Path(os.environ.get("CLAUDE_NOTIFY_LOG",
                               NOTIFY_DIR / "notifications.log"))
# 읽음 표시는 위젯이 소유하는 상태라 위젯 데이터 폴더에 둔다.
# (~/.claude 는 Claude 것이므로 위젯 파일로 더럽히지 않는다.)
APPDATA_DIR = Path(os.environ.get("APPDATA", HOME)) / "ClaudeUsageWidget"
STATE_PATH = Path(os.environ.get("CLAUDE_NOTIFY_STATE",
                                 APPDATA_DIR / "notifications-read.json"))

# "[2026-07-31 17:40:51] 제목 | 본문" — 제목에는 파이프를 쓰지 않는다.
_LINE_RE = re.compile(
    r"^\[(?P<when>[^\]]+)\]\s*(?P<title>[^|]*?)\s*\|\s*(?P<body>.*)$")
# 선택 꼬리표 "|run:<경로>" — 루틴이 "이걸 실행하면 된다"를 명시할 때만 붙인다.
# 맨 끝에서만 찾고 파이프를 안 넘는다: Windows 경로에는 파이프를 못 쓰므로
# 본문에 파이프가 섞여 있어도 경계가 흔들리지 않는다.
_RUN_RE = re.compile(r"\s*\|\s*run:\s*(?P<run>[^|]+?)\s*$")
_WHEN_FMT = "%Y-%m-%d %H:%M:%S"


def _parse(line: str, index: int) -> dict:
    """한 줄을 항목으로. 형식이 안 맞아도 버리지 않고 본문으로 살린다."""
    if line.startswith("{"):
        try:
            data = json.loads(line)
            if (isinstance(data, dict) and data.get("v") == 2 and
                    all(isinstance(data.get(k), str) for k in ("id", "when", "title", "body"))
                    and re.fullmatch(r"[0-9a-f]{32}", data["id"])):
                when = data["when"]
                try:
                    ts = time.mktime(time.strptime(when, _WHEN_FMT))
                except (ValueError, OverflowError, OSError):
                    ts = 0.0
                return dict(index=index, id=data["id"], when=when, ts=ts,
                            title=data["title"], body=data["body"],
                            run=data.get("run") if isinstance(data.get("run"), str) else "",
                            status=data.get("status") if data.get("status") in ("ok", "error") else "")
        except ValueError:
            pass
    m = _LINE_RE.match(line)
    if m:
        when, title, body = m["when"], m["title"], m["body"]
    else:
        when, title, body = "", "", line
    run = ""
    rm = _RUN_RE.search(body)
    if rm:
        run = rm["run"]
        body = body[:rm.start()].rstrip()
    try:
        ts = time.mktime(time.strptime(when, _WHEN_FMT))
    except (ValueError, OverflowError):
        ts = 0.0
    return {"index": index, "when": when, "ts": ts,
            "title": title, "body": body, "run": run}


def run_target(row: dict) -> Path | None:
    """알림이 가리키는 '열 것'. 없거나 못 믿을 값이면 None.

    로그는 평문이라 이 프로세스로 쓸 수 있는 것이면 무엇이든 한 줄 붙일 수
    있다. 그래서 여기서는 **명령줄을 절대 받지 않는다** — 디스크에 실제로
    있는 절대경로 하나만 인정하고, 실행은 탐색기 더블클릭과 같은 방식으로
    한다. 인자·파이프·리다이렉션이 낄 자리가 없다.
    """
    raw = (row.get("run") or "").strip().strip('"')
    if not raw:
        return None
    try:
        path = Path(os.path.expandvars(raw))
        if (not path.is_absolute() or not re.fullmatch(r"[A-Za-z]:", path.drive)
                or not path.exists()):
            return None            # 상대경로는 기준이 모호, 없는 것은 못 연다
    except (OSError, ValueError):
        return None
    return path


def _entries() -> list[dict]:
    text = LOG_PATH.read_text(encoding="utf-8-sig", errors="replace")
    seen = {}
    rows = []
    for raw in text.split("\n"):
        line = raw.strip().lstrip("\ufeff")
        if not line:
            continue
        row = _parse(line, len(rows))
        base = row.get("id") or hashlib.sha256(line.encode("utf-8")).hexdigest()[:32]
        seen[base] = seen.get(base, 0) + 1
        row["id"] = base if seen[base] == 1 else f"{base}-{seen[base]}"
        rows.append(row)
    return rows


def entries():
    try:
        return _entries()
    except OSError:
        return []


def ago(ts: float, now: float | None = None) -> str:
    """'3분 전' 같은 짧은 경과 표기. 시각을 못 읽었으면 빈 문자열."""
    if not ts:
        return ""
    secs = max(0, int((time.time() if now is None else now) - ts))
    if secs < 60:
        return "방금"
    if secs < 3600:
        return f"{secs // 60}분 전"
    if secs < 86400:
        return f"{secs // 3600}시간 전"
    return f"{secs // 86400}일 전"


def _read_state_file(path: Path) -> tuple[int, int]:
    """상태 파일 하나를 (읽은 개수, 지운 개수)로. 못 읽으면 (0, 0).

    utf-8-sig: 외부 도구가 BOM을 붙여 저장해도 읽음 상태가 통째로
    초기화되지 않게 — config.json이 실제로 당한 사고와 같은 유형이다.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        read = max(0, int(data.get("read_count", 0)))
        cleared = max(0, int(data.get("cleared_count", 0)))
        return read, cleared
    except (OSError, ValueError, TypeError, AttributeError):
        return 0, 0


def _load_counts() -> tuple[int, int]:
    """(읽은 개수, 지운 개수). 지운 것은 읽은 것보다 클 수 없다."""
    read, cleared = _read_state_file(STATE_PATH)
    return max(read, cleared), cleared


def _save_counts(read: int, cleared: int, /, **state) -> bool:
    """디스크 반영 여부를 돌려준다 — 실패는 호출자가 틱마다 재시도한다."""
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_name(STATE_PATH.name + ".tmp")
        tmp.write_text(json.dumps({"read_count": int(read),
                                   "cleared_count": int(cleared), **state}),
                       encoding="utf-8")
        os.replace(tmp, STATE_PATH)     # 원자적 교체 — 중간에 죽어도 안 깨진다
        return True
    except OSError:
        return False                    # 읽음 표시를 못 남겨도 위젯은 계속 돈다


# MSIX 컨테이너 앱(예: Claude 데스크톱)이 자식으로 띄운 위젯은 %APPDATA% 쓰기가
# 패키지 그림자(Packages\<앱>\LocalCache\Roaming)로 가상화된다. 그 세션이 남긴
# 읽음 표시는 실파일에 반영되지 않아, 다음 정상 실행이 실파일을 읽으면 이미
# 읽은 알림이 되살아난다(2026-08-13 실측: 그림자 33/실파일 31 → 재시작마다
# 2건 부활). 시작할 때 그림자 사본의 더 큰 값을 흡수하고 사본을 지워 상태를
# 실파일 하나로 수렴시킨다.
_PACKAGES_DIR = (
    Path(os.environ["CLAUDE_NOTIFY_PACKAGES"])
    if os.environ.get("CLAUDE_NOTIFY_PACKAGES")
    else Path(os.environ["LOCALAPPDATA"]) / "Packages"
    if os.environ.get("LOCALAPPDATA")
    else None)


def _shadow_copies() -> list[Path]:
    if _PACKAGES_DIR is None:
        return []
    try:
        return sorted(_PACKAGES_DIR.glob(
            f"*/LocalCache/Roaming/{APPDATA_DIR.name}/{STATE_PATH.name}"))
    except OSError:
        return []


def _merge_shadow_state(read: int, cleared: int) -> tuple[int, int, bool]:
    """그림자 사본을 흡수해 (읽음, 지움, 값이 커졌는가)로 돌려준다.

    위젯 자신이 그림자 위에서 돌고 있으면(컨테이너 상속 실행 — STATE_PATH가
    그 사본으로 재지정된 상태) 백킹 파일이라 지우지 않는다. 낡은 사본은 값을
    보태지 않아도 지운다 — 남겨 두면 실파일을 계속 가려 가짜 미읽음/기읽음을
    만들기 때문이다.
    """
    grew = False
    for shadow in _shadow_copies():
        try:
            if os.path.samefile(shadow, STATE_PATH):
                continue
        except OSError:
            pass                # 실파일이 아직 없으면 같은 파일일 수도 없다
        s_read, s_cleared = _read_state_file(shadow)
        if s_read > read or s_cleared > cleared:
            read = max(read, s_read)
            cleared = max(cleared, s_cleared)
            grew = True
            log.info("adopted alert read-state from package shadow: %s",
                     shadow)
        try:
            shadow.unlink()
            log.info("removed package shadow of alert read-state: %s", shadow)
        except OSError:
            pass                # 못 지우면 다음 시작 때 다시 시도된다
    return max(read, cleared), cleared, grew


class NotificationService:
    """Track individual records across restarts, rotation and transient read errors."""

    def __init__(self):
        self._lock = threading.RLock()
        self._entries = []
        self._revision = 0
        self._stamp = None
        self._pending_save = False
        read, cleared = _load_counts()
        read, cleared, grew = _merge_shadow_state(read, cleared)
        try:
            state = json.loads(STATE_PATH.read_text(encoding="utf-8-sig"))
            if not isinstance(state, dict):
                state = {}
        except (OSError, ValueError):
            state = {}

        def values(key):
            items = state.get(key)
            return {x for x in items if isinstance(x, str)} if isinstance(items, list) else set()

        self._legacy = (read, cleared) if grew or state.get("version") != 2 else None
        self._read = values("read")
        self._cleared = values("cleared")
        self._pinned = values("pinned")
        self._muted = values("muted")
        if grew:
            self._pending_save = not _save_counts(read, cleared)

    def _persist(self):
        with self._lock:
            if self._legacy:
                ok = _save_counts(*self._legacy)
            else:
                ok = _save_counts(len(self._read), len(self._cleared), version=2,
                                  read=sorted(self._read), cleared=sorted(self._cleared),
                                  pinned=sorted(self._pinned), muted=sorted(self._muted))
            if not ok and not self._pending_save:
                log.warning("notification state save failed, will retry")
            self._pending_save = not ok

    def refresh(self, force=False):
        with self._lock:
            if self._pending_save:
                self._persist()
            try:
                st = LOG_PATH.stat()
                stamp = st.st_mtime_ns, st.st_size
                if not force and self._stamp == stamp:
                    return
                rows = _entries()
                st = LOG_PATH.stat()
                if stamp != (st.st_mtime_ns, st.st_size):
                    return
            except FileNotFoundError:
                if self._stamp is not None:
                    self._revision += 1
                self._stamp = None
                self._entries = []
                return
            except OSError:
                return
            self._stamp = stamp
            self._revision += 1
            self._entries = rows
            if not rows:
                return
            ids = {r["id"] for r in rows}
            dirty = bool((self._read | self._cleared | self._pinned) - ids)
            if self._legacy:
                read, cleared = self._legacy
                self._read.update(r["id"] for r in rows[:read])
                self._cleared.update(r["id"] for r in rows[:cleared])
                dirty = dirty or bool(read or cleared)
                self._legacy = None
            for group in (self._read, self._cleared, self._pinned):
                group.intersection_update(ids)
            if dirty:
                self._persist()

    def snapshot_since(self, revision=None, *, force=False):
        """A consistent view for the open alert list. Skip copying unchanged rows."""
        self.refresh(force=force)
        with self._lock:
            if self._revision == revision:
                return revision, None
            visible = [dict(r, pinned=r["id"] in self._pinned,
                            muted=r["title"] in self._muted, read=r["id"] in self._read)
                       for r in self._entries if r["id"] not in self._cleared]
            return self._revision, visible

    def snapshot(self):
        _, visible = self.snapshot_since()
        return visible, [r for r in visible if not r["read"] and not r["muted"]]

    def mark_all_read(self, upto=None):
        rows, _ = self.snapshot()
        self.change("read", rows[:upto] if upto is not None else rows)

    def change(self, action, rows):
        with self._lock:
            ids = {r["id"] for r in rows}
            if action == "read":
                if ids <= self._read:
                    return
                self._read.update(ids)
            elif action == "unread":
                self._read.difference_update(ids)
            elif action == "clear":
                self._cleared.update(ids)
                self._read.update(ids)
                self._pinned.difference_update(ids)
            elif action == "pin":
                self._pinned.symmetric_difference_update(ids)
            elif action == "mute":
                self._muted.symmetric_difference_update({r["title"] for r in rows})
            else:
                raise ValueError(action)
            self._revision += 1
            self._persist()

    def cleared_count(self):
        with self._lock:
            return len(self._cleared)

    def clear_all(self, rows=None):
        self.change("clear", rows if rows is not None else self.snapshot()[0])
