"""The widget's tabbed usage, skill, notification and preference window."""

import base64
import csv
import json
import os
import queue
import sqlite3
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import notifications
import skill_tracker
import ui_strings as ui
import window_layout
from ui_strings import tr
from usage_providers import PROVIDERS, PROVIDER_BY_KEY

INK, MUTED, ACCENT, RISK = "#22252c", "#58626e", "#086e66", "#af3819"
RULE, PAPER = "#e3e6ec", "#ffffff"
TABS = ("사용량", "스킬", "알림", "설정")
STATUS = {
    "ok": "정상",
    "off": "연동 중지",
    "login": "로그인 필요",
    "idle": "실행 대기",
    "denied": "접근 권한 없음",
    "throttle": "재시도 대기",
    "log": "지난 기록",
    "error": "조회 실패",
    "absent": "미설치",
}
PERIODS = ("전체", "오늘", "최근 7일", "최근 30일")
OPTIONS = (
    "bar_locked",
    "bar_visible",
    "usage_remaining",
    "language",
    "provider_order",
    "compact",
    "font_size",
    "hidden_usage_providers",
    "blink",
    "thresholds",
    "reset_alerts",
    "quiet",
    "quiet_fullscreen",
    "disabled_providers",
    "hidden_windows",
)


def validate_options(data):
    if not isinstance(data, dict):
        raise ValueError()
    result = {k: v for k, v in data.items() if k in OPTIONS}
    for key, value in result.items():
        if key in ("provider_order", "hidden_usage_providers", "disabled_providers"):
            ok = (
                isinstance(value, list)
                and all(v in PROVIDER_BY_KEY for v in value)
                and len(value) == len(set(value))
            )
        elif key == "thresholds":
            ok = isinstance(value, list) and all(type(x) is int and 0 < x <= 100 for x in value)
        elif key == "hidden_windows":
            ok = isinstance(value, list) and all(
                isinstance(x, str) and "|" in x and x.split("|", 1)[0] in PROVIDER_BY_KEY
                for x in value
            )
        elif key == "language":
            ok = value in ui.LANGUAGES
        elif key == "font_size":
            ok = value in (9, 10, 11, 12)
        else:
            ok = isinstance(value, bool)
        if not ok:
            raise ValueError(key)
    if not result:
        raise ValueError()
    return result


def group_alerts(rows, group):
    result = {}
    for row in sorted(rows, key=lambda r: (r["pinned"], r["index"]), reverse=True):
        key = row["title"] if group else row["id"]
        result.setdefault(key, []).append(row)
    return list(result.values())


def short_time(stamp):
    if not stamp:
        return "—"
    gap = max(0, int(time.time() - stamp))
    if gap < 60:
        return tr("방금")
    if gap < 3600:
        return tr("{n}분 전", n=gap // 60)
    if gap < 86400:
        return tr("{n}시간 전", n=gap // 3600)
    return tr("{n}일 전", n=gap // 86400)


def stamp_label(value):
    if not value:
        return "—"
    try:
        return time.strftime("%m/%d %H:%M", time.localtime(value))
    except (ValueError, OSError, OverflowError):
        return "—"


def csv_safe(value):
    return (
        "'" + value
        if isinstance(value, str) and value.lstrip().startswith(("=", "-", "+", "@"))
        else value
    )


def usage_rows(readings, order, service, sort, urgent, now):
    """Sort a fresh list. Used and remaining modes share the same risk order."""
    rows = [
        row
        for row in readings
        if (not service or row[0] == service)
        and (not urgent or (row[2] >= 90 and (not row[3] or row[3] > now)))
    ]
    if order:
        rank = {key: i for i, key in enumerate(order)}
        rows.sort(key=lambda r: rank.get(r[0], len(rank)))
    if sort == 1:
        rows.sort(key=lambda r: (bool(r[3] and r[3] <= now), -r[2]))
    elif sort == 2:
        rows.sort(key=lambda r: r[3] if r[3] and r[3] > now else float("inf"))
    return rows


def table_text(table):
    """Keep one field per cell, including for provider-supplied limit names."""

    def cell(text):
        return csv_safe(text.replace("\t", " ").replace("\r", " ").replace("\n", " "))

    return "\n".join("\t".join(map(cell, row)) for row in table)


class Dashboard:
    def __init__(self, bar):
        self.bar = bar
        self.app = bar.app
        self.cfg = self.app.cfg
        self.px = bar._px
        self.win = None
        self.tab = ""
        self.completed = queue.SimpleQueue()
        self.skill_sort = ("total_count", True)
        self.period = self.client = 0
        self.usage_service = ""
        self.usage_sort = 0
        self.urgent_only = False
        self.history_days = 1
        self.chart = None
        self.group = False
        self.busy = False
        self.last = None
        self.skill_search = self.alert_search = ""
        self.translation = {}
        self.pending = set()
        self.active_alerts = []
        self.tick_at = 0
        self.scroller = self.search_entry = None
        self.positions = {}
        self.selections = {}
        self.drag = None

    def remember_tab(self):
        if not self.win or not self.tab:
            return
        if self.scroller:
            self.positions[self.tab] = self.scroller.yview()[0]
        elif self.tab in ("스킬", "알림"):
            self.positions[self.tab] = self.tree.yview()[0]
            selection = self.tree.selection()
            if selection:
                self.selections[self.tab] = selection[0]
            else:
                self.selections.pop(self.tab, None)

    def restore_tab(self, section):
        self.win.update_idletasks()
        target = self.scroller if self.scroller else self.tree
        if section and self.tab == "설정":
            row = self.destinations[section]
            height = max(1, row.master.winfo_height())
            target.yview_moveto(max(0, row.winfo_y() - self.px(5)) / height)
        else:
            target.yview_moveto(self.positions.get(self.tab, 0))

    def close(self):
        self.remember_tab()
        if self.win:
            self.win.destroy()
        self.win = None
        self.tab = ""
        self.drag = None
        self.chart = None
        self.scroller = self.search_entry = None
        self.positions.pop("알림", None)
        self.selections.pop("알림", None)

    def label(self, parent, text, color=INK, size=10, bold=False, **kw):
        return tk.Label(
            parent,
            text=text,
            bg=PAPER,
            fg=color,
            padx=0,
            pady=0,
            font=("맑은 고딕", size, "bold" if bold else "normal"),
            **kw,
        )

    def button(self, parent, title, action, active=False, **kw):
        return tk.Button(
            parent,
            text=title,
            command=action,
            bg=PAPER,
            activebackground="#eaf4f1",
            relief="flat",
            borderwidth=0,
            fg=ACCENT if active else MUTED,
            cursor="hand2",
            padx=self.px(6),
            pady=self.px(4),
            font=("맑은 고딕", 10, "bold" if active else "normal"),
            **kw,
        )

    def line(self, parent):
        tk.Frame(parent, height=1, bg=RULE).pack(fill="x")

    def frame(self, parent, side="top", **kw):
        f = tk.Frame(parent, bg=PAPER)
        f.pack(side=side, fill="x", **kw)
        return f

    def show(self, tab="사용량", toggle=False, *, section=None):
        if toggle and self.win and self.tab == tab:
            self.close()
            return
        self.remember_tab()
        opening = self.win is None
        if opening:
            win = self.win = tk.Toplevel(self.bar.root, bg=PAPER)
            win.withdraw()
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            win.attributes("-toolwindow", True)
            window_layout.position_dashboard(self.bar, win, self.cfg.get("dashboard_bounds"))
            win.protocol("WM_DELETE_WINDOW", self.close)
            win.bind("<Escape>", self.escape)
            win.bind("<Control-f>", lambda e: self.focus_search())
            win.bind("<MouseWheel>", self.scroll)
            for key in ("Prior", "Next", "Home", "End"):
                win.bind(f"<{key}>", self.scroll_key)
            for key in ("<F5>", "<Control-r>"):
                win.bind(key, lambda e: self.refresh())
            for index, key in enumerate(TABS, 1):
                win.bind(f"<Control-Key-{index}>", lambda e, t=key: self.switch_tab(t))
            for key, direction in (("<Control-Tab>", 1), ("<Control-Shift-Tab>", -1)):
                win.bind(
                    key,
                    lambda e, step=direction: self.switch_tab(
                        TABS[(TABS.index(self.tab) + step) % len(TABS)]
                    ),
                )
            win.configure(highlightthickness=1, highlightbackground="#cbd0d7")
            style = ttk.Style(win)
            style.configure(
                "Widget.Treeview",
                rowheight=self.px(30),
                font=("맑은 고딕", 10),
                background=PAPER,
                fieldbackground=PAPER,
                foreground=INK,
            )
            style.configure("Widget.Treeview.Heading", font=("맑은 고딕", 9), foreground=MUTED)
            style.map(
                "Widget.Treeview",
                background=[("selected", "#e4f2ee")],
                foreground=[("selected", INK)],
            )
            win.deiconify()
        self.tab = tab
        self.last = self.selected = self.search_entry = self.scroller = None
        for child in self.win.winfo_children():
            child.destroy()
        head = self.frame(self.win, padx=self.px(16), pady=(self.px(9), 0))
        head.bind("<Button-1>", lambda e: self.start_move(e, False))
        head.bind("<B1-Motion>", lambda e: self.move(e, False))
        head.bind("<ButtonRelease-1>", self.finish_move)
        head.bind("<Double-Button-1>", self.reset_geometry)
        self.button(head, "×", self.close).pack(side="right")
        self.button(head, tr("지금 새로고침"), self.refresh, True).pack(
            side="right", padx=self.px(14)
        )
        for key in TABS:
            col = self.frame(head, "left", padx=self.px(5))
            self.button(col, tr(key), lambda k=key: self.show(k), key == tab).pack()
            tk.Frame(col, bg=ACCENT if key == tab else PAPER, height=self.px(3)).pack(fill="x")
        self.line(self.win)
        grip = ttk.Sizegrip(self.win)
        grip.place(relx=1, rely=1, anchor="se")
        grip.bind("<Button-1>", lambda e: self.start_move(e, True))
        grip.bind("<B1-Motion>", lambda e: self.move(e, True))
        grip.bind("<ButtonRelease-1>", self.finish_move)
        self.body = tk.Frame(self.win, bg=PAPER)
        self.body.pack(fill="both", expand=True, padx=self.px(20), pady=self.px(12))
        {"사용량": self.usage, "스킬": self.skills, "알림": self.alerts, "설정": self.settings}[
            tab
        ]()
        self.restore_tab(section)
        self.win.lift()
        if opening:
            # The borderless popup does not activate automatically on reopen.
            self.win.focus_force()
        else:
            self.win.focus_set()

    def switch_tab(self, tab):
        if self.tab != tab:
            self.show(tab)
        return "break"

    def escape(self, event=None):
        if self.search_entry and self.search_entry.get():
            self.search_entry.delete(0, "end")
            self.search_entry.focus_set()
        elif self.tab == "사용량" and self.chart:
            self.draw_chart()
        else:
            self.close()
        return "break"

    def start_move(self, e, resize):
        self.drag = (
            e.x_root,
            e.y_root,
            self.win.winfo_x(),
            self.win.winfo_y(),
            self.win.winfo_width(),
            self.win.winfo_height(),
        )
        return "break"

    def move(self, e, resize):
        if not self.drag:
            return "break"
        x, y, left, top, width, height = self.drag
        if resize:
            area = window_layout.monitor(left, top).work
            width += e.x_root - x
            height += e.y_root - y
        else:
            area = window_layout.monitor(e.x_root, e.y_root).work
            left += e.x_root - x
            top += e.y_root - y
        left, top, width, height = window_layout.fit_dashboard(
            area, left, top, width, height, self.px
        )
        self.win.geometry(f"{width}x{height}+{left}+{top}")
        return "break"

    def finish_move(self, event):
        if self.drag:
            self.win.update_idletasks()
            x, y = self.win.winfo_x(), self.win.winfo_y()
            w, h = self.win.winfo_width(), self.win.winfo_height()
            if self.drag[2:] != (x, y, w, h):
                info = window_layout.monitor(x + w // 2, y + h // 2)
                self.commit(
                    dashboard_bounds=dict(monitor=info.name, left=x, top=y, width=w, height=h)
                )
            self.drag = None
        return "break"

    def reset_geometry(self, event):
        self.drag = None
        if self.commit(dashboard_bounds=None):
            window_layout.position_dashboard(self.bar, self.win, None)
        return "break"

    def focus_search(self):
        if self.search_entry:
            self.search_entry.focus_set()
            self.search_entry.select_range(0, "end")
        return "break"

    def scroll(self, event):
        if self.scroller and event.widget.winfo_class() not in ("Text", "Treeview", "TCombobox"):
            self.scroller.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def scroll_key(self, event):
        if not self.scroller or event.widget.winfo_class() in (
            "TCombobox",
            "Entry",
            "TEntry",
            "Text",
        ):
            return
        if event.keysym in ("Home", "End"):
            self.scroller.yview_moveto(0 if event.keysym == "Home" else 1)
        else:
            self.scroller.yview_scroll(-1 if event.keysym == "Prior" else 1, "pages")
        return "break"

    def combo(self, parent, **kwargs):
        # A wheel gesture over a closed list must not switch accounts or languages.
        control = ttk.Combobox(parent, **kwargs)

        def wheel(event):
            target = self.scroller or self.tree
            target.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"

        control.bind("<MouseWheel>", wheel)
        return control

    def scroll_area(self):
        box = tk.Frame(self.body, bg=PAPER)
        box.pack(fill="both", expand=True)
        sb = ttk.Scrollbar(box)
        sb.pack(side="right", fill="y")
        cv = self.scroller = tk.Canvas(
            box, highlightthickness=0, bg=PAPER, yscrollcommand=sb.set, height=1, width=1
        )
        cv.pack(side="left", fill="both", expand=True)
        sb.configure(command=cv.yview)
        inside = tk.Frame(cv, bg=PAPER)
        item = cv.create_window(0, 0, window=inside, anchor="nw")
        inside.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(item, width=e.width))
        return inside

    def refresh(self):
        self.last = None
        if self.tab == "스킬":
            self.app.inventory_wake.set()
        elif self.tab == "알림":
            self.load_alerts(force=True)
        else:
            self.app.refresh_usage()
        return "break"

    def tick(self):
        while not self.completed.empty():
            self.completed.get_nowait()()
        if not self.win or time.monotonic() < self.tick_at:
            return
        self.tick_at = time.monotonic() + 1
        if self.tab == "사용량":
            self.render_usage()
        elif self.tab == "스킬":
            self.render_skills()
        elif self.tab == "설정":
            self.connections()
        elif self.tab == "알림":
            self.load_alerts()

    def usage(self):
        foot = self.frame(self.body, "bottom", pady=(8, 0))
        self.button(
            foot, tr("사용량 알림 설정"), lambda: self.show("설정", section="alerts"), True
        ).pack(side="right")
        self.button(foot, tr("연동 상태"), lambda: self.show("설정", section="connections")).pack(
            side="right"
        )
        self.status = self.label(foot, "", MUTED, 9)
        self.status.pack(side="left")
        self.graph = tk.Frame(self.body, bg=PAPER)
        self.graph.pack(side="bottom", fill="x")
        self.usage_controls()
        self.grid = self.scroll_area()
        self.render_usage()

    def usage_controls(self):
        strip = self.frame(self.body, pady=(0, self.px(11)))
        self.services = ()
        self.mode = None
        for attr, width, gap in (("service_box", 14, 6), ("sort_box", 16, 6)):
            box = self.combo(strip, state="readonly", font=("맑은 고딕", 10), width=width)
            box.bind("<<ComboboxSelected>>", self.filter_usage)
            box.pack(side="left", padx=(0, self.px(gap)))
            setattr(self, attr, box)
        self.urgent_value = tk.BooleanVar(value=self.urgent_only)
        self.urgent_box = tk.Checkbutton(
            strip,
            variable=self.urgent_value,
            command=self.filter_usage,
            font=("맑은 고딕", 10),
            bg=PAPER,
            fg=INK,
            activebackground=PAPER,
        )
        self.urgent_box.pack(side="left", padx=(0, self.px(5)))
        segment = tk.Frame(strip, bg="#c4d8d5", padx=1, pady=1)
        segment.pack(side="left", padx=(0, self.px(4)))
        self.mode_buttons = []
        for remaining, name in ((False, "사용률"), (True, "잔여율")):
            b = self.button(segment, tr(name), lambda value=remaining: self.change_mode(value))
            b.configure(pady=self.px(3), padx=self.px(8))
            b.pack(side="left")
            self.mode_buttons.append(b)
        self.copy_timer = None
        self.copy_button = self.button(strip, tr("표 복사"), self.copy_usage, True)
        self.copy_button.configure(padx=self.px(3))
        self.copy_button.pack(side="right")

    def sync_controls(self, readings, remaining):
        keys = dict.fromkeys(r[0] for r in readings)
        if self.usage_service and self.usage_service not in self.cfg.get("disabled_providers", []):
            # Keep the chosen service during a temporary gap in readings.
            keys[self.usage_service] = None
        services = ("", *keys)
        if self.services != services:
            self.services = services
            if self.usage_service not in services:
                self.usage_service = ""
            labels = [tr("전체 서비스")] + [PROVIDER_BY_KEY[k].label for k in keys]
            self.service_box.configure(values=labels)
            self.service_box.current(services.index(self.usage_service))
        if self.mode != remaining:
            self.mode = remaining
            self.sort_box.configure(
                values=(
                    tr("기본 순서"),
                    tr("잔여율 낮은 순") if remaining else tr("사용률 높은 순"),
                    tr("재설정 빠른 순"),
                )
            )
            self.sort_box.current(self.usage_sort)
            self.urgent_box.configure(text=tr("10% 이하") if remaining else tr("90% 이상"))
            for i, btn in enumerate(self.mode_buttons):
                active = i == remaining
                btn.configure(
                    bg=ACCENT if active else PAPER,
                    fg="white" if active else MUTED,
                    font=("맑은 고딕", 10, "bold" if active else "normal"),
                )

    def filter_usage(self, event=None):
        self.usage_service = self.services[self.service_box.current()]
        self.usage_sort = self.sort_box.current()
        self.urgent_only = self.urgent_value.get()
        self.scroller.yview_moveto(0)
        self.render_usage()

    def change_mode(self, remaining):
        if remaining != bool(self.cfg.get("usage_remaining")) and self.commit(
            usage_remaining=remaining
        ):
            self.render_usage()

    def copy_text(self, value):
        try:
            self.win.clipboard_clear()
            self.win.clipboard_append(value)
            return True
        except tk.TclError:
            messagebox.showerror(tr("복사"), tr("작업 실패"), parent=self.win)
            return False

    def copy_usage(self):
        if len(self.usage_table) < 2 or not self.copy_text(table_text(self.usage_table)):
            return
        button = self.copy_button
        if self.copy_timer:
            self.bar.root.after_cancel(self.copy_timer)
        button.configure(text=tr("복사됨"))

        def reset():
            if button.winfo_exists():
                self.copy_timer = None
                button.configure(text=tr("표 복사"))

        self.copy_timer = self.bar.root.after(1400, reset)

    def render_usage(self):
        readings = self.app.all_readings()
        remaining = bool(self.cfg.get("usage_remaining"))
        order = self.cfg.get("provider_order", [])
        now = time.time()
        self.sync_controls(readings, remaining)
        rows = usage_rows(
            readings, order, self.usage_service, self.usage_sort, self.urgent_only, now
        )
        key = (
            tuple(rows),
            remaining,
            int(now // 30),
            self.usage_service,
            self.usage_sort,
            self.urgent_only,
            tuple(bool(r[3] and r[3] <= now) for r in rows),
        )
        if self.last == key:
            return
        self.last = key
        first = self.scroller.yview()[0]
        for item in self.grid.winfo_children():
            item.destroy()
        for j, weight in enumerate((23, 26, 23, 18, 10)):
            self.grid.columnconfigure(j, weight=weight, uniform="usage")
        headers = (
            tr("서비스"),
            tr("한도"),
            tr("잔여율") if remaining else tr("사용률"),
            tr("재설정"),
            tr("갱신"),
        )
        self.usage_table = [headers]
        if self.copy_timer:
            self.bar.root.after_cancel(self.copy_timer)
            self.copy_timer = None
        self.copy_button.configure(state="normal" if rows else "disabled", text=tr("표 복사"))
        for j, name in enumerate(headers):
            self.label(self.grid, name, MUTED, 9).grid(row=0, column=j, sticky="w", pady=(0, 6))
        for i, (service, name, pct, reset, stamp, source) in enumerate(rows, 1):
            expired = reset and reset <= now
            text = "—" if expired else self.app.display_value(pct, reset)
            color = RISK if not expired and pct >= 90 else ACCENT
            title = PROVIDER_BY_KEY[service].label
            limit, reset_label, updated = ui.window(name), stamp_label(reset), short_time(stamp)
            self.usage_table.append((title, limit, text, reset_label, updated))

            def select(event=None, s=service, k=name):
                self.draw_chart(s, k)

            label = self.button(self.grid, title, select, True, anchor="w")
            label.configure(fg=INK, padx=0)
            label.grid(row=i, column=0, sticky="ew", pady=self.px(4))
            lbl = self.label(
                self.grid, limit, wraplength=self.px(136), justify="left", cursor="hand2"
            )
            lbl.grid(row=i, column=1, sticky="w")
            lbl.bind("<Button-1>", select)
            cell = tk.Frame(self.grid, bg=PAPER)
            cell.grid(row=i, column=2, sticky="ew")
            self.label(cell, text, color if pct >= 90 else INK, 10, True, width=6, anchor="w").pack(
                side="left"
            )
            if not expired:
                track = tk.Frame(cell, bg=RULE, height=self.px(5))
                track.pack(side="left", fill="x", expand=True, padx=(1, self.px(14)))
                tk.Frame(track, bg=color).place(
                    relwidth=max(0, min(1, (100 - pct if remaining else pct) / 100)), relheight=1
                )
            self.label(self.grid, reset_label, MUTED, 9).grid(row=i, column=3, sticky="w")
            stale = source != "api" or now - stamp > 900
            self.label(self.grid, updated, RISK if stale else MUTED, 9).grid(
                row=i, column=4, sticky="w"
            )
        if not rows:
            message = (
                tr("조건에 맞는 한도가 없습니다.")
                if self.usage_service or self.urgent_only
                else tr("데이터 없음")
            )
            self.label(self.grid, message, MUTED).grid(row=1, column=0, columnspan=5, pady=32)
        self.status.configure(text=tr("서비스 이름을 누르면 사용 기록이 열립니다.") if rows else "")
        self.scroller.after_idle(lambda cv=self.scroller: cv.yview_moveto(first))
        if self.chart:
            if not any(r[:2] == self.chart for r in rows):
                self.chart = None
            self.draw_chart(*(self.chart or ()))

    def draw_chart(self, key=None, name=None):
        for item in self.graph.winfo_children():
            item.destroy()
        self.chart = (key, name) if key else None
        if not key:
            return
        self.line(self.graph)
        head = self.frame(self.graph, pady=(4, 2))
        self.button(head, "×", self.draw_chart).pack(side="right")
        self.label(head, PROVIDER_BY_KEY[key].label + "  " + ui.window(name), INK, 10, True).pack(
            side="left"
        )
        if not self.cfg.get("history_enabled"):
            self.label(
                self.graph,
                tr("사용 기록을 켜면 그래프와 소진 예상 시각을 확인할 수 있습니다."),
                MUTED,
                9,
            ).pack(anchor="w")
            return
        for days, title in ((30, "최근 30일"), (7, "최근 7일"), (1, "최근 24시간")):

            def period(d=days):
                self.history_days = d
                self.draw_chart(key, name)

            self.button(head, tr(title), period, days == self.history_days).pack(side="right")
        try:
            points, eta = self.app.history.series(
                key, self.app.usage_scopes.get(key, ""), name, self.history_days
            )
        except (OSError, sqlite3.Error):
            self.label(self.graph, tr("작업 실패"), RISK).pack(anchor="w")
            return
        cv = tk.Canvas(self.graph, height=self.px(110), width=1, bg=PAPER, highlightthickness=0)
        cv.pack(fill="x")

        def plot(event):
            cv.delete("all")
            width, height = event.width, event.height
            left = self.px(50)
            end = time.time()
            span = self.history_days * 86400
            for y, text in ((10, "100%"), (height // 2, "50%"), (height - 12, "0%")):
                cv.create_text(left - 6, y, anchor="e", text=text, fill=MUTED)
                cv.create_line(left, y, width - 3, y, fill=RULE)
            prior = None
            for ts, pct, reset in points:
                x = left + (width - left - 5) * (1 - (end - ts) / span)
                y = height - 12 - (height - 22) * min(pct / 100, 1)
                if prior and prior[2] == reset:
                    cv.create_line(prior[0], prior[1], x, y, fill=ACCENT, width=2)
                cv.create_oval(x - 2, y - 2, x + 2, y + 2, fill=ACCENT, outline="")
                prior = (x, y, reset)

        cv.bind("<Configure>", plot)
        self.label(
            self.graph,
            tr("소진 예상 {time}", time=stamp_label(eta))
            if eta
            else tr("예측할 기록이 부족합니다."),
            MUTED,
            9,
        ).pack(anchor="w")

    def search(self, parent, name, draw):
        text = tk.StringVar(value=getattr(self, name))
        self.label(parent, tr("검색"), MUTED, 9).pack(side="left", padx=(0, 6))
        self.search_entry = ttk.Entry(parent, textvariable=text, width=17)
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))

        def change(*_):
            setattr(self, name, text.get())
            self.last = None
            draw()
            self.tree.yview_moveto(0)

        text.trace_add("write", change)

        def select_result(event):
            items = self.tree.get_children()
            if items:
                self.tree.selection_set(items[0])
                self.tree.focus(items[0])
                self.tree.see(items[0])
                self.tree.focus_set()
            return "break"

        self.search_entry.bind("<Down>", select_result)
        self.search_entry.bind("<Return>", select_result)

    def table(self, columns):
        box = tk.Frame(self.body, bg=PAPER)
        box.pack(fill="both", expand=True, pady=self.px(6))
        vs = ttk.Scrollbar(box)
        vs.pack(side="right", fill="y")
        hs = ttk.Scrollbar(box, orient="horizontal")
        hs.pack(side="bottom", fill="x")
        tree = ttk.Treeview(
            box,
            columns=[c[0] for c in columns],
            show="headings",
            height=3,
            selectmode="browse",
            style="Widget.Treeview",
            yscrollcommand=vs.set,
            xscrollcommand=hs.set,
        )
        tree.pack(fill="both", expand=True)
        vs.configure(command=tree.yview)
        hs.configure(command=tree.xview)
        for key, label, width in columns:
            tree.heading(key, text=tr(label))
            tree.column(
                key,
                width=self.px(width),
                minwidth=self.px(width),
                stretch=key in ("name", "title"),
                anchor="w" if width > 60 else "center",
            )
        for name, color in (("new", ACCENT), ("error", RISK), ("muted", MUTED)):
            tree.tag_configure(name, foreground=color)
        self.tree = tree

    def skills(self):
        top = self.frame(self.body)
        self.search(top, "skill_search", self.render_skills)
        clients = (tr("전체"), "Claude", "Codex")
        for attr, choices in (("client", clients), ("period", tuple(map(tr, PERIODS)))):
            combo = self.combo(top, state="readonly", values=choices, width=11)
            combo.pack(side="left", padx=3)
            combo.current(getattr(self, attr))

            def select(event, var=attr):
                setattr(self, var, event.widget.current())
                self.last = None
                self.render_skills()

            combo.bind("<<ComboboxSelected>>", select)
        self.button(top, tr("CSV 저장"), self.export, True).pack(side="right")
        footer = self.frame(self.body, "bottom")
        self.summary = self.label(footer, "", MUTED, 9)
        self.summary.pack(side="left")
        self.rescan_btn = self.button(
            footer, tr("집계 중" if self.busy else "기록 다시 집계"), self.rescan
        )
        self.rescan_btn.pack(side="right")
        self.desc = tk.Text(
            self.body,
            height=5,
            wrap="word",
            font=("맑은 고딕", 10),
            relief="flat",
            highlightbackground=RULE,
            highlightthickness=1,
            padx=9,
            pady=6,
            fg=INK,
        )
        self.desc.pack(side="bottom", fill="x", pady=5)
        self.desc.configure(state="disabled")
        cols = [
            ("client", "앱", 68),
            ("name", "스킬", 141),
            ("auto_count", "자동", 51),
            ("manual_count", "수동", 61),
            ("estimated_count", "추정", 47),
            ("total_count", "합계", 47),
            ("copies", "설치됨", 84),
            ("last_used", "마지막 실행", 112),
        ]
        self.table(cols)
        for key, _, _ in cols:

            def sort(k=key):
                self.skill_sort = (
                    k,
                    not self.skill_sort[1] if self.skill_sort[0] == k else k.endswith("count"),
                )
                self.last = None
                self.render_skills()

            self.tree.heading(key, command=sort)
        self.tree.bind("<<TreeviewSelect>>", self.skill_select)
        self.tree.bind("<Button-3>", self.skill_context)
        self.tree.bind("<Control-c>", self.copy_selection)
        self.render_skills()

    def render_skills(self):
        _, _, rows = self.app.skill_tracker.snapshot()
        signature = (tuple(tuple(r.values()) for r in rows), int(time.time() // 60))
        if self.last == signature:
            return
        self.last = signature
        if self.period:
            cutoff = (
                skill_tracker._start_of_today()
                if self.period == 1
                else (time.time() - (7 if self.period == 2 else 30) * 86400)
            )
            rows = skill_tracker.usage_rows(since=cutoff)
        key, descending = self.skill_sort
        client = ("", "claude", "codex")[self.client]
        filtered = [
            r
            for r in rows
            if (not client or r["client"] == client)
            and self.skill_search.casefold() in r["name"].casefold()
            and (not self.period or r["total_count"])
        ]
        filtered.sort(key=lambda r: r[key] or 0, reverse=descending)
        tree = self.tree
        previous = next(iter(tree.selection()), self.selections.get("스킬"))
        offset = tree.yview()[0]
        tree.delete(*tree.get_children())
        self.skill_rows = {}
        for r in filtered:
            iid = r["client"] + "|" + r["name"]
            self.skill_rows[iid] = r
            tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    r["client"].title(),
                    r["name"],
                    r["auto_count"],
                    r["manual_count"],
                    r["estimated_count"],
                    r["total_count"],
                    tr("설치됨" if r["copies"] else "기록만"),
                    stamp_label(r["last_used"]),
                ),
                tags=() if r["copies"] else ("muted",),
            )
        self.summary.configure(
            text=tr(
                "설치 {n}개   오늘 {today}회",
                n=sum(bool(r["copies"]) for r in filtered),
                today=sum(r["today_count"] for r in filtered),
            )
        )
        if filtered:
            chosen = previous if previous and tree.exists(previous) else tree.get_children()[0]
            tree.selection_set(chosen)
            tree.focus(chosen)
            tree.yview_moveto(offset)
        self.skill_select()

    def description(self, value):
        # Keep text selection and scroll position on periodic refreshes.
        if self.desc.get("1.0", "end-1c") == value:
            return
        self.desc.configure(state="normal")
        self.desc.delete("1.0", "end")
        self.desc.insert("end", value)
        self.desc.configure(state="disabled")

    def skill_select(self, event=None):
        if self.tab != "스킬":
            return
        sel = self.tree.selection()
        self.selected = None
        if not sel:
            self.description("")
            return
        client, name = sel[0].split("|", 1)
        tracker = self.app.skill_tracker
        original = tracker.describe(client, name)
        if not original:
            original = self.app.builtin_description(name) if ui.language == "ko" else ""
        text = original or tr("설명 없음")
        title = client.title() + "   " + name + "\n"
        key = (client, name, skill_tracker.desc_hash(original), ui.language)
        self.selected = key
        if (
            not original
            or not self.cfg.get("allow_translation", False)
            or self.app.already_local(original)
        ):
            self.description(title + text)
            return
        if key not in self.translation:
            cached = tracker.cached_ko(client, name, ui.language + original)
            if cached:
                self.translation[key] = cached
        if key in self.translation:
            self.description(title + self.translation[key])
            return
        self.description(title + tr("번역 중"))
        if key in self.pending:
            return
        self.pending.add(key)

        def translate():
            result = self.app.translate(original, key[-1])
            if result:
                tracker.store_ko(client, name, key[-1] + original, result)

            def done():
                self.pending.discard(key)
                self.translation[key] = result or original
                if self.tab == "스킬" and self.selected == key:
                    self.skill_select()

            self.completed.put(done)

        threading.Thread(target=translate, daemon=True).start()

    def copy_selection(self, event=None):
        if self.tree.selection():
            text = (
                self.tree.selection()[0].split("|", 1)[1]
                if self.tab == "스킬"
                else self.desc.get("1.0", "end-1c")
            )
            self.copy_text(text)
        return "break"

    def skill_context(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        client, name = iid.split("|", 1)
        menu = tk.Menu(self.win, tearoff=False)
        paths = self.app.skill_tracker.paths(client, name)
        for path in paths:
            folder = Path(path).parent

            def remove(directory=folder):
                if not messagebox.askyesno(
                    tr("휴지통으로 이동"),
                    tr("이 폴더를 휴지통으로 옮길까요?") + "\n\n" + str(directory),
                    parent=self.win,
                ):
                    return
                if not self.app.recycle_skill(directory):
                    messagebox.showerror(tr("스킬"), tr("작업 실패"), parent=self.win)
                self.app.inventory_wake.set()

            menu.add_command(
                label=tr("폴더 열기") + "   " + str(folder),
                command=lambda d=folder: os.startfile(d),
            )
            if self.app.can_recycle(folder):
                menu.add_command(label=tr("휴지통으로 이동") + "   " + str(folder), command=remove)
        if paths:
            menu.tk_popup(event.x_root, event.y_root)

    def export(self):
        path = filedialog.asksaveasfilename(
            parent=self.win, defaultextension=".csv", initialfile="skills.csv"
        )
        if path:
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow([self.tree.heading(k, "text") for k in self.tree["columns"]])
                    for iid in self.tree.get_children():
                        writer.writerow([csv_safe(v) for v in self.tree.item(iid, "values")])
            except OSError:
                messagebox.showerror(tr("CSV 저장"), tr("작업 실패"), parent=self.win)

    def rescan(self):
        if self.busy or not messagebox.askyesno(
            tr("기록 다시 집계"),
            tr("DB를 백업하고 남아 있는 Codex 기록을 다시 읽을까요?"),
            parent=self.win,
        ):
            return
        self.busy = True
        self.rescan_btn.configure(text=tr("집계 중"))

        def worker():
            try:
                count, backup = skill_tracker.rescan_codex()
                report = tr("기록 {n}건 추가", n=count) + "\n" + str(backup)
                self.app.inventory_wake.set()
            except Exception:
                report = tr("작업 실패")

            def done():
                self.busy = False
                if self.tab == "스킬":
                    self.rescan_btn.configure(text=tr("기록 다시 집계"))
                    messagebox.showinfo(tr("스킬"), report, parent=self.win)

            self.completed.put(done)

        threading.Thread(target=worker, daemon=True).start()

    def alerts(self):
        self.alert_revision = None
        self.displayed_alert = self.selections.get("알림")
        top = self.frame(self.body)
        self.search(top, "alert_search", self.render_alerts)

        def group():
            self.group = not self.group
            self.render_alerts()
            grouping.configure(fg=ACCENT if self.group else MUTED)

        grouping = self.button(top, tr("제목별 묶기"), group, self.group)
        grouping.pack(side="left")
        self.read_btn = self.button(
            top, tr("전체 읽음"), lambda: self.alert_action("read", self.matching_alerts)
        )
        self.read_btn.pack(side="left")
        self.clear_btn = self.button(top, tr("모두 지우기"), self.clear_alerts)
        self.clear_btn.pack(side="right")
        self.action_row = self.frame(self.body, "bottom")
        self.desc = tk.Text(
            self.body,
            height=5,
            wrap="word",
            font=("맑은 고딕", 10),
            relief="flat",
            highlightbackground=RULE,
            highlightthickness=1,
            padx=9,
            pady=6,
            fg=INK,
        )
        self.desc.pack(side="bottom", fill="x", pady=5)
        self.table([("flag", "알림", 83), ("title", "제목", 255), ("time", "받은 시각", 130)])
        self.tree.bind("<<TreeviewSelect>>", self.alert_select)
        self.tree.bind("<Control-c>", self.copy_selection)
        self.load_alerts(initial="알림" not in self.positions and not self.alert_search)

    def load_alerts(self, *, force=False, initial=False):
        self.alert_revision, rows = self.app.notifications.snapshot_since(
            self.alert_revision, force=force
        )
        if rows is not None:
            self.active_alerts = rows
            self.render_alerts(initial=initial)

    def render_alerts(self, *, initial=False):
        tree = self.tree
        old = next(iter(tree.selection()), self.displayed_alert)
        offset = tree.yview()[0]
        previous = tree.get_children()
        index = round(offset * len(previous))
        first = previous[index] if 0 < index < len(previous) else None
        tree.delete(*previous)
        self.alert_map = {}
        self.matching_alerts = matches = [
            r
            for r in self.active_alerts
            if self.alert_search.casefold() in (r["title"] + " " + r["body"]).casefold()
        ]
        self.read_btn.configure(
            text=tr("검색 결과 읽음") if self.alert_search else tr("전체 읽음"),
            state="normal" if any(not r["read"] for r in matches) else "disabled",
        )
        self.clear_btn.configure(
            text=tr("검색 결과 지우기") if self.alert_search else tr("모두 지우기"),
            state="normal" if matches else "disabled",
        )
        for group in group_alerts(matches, self.group):
            row = group[0]
            # A matching arrival can change the first item in a group. Keep the
            # open record as the target of individual actions until the user moves.
            if self.group and old:
                current = next((r for r in group if r["id"] == old), None)
                if current is not None:
                    group = [current] + [r for r in group if r is not current]
                    row = current
            iid = row["id"]
            self.alert_map[iid] = group
            title = row["title"] or row["body"]
            if len(group) > 1:
                title += f" ({len(group)})"
            flag = ("★ " if row["pinned"] else "") + (
                "● " if any(not r["read"] for r in group) else ""
            )
            status = row.get("status")
            flag += tr("성공") if status == "ok" else tr("실패") if status == "error" else ""
            tag = (
                "muted" if row["muted"] else "error" if status == "error" else "new" if flag else ""
            )
            tree.insert(
                "", "end", iid=iid, values=(flag, title, stamp_label(row["ts"])), tags=(tag,)
            )
        # Never read a row just because it arrived or a search hid the previous one.
        selected = old if old and tree.exists(old) else None
        if initial and matches and not old:
            selected = tree.get_children()[0]
        if selected:
            tree.selection_set(selected)
            tree.focus(selected)
        if first and tree.exists(first):
            offset = tree.index(first) / len(self.alert_map)
        tree.yview_moveto(offset)
        self.alert_select()

    def alert_select(self, event=None):
        if self.tab != "알림":
            return
        for item in self.action_row.winfo_children():
            item.destroy()
        selected = self.tree.selection()
        if not selected:
            self.displayed_alert = None
            self.description("")
            return
        group = self.alert_map[selected[0]]
        row = group[0]
        self.description(
            "\n\n".join(r["title"] + "  " + r["when"] + "\n" + r["body"] for r in group)
        )
        is_new_selection = self.displayed_alert != selected[0]
        self.displayed_alert = selected[0]
        if not row["read"] and is_new_selection:
            self.app.notifications.change("read", [row])
            row["read"] = True
            if all(r["read"] for r in group):
                self.tree.set(
                    selected[0], "flag", self.tree.set(selected[0], "flag").replace("● ", "")
                )
        options = [
            ("pin", "고정 해제" if row["pinned"] else "고정"),
            ("unread" if row["read"] else "read", "읽지 않음" if row["read"] else "읽음"),
            ("mute", "알림 켜기" if row["muted"] else "알림 끄기"),
            ("clear", "지우기"),
        ]
        for action, label in options:
            self.button(
                self.action_row, tr(label), lambda a=action: self.alert_action(a, [row])
            ).pack(side="left")

        self.button(self.action_row, tr("복사"), self.copy_selection).pack(side="left")
        target = notifications.run_target(row)
        if target and len(group) == 1:

            def launch():
                if messagebox.askokcancel(
                    tr("실행"), tr("아래 항목을 열까요?") + "\n\n" + str(target), parent=self.win
                ):
                    try:
                        os.startfile(target)
                    except OSError:
                        messagebox.showerror(tr("실행"), tr("작업 실패"), parent=self.win)

            self.button(self.action_row, tr("실행"), launch, True).pack(side="right")

    def alert_action(self, action, rows):
        if rows:
            self.app.notifications.change(action, rows)
            self.load_alerts()

    def clear_alerts(self):
        rows = list(self.matching_alerts)
        if rows and messagebox.askyesno(
            tr("검색 결과 지우기") if self.alert_search else tr("모두 지우기"),
            tr("알림 {n}건을 목록에서 지울까요?", n=len(rows)),
            parent=self.win,
        ):
            self.alert_action("clear", rows)

    def commit(self, **values):
        if not self.app.change_settings(values):
            messagebox.showerror(tr("설정"), tr("설정 저장 실패"), parent=self.win)
            return False
        return True

    def settings(self):
        area = self.scroll_area()

        def row():
            return self.frame(area, pady=self.px(4))

        def check(parent, key, text, default=False):
            v = tk.BooleanVar(value=bool(self.cfg.get(key, default)))

            def change():
                if not self.commit(**{key: v.get()}):
                    v.set(not v.get())

            box = tk.Checkbutton(
                parent,
                text=tr(text),
                variable=v,
                command=change,
                font=("맑은 고딕", 10),
                fg=INK,
                bg=PAPER,
                activebackground=PAPER,
            )
            box.pack(side="left", padx=(0, 10))
            return box

        line = row()
        self.label(line, tr("언어"), MUTED).pack(side="left", padx=(0, 6))
        lang = self.combo(line, values=list(ui.LANGUAGES.values()), state="readonly", width=11)
        lang.current(list(ui.LANGUAGES).index(ui.language))
        lang.pack(side="left")

        def switch(event):
            if self.commit(language=list(ui.LANGUAGES)[lang.current()]):
                self.show("설정")

        lang.bind("<<ComboboxSelected>>", switch)
        self.label(line, tr("글자 크기"), MUTED).pack(side="left", padx=(16, 6))
        size = self.combo(line, values=[9, 10, 11, 12], state="readonly", width=4)
        size.set(self.cfg.get("font_size", 10))
        size.pack(side="left")
        size.bind("<<ComboboxSelected>>", lambda e: self.commit(font_size=int(size.get())))
        check(line, "compact", "간략 표시")
        line = row()
        check(line, "usage_remaining", "잔여율 표시")
        check(line, "bar_locked", "바 위치 잠금 (클릭 통과)")
        check(line, "blink", "아이콘 깜빡임")
        self.line(area)
        check(row(), "history_enabled", "사용 기록 저장 (이 PC에 93일 보관)")
        line = row()
        self.destinations = {"alerts": line}
        self.label(line, tr("알림"), MUTED).pack(side="left", padx=(0, 10))

        def threshold(number, flag):
            values = set(self.cfg.get("thresholds", []))
            if flag.get():
                values.add(number)
            else:
                values.discard(number)
            if self.commit(thresholds=sorted(values)):
                self.show("설정")

        for number in (70, 90, 100):
            v = tk.BooleanVar(value=number in self.cfg.get("thresholds", []))
            tk.Checkbutton(
                line,
                text=f"{number}%",
                variable=v,
                bg=PAPER,
                fg=INK,
                command=lambda n=number, flag=v: threshold(n, flag),
            ).pack(side="left")
        check(line, "reset_alerts", "재설정 완료 알림")
        line = row()
        check(line, "quiet", "방해 금지")
        check(line, "quiet_fullscreen", "전체화면에서 알림 끄기", True)
        check(row(), "allow_translation", "스킬 설명을 Google 번역으로 전송")
        self.line(area)
        grid = self.frame(area, pady=6)
        self.destinations["connections"] = grid
        for i, (title, weight) in enumerate(
            zip(("서비스", "연동 상태", "표시", "연동", "순서"), (23, 30, 13, 14, 20))
        ):
            grid.columnconfigure(i, weight=weight, uniform="services")
            self.label(grid, tr(title), MUTED, 9).grid(row=0, column=i, sticky="w")
        order = list(
            dict.fromkeys(list(self.cfg.get("provider_order", [])) + [p.key for p in PROVIDERS])
        )

        def move(index, step):
            new = list(order)
            dst = index + step
            if 0 <= dst < len(order):
                new[index], new[dst] = new[dst], new[index]
                if self.commit(provider_order=new):
                    self.show("설정")

        def enable(key, field, var):
            hidden = set(self.cfg.get(field, []))
            if var.get():
                hidden.discard(key)
            else:
                hidden.add(key)
            if self.commit(**{field: sorted(hidden)}):
                self.show("설정")

        self.connection_labels = {}
        for i, k in enumerate(order, 1):
            self.label(grid, PROVIDER_BY_KEY[k].label, INK, 10, True).grid(
                row=i, column=0, sticky="w"
            )
            status = self.label(grid, "", MUTED, 9)
            status.grid(row=i, column=1, sticky="w")
            self.connection_labels[k] = status
            for j, field in enumerate(("hidden_usage_providers", "disabled_providers"), 2):
                v = tk.BooleanVar(value=k not in self.cfg.get(field, []))
                b = tk.Checkbutton(
                    grid,
                    bg=PAPER,
                    variable=v,
                    command=lambda key=k, f=field, var=v: enable(key, f, var),
                )
                b.grid(row=i, column=j, sticky="w")
            pos = tk.Frame(grid, bg=PAPER)
            pos.grid(row=i, column=4, sticky="w")
            for text, step in (("↑", -1), ("↓", 1)):
                self.button(pos, text, lambda idx=i - 1, s=step: move(idx, s), True).pack(
                    side="left"
                )
        self.connections()
        line = row()
        self.label(line, tr("계정"), MUTED).pack(side="left")
        self.button(line, tr("설정 내보내기"), lambda: self.port_settings(False)).pack(side="right")
        self.button(line, tr("설정 불러오기"), lambda: self.port_settings(True)).pack(side="right")
        for key in ("claude", "codex"):
            line = row()
            self.label(line, key.title(), width=10, anchor="w").pack(side="left")
            profiles = self.cfg.get(key + "_profiles", {})
            names = ["", *profiles.keys()]
            cur = self.cfg.get(key + "_active", "")
            choice = self.combo(
                line, values=[tr("기본 계정")] + names[1:], state="readonly", width=20
            )
            choice.current(names.index(cur) if cur in names else 0)
            choice.pack(side="left")

            def select(event, k=key, options=names):
                if self.commit(**{k + "_active": options[event.widget.current()]}):
                    self.show("설정")

            choice.bind("<<ComboboxSelected>>", select)
            self.button(line, tr("계정 추가"), lambda k=key: self.account(k), True).pack(
                side="left"
            )
            if cur:
                self.button(line, tr("연결 해제"), lambda k=key: self.account(k, True)).pack(
                    side="left"
                )
        labels = list(
            dict.fromkeys(
                [service + "|" + label for service, label, *_ in self.app.all_readings()]
                + list(self.cfg.get("hidden_windows", []))
            )
        )
        if labels:
            self.line(area)
            self.label(row(), tr("표시") + "   " + tr("한도"), MUTED, 9).pack(side="left")
            for k in labels:
                service, name = k.split("|", 1)
                v = tk.BooleanVar(value=k not in self.cfg.get("hidden_windows", []))
                tk.Checkbutton(
                    row(),
                    text=PROVIDER_BY_KEY[service].label + "   " + ui.window(name),
                    bg=PAPER,
                    fg=INK,
                    variable=v,
                    command=lambda val=v, id=k: enable(id, "hidden_windows", val),
                ).pack(side="left")

    def connections(self):
        for key, label in self.connection_labels.items():
            state = self.app.provider_status.get(key)
            if key in self.cfg.get("disabled_providers", []):
                state = "off"
            label.configure(
                text=tr(STATUS.get(state, "확인 중")), fg=ACCENT if state == "ok" else MUTED
            )

    def account(self, key, remove=False):
        field = key + "_profiles"
        profiles = dict(self.cfg.get(field, {}))
        if remove:
            if not messagebox.askyesno(
                tr("계정"), tr("선택한 계정 연결을 해제할까요?"), parent=self.win
            ):
                return
            profiles.pop(self.cfg.get(key + "_active"), None)
            name = ""
        else:
            title = tr("계정 이름")
            if key == "claude":
                title += "\n" + tr("클립보드에서 Claude 장수 토큰을 읽습니다.")
            name = simpledialog.askstring(tr("계정 추가"), title, parent=self.win)
            if not name:
                return
            name = name.strip()
            try:
                if not name or name in profiles or len(name) > 50:
                    raise ValueError()
                if key == "codex":
                    directory = filedialog.askdirectory(
                        parent=self.win, title=tr("인증 파일이 있는 폴더 선택")
                    )
                    if not directory:
                        return
                    if not (Path(directory) / "auth.json").is_file():
                        raise ValueError()
                    profiles[name] = directory
                else:
                    profiles[name] = base64.b64encode(self.app.profile_token()).decode("ascii")
            except (OSError, ValueError, tk.TclError):
                messagebox.showerror(
                    tr("계정"),
                    tr("이름이 중복되거나 인증 정보를 확인할 수 없습니다."),
                    parent=self.win,
                )
                return
        if self.commit(**{field: profiles, key + "_active": name}):
            self.show("설정")

    def port_settings(self, load):
        try:
            if load:
                filename = filedialog.askopenfilename(
                    parent=self.win, filetypes=[("JSON", "*.json")]
                )
                if not filename:
                    return
                payload = validate_options(
                    json.loads(Path(filename).read_text(encoding="utf-8-sig"))
                )
                if self.commit(**payload):
                    self.show("설정")
            else:
                filename = filedialog.asksaveasfilename(
                    parent=self.win, defaultextension=".json", initialfile="widget-settings.json"
                )
                if filename:
                    payload = {k: self.cfg[k] for k in OPTIONS if k in self.cfg}
                    payload.setdefault("language", ui.language)
                    Path(filename).write_text(
                        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
        except (ValueError, TypeError, OSError):
            messagebox.showerror(tr("설정"), tr("설정 파일을 확인해 주세요."), parent=self.win)
