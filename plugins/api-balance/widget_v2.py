# -*- coding: utf-8 -*-
"""Token Lens: a live usage and balance window docked to ChatGPT/Codex."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import copy
import json
import math
import os
import socket
import sys
import threading
import time
import traceback

import tkinter as tk
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from tkinter import messagebox, simpledialog

from PIL import Image, ImageDraw, ImageFont, ImageTk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import server  # noqa: E402
from widget_theme import (  # noqa: E402
    ACCENT_PANEL, BAD, BORDER, CARD_BORDER, CHART_ACTIVE, CHART_BASE, CHART_OUTLINE,
    CORAL, DIM, DISTRIBUTION_SECONDARY, DISTRIBUTION_TERTIARY, GOLD, INK, MINT,
    LENS, MUTED, ON_ACCENT, PALETTES, PANEL, PANEL_2, SWITCH_KNOB, TEXT, TEXTURE, TRANSPARENT,
)

CONFIG_PATH = server.CONFIG_PATH
LOG_PATH = os.path.join(server.DATA_DIR, "widget.log")
STATE_PATH = server.WIDGET_STATE
CONTROL_PORT = int(os.environ.get("API_BALANCE_WIDGET_PORT") or 49983)
PLUGIN_ID = "api-balance@local"

WIDTH, HEIGHT = 390, 660
COMPACT_WIDTH, COMPACT_HEIGHT = 118, 30
MARGIN = 16
EDGE = 7
SCALE = 2
CHART_LOG_RATIO = 100
CHART_MIN_BAR_HEIGHT = 3
COST_ALERT_THRESHOLD = {"CNY": 10, "USD": 1.5}
PANEL_RADIUS = 12
CONTROL_RADIUS = 8
PILL_RADIUS = None
FIELD_HEIGHT = 27
LEDGER_NUMBER_WIDTH = 116
SECRET_MASK = "●"

FONT_CN = "C:/Windows/Fonts/msyh.ttc"
FONT_CN_BOLD = "C:/Windows/Fonts/msyhbd.ttc"
FONT_NUM = FONT_CN
FONT_UI = "Microsoft YaHei UI"
# 只认 ChatGPT / Codex 主窗口。加上 codex-plus-plus.exe 会让它抢宿主：
# 它窗口更大时悬浮窗会跟着跑到 Codex++ 上并被抬到它前面。
HOST_PROCESSES = {"chatgpt.exe", "codex.exe"}

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
user32.GetAncestor.restype = ctypes.c_void_p
user32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
user32.GetWindow.restype = ctypes.c_void_p
user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_void_p
user32.SetWindowPos.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
]
user32.SetWindowPos.restype = ctypes.c_bool
try:
    winmm = ctypes.WinDLL("winmm")
except OSError:
    winmm = None

_FONTS = {}


def log_exc(text):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    except OSError:
        pass


def _font(size, bold=False, numeric=False):
    path = FONT_CN_BOLD if bold else FONT_NUM if numeric else FONT_CN
    key = (path, int(size))
    if key not in _FONTS:
        _FONTS[key] = ImageFont.truetype(path, max(6, int(size)))
    return _FONTS[key]


def _process_name(pid):
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _foreground_pid():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _rect(hwnd):
    box = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(box))
    return box.left, box.top, box.right, box.bottom


def find_host_hwnd():
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        left, top, right, bottom = _rect(hwnd)
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0:
            return True
        if user32.GetWindow(hwnd, 4) or not user32.GetWindowTextLengthW(hwnd):
            return True
        if int(user32.GetWindowLongPtrW(hwnd, -20) or 0) & 0x80:  # WS_EX_TOOLWINDOW
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if _process_name(pid.value).lower() in HOST_PROCESSES:
            found.append((width * height, hwnd))
        return True

    user32.EnumWindows(callback, 0)
    if not found:
        return None
    found.sort(reverse=True)
    return found[0][1]


def find_host_window():
    hwnd = find_host_hwnd()
    return _rect(hwnd) if hwnd else None


def host_alive(hwnd):
    return bool(user32.IsWindow(hwnd)) and bool(user32.IsWindowVisible(hwnd)) \
        and not user32.IsIconic(hwnd)


def read_config(*, strict=False):
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        ui = data.get("ui")
        if strict and ui is not None and not isinstance(ui, dict):
            raise ValueError("Expected a JSON object for ui")
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        if strict:
            raise
        return {}


def write_config(config):
    temp = CONFIG_PATH + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(config, handle, ensure_ascii=False, indent=2)
    os.replace(temp, CONFIG_PATH)


def write_state(payload):
    try:
        with open(STATE_PATH, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
    except OSError:
        pass


def plugin_enabled(path):
    try:
        import tomllib
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        entry = (data.get("plugins") or {}).get(PLUGIN_ID)
        if not isinstance(entry, dict):
            return False
        return bool(entry.get("enabled", False))
    except (OSError, ValueError):
        return None


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _short_tokens(value):
    value = _num(value)
    if value >= 100_000:
        return f"{value / 1_000_000:.1f}M"
    return f"{value / 1_000:.1f}K"


def _chart_ticks_label(value):
    if value >= 1_000:
        return _short_tokens(value)
    return f"{value:.1f}".removesuffix(".0")


def _cost_color(value, currency):
    return BAD if value > COST_ALERT_THRESHOLD.get(currency, 5) else TEXT


def _model_cost_shares(models):
    ranked = [(item, Decimal(str(item.get("cost") or 0))) for item in models]
    ranked.sort(key=lambda row: row[1], reverse=True)
    total = sum(cost for _, cost in ranked)
    if not total:
        return []
    rows = ranked[:4]
    if len(ranked) > 4:
        rest = ranked[4:]
        rows.append((
            {"model_name": "其他", "cost_known": all(item.get("cost_known", True) for item, _ in rest)},
            sum(cost for _, cost in rest),
        ))
    parts = [divmod(cost * 100, total) for _, cost in rows]
    shares = [int(whole) for whole, _ in parts]
    by_remainder = sorted(range(len(rows)), key=lambda idx: parts[idx][1], reverse=True)
    for idx in by_remainder[:100 - sum(shares)]:
        shares[idx] += 1
    return [(item, cost, share) for (item, cost), share in zip(rows, shares)]


def _short_model(name):
    if not name:
        return "未知模型"
    clean = name.split("/")[-1]
    replacements = (
        ("deepseek-", "DeepSeek "),
        ("kimi-", "Kimi "),
        ("glm-", "GLM "),
        ("qwen", "Qwen "),
    )
    for old, new in replacements:
        clean = clean.replace(old, new)
    return clean.replace("-1017", " 1017")


def _duration_short(seconds):
    seconds = max(0, int(_num(seconds, 0)))
    if seconds >= 3600:
        hours, minutes = divmod(seconds // 60, 60)
        return "%d小时%d分" % (hours, minutes) if minutes else "%d小时" % hours
    if seconds >= 60:
        return "%d分" % (seconds // 60)
    return "即将切换"


def _days_left(stamp):
    try:
        due = datetime.strptime(str(stamp)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    return (due - date.today()).days


class Widget:
    def __init__(self, control_socket, plugin_config=None):
        self._srv = control_socket
        self.plugin_config = plugin_config
        self._last_plugin_check = 0.0
        self._disabled_checks = 0
        self.config = read_config()
        self.ui = dict(self.config.get("ui") or {})
        self.theme = "light" if self.ui.get("theme") == "light" else "dark"
        self.follow = bool(self.ui.get("follow", True))
        self.refresh_sec = max(1.0, _num(self.ui.get("refresh_sec"), 2.0))
        self.balance_refresh_sec = max(3.0, _num(self.ui.get("balance_refresh_sec"), 8.0))
        self.texture = bool(self.ui.get("texture", True))
        self.compact = bool(self.ui.get("compact", False))
        saved_pos = self.ui.get("pos")
        saved_compact = self.ui.get("compact_pos")
        saved_pos = list(saved_pos) if isinstance(saved_pos, list) and len(saved_pos) == 2 else []
        saved_compact = (
            list(saved_compact)
            if isinstance(saved_compact, list) and len(saved_compact) == 2
            else []
        )
        self._has_saved_position = bool(saved_pos or saved_compact)
        self.compact_pos = saved_compact or (saved_pos if self.compact else [])
        self.position = (
            list(self.compact_pos or saved_pos) if self.compact else list(saved_pos)
        ) or [0, 0]
        self.view = self.ui.get("view") if self.ui.get("view") in (
            "overview", "conversations", "usage", "settings"
        ) else "overview"
        self.size = (COMPACT_WIDTH, COMPACT_HEIGHT) if self.compact else (WIDTH, HEIGHT)
        self.snapshot = {}
        self.last_data = {}
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as handle:
                cached = json.load(handle).get("data")
        except (OSError, ValueError):
            cached = None
        if (not server._is_codex_gateway() and isinstance(cached, dict)
                and cached.get("text") and cached.get("usage")):
            self.snapshot = cached
        self.last_error = ""
        self.busy = False
        self.fetching = False
        self._host_origin = None
        self._host_hwnd = None
        self._host_scan_at = 0.0
        self._last_z_order = 0.0
        self._front_pid = None
        self._front_name = ""
        self._tick_count = 0
        self._tick_window = time.monotonic()
        self._tick_hz = 0.0
        self._high_timer = False
        self._geom = None
        self._hits = []
        self._entries = {}
        self._settings_status = ""
        self._settings_status_color = MUTED
        self._refresh_status = ""
        self._refresh_job = None
        self.idle_enabled = False
        self.idle_windows = []
        self.idle_weekend = False
        self._idle_enabled_loaded_for = None
        self.idle_editor_open = False
        self._provider_menu = False
        self._model_prices = None
        self._time_pick = None
        self._time_hour = 0
        self._time_minute = 0
        self._press = None
        self._dragging = False
        self._drag_origin = None
        self._drag_win = None
        self._hold_job = None
        self._position_save_job = None
        self._hover_hit = ""

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Token Lens")
        icon = os.path.join(HERE, "icon.ico")
        if os.path.exists(icon):
            try:
                self.root.iconbitmap(icon)
            except tk.TclError:
                pass
        self.root.overrideredirect(True)
        try:
            # 工具窗口：不出现在任务栏和 Alt+Tab / 任务视图里
            self.root.attributes("-toolwindow", True)
        except tk.TclError:
            pass
        self.root.attributes("-topmost", False)
        self.root.configure(bg=TRANSPARENT)
        try:
            self.root.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            pass
        self._apply_alpha()

        self.canvas = tk.Canvas(
            self.root,
            width=self.size[0],
            height=self.size[1],
            bg=TRANSPARENT,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack()
        self.photo = None
        self._image_item = self.canvas.create_image(0, 0, anchor="nw")

        self._bind()
        self._build_menu()
        rect = find_host_window()
        if rect:
            target = (
                self.position
                if self._has_saved_position and not self.follow
                else self._default_position(rect)
            )
            display_position = self._clamp(target[0], target[1], rect)
            self.position = (
                list(target) if self.compact and not self.follow
                and self._has_saved_position
                else list(display_position)
            )
            if self.compact and (self.follow or not self._has_saved_position):
                self.compact_pos = list(self.position)
            self._host_origin = (rect[0], rect[1])
        else:
            display_position = self.position
        self._apply_geometry(*display_position)
        self._render()
        self.visible = bool(rect)
        if self.visible:
            self.root.deiconify()
        self._window_hwnd = user32.GetAncestor(self.root.winfo_id(), 2)
        threading.Thread(target=self._accept_loop, daemon=True).start()
        write_state({"running": True, "pid": os.getpid(), "visible": self.visible})
        self.root.after(220, self.tick)
        self.root.after(300, self.refresh)
        self.root.after(int(self.refresh_sec * 1000), self._periodic_refresh)

    # --------------------------------------------------------------- lifecycle

    def _accept_loop(self):
        while True:
            try:
                conn, _addr = self._srv.accept()
            except OSError:
                return
            with conn:
                try:
                    command = conn.recv(64).decode("utf-8", "replace").strip().lower()
                except OSError:
                    continue
                try:
                    if command == "ping":
                        conn.sendall(b"pong")
                    elif command == "visibility":
                        conn.sendall(self._visibility())
                    elif command == "quit":
                        conn.sendall(b"bye")
                        self.root.after(0, self.quit)
                    elif command == "refresh":
                        conn.sendall(b"ok")
                        self.root.after(0, lambda: self.refresh(force_balance=True))
                    elif command == "collapse":
                        conn.sendall(b"ok")
                        self.root.after(0, self.set_compact)
                    elif command == "expand":
                        conn.sendall(b"ok")
                        self.root.after(0, self.set_expanded)
                    elif command == "reload":
                        conn.sendall(b"ok")
                        self.root.after(120, self._reload)
                    elif command.startswith("view:"):
                        conn.sendall(b"ok")
                        view = command.split(":", 1)[1]
                        self.root.after(0, lambda v=view: self.set_view(v))
                    elif command == "status":
                        payload = json.dumps(self._state(), ensure_ascii=False).encode("utf-8")
                        conn.sendall(payload)
                    else:
                        conn.sendall(b"unknown")
                except OSError:
                    continue

    def _visibility(self):
        if not (host_alive(self._host_hwnd) or find_host_hwnd()):
            return b"no-host"
        if self.visible and user32.IsWindowVisible(self._window_hwnd):
            return b"visible"
        return b"hidden"

    def _state(self):
        host = find_host_window()
        return {
            "running": True,
            "pid": os.getpid(),
            "visible": self.visible,
            "compact": self.compact,
            "view": self.view,
            "busy": self.busy,
            "host": list(host) if host else [],
            "front": _process_name(_foreground_pid()),
            "tick_hz": round(self._tick_hz, 1),
            "last_error": self.last_error,
            "data": {} if self.last_data.get("gateway") or self.last_data.get("sub2api") else self.last_data,
        }

    def _reload(self):
        try:
            self._srv.close()
        except OSError:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        try:
            os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)] + sys.argv[1:])
        except OSError:
            log_exc(traceback.format_exc())

    # --------------------------------------------------------------- drawing
    @property
    def _colors(self):
        return PALETTES[self.theme]

    def _draw_image(self, width, height):
        w, h = width * SCALE, height * SCALE
        compact = width == COMPACT_WIDTH
        content = self._background(w, h, self.theme, self.texture and not compact).copy()
        d = ImageDraw.Draw(content)
        self._hits = []
        if compact:
            self._draw_compact(d, width, height)
        else:
            self._draw_header(d, width)
            if self.view == "settings" and getattr(self, "_model_prices", None):
                self._draw_model_prices(d, width, height)
            elif self.view == "settings" and self.idle_editor_open:
                self._draw_idle_editor(d, width, height)
                if self._time_pick:
                    self._draw_time_picker(d, width, height)
            elif self.view == "settings":
                self._draw_settings(d, width, height)
                if self._provider_menu:
                    self._draw_provider_menu(d, width, height)
            elif self.view == "usage":
                self._draw_usage(d, width, height)
            elif self.view == "conversations":
                self._draw_conversations(d, width, height)
            else:
                self._draw_overview(d, width, height)
            self._draw_nav(d, width, height)
        radius = CONTROL_RADIUS if compact else PANEL_RADIUS
        d.rounded_rectangle(
            [0, 0, w - 1, h - 1],
            radius=radius * SCALE,
            outline=self._colors[BORDER],
            width=max(1, int(CARD_BORDER * SCALE)),
        )
        # Apply the Windows color key after scaling so the corners stay transparent.
        mask = Image.new("L", (width, height), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            [0, 0, width - 1, height - 1], radius=radius, fill=255
        )
        image = Image.new("RGB", (width, height), TRANSPARENT)
        # Average the 2x pixels without bright or dark halos around high-contrast text.
        image.paste(content.resize((width, height), Image.Resampling.BOX), mask=mask)
        self.photo = ImageTk.PhotoImage(image)
        self.canvas.itemconfigure(self._image_item, image=self.photo)

    @staticmethod
    @lru_cache(maxsize=4)
    def _background(w, h, theme, texture):
        colors = PALETTES[theme]
        img = Image.new("RGB", (w, h), colors[INK])
        if texture:
            overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            for line_no in range(11):
                base_y = (h * (0.11 + line_no * 0.075))
                points = []
                for x in range(-20, w + 20, 6):
                    y = base_y + math.sin(x / (95 * SCALE) + line_no * 0.85) * (14 * SCALE)
                    y += math.sin(x / (41 * SCALE) + line_no) * (4 * SCALE)
                    points.append((x, y))
                od.line(points, fill=colors[TEXTURE], width=1)
            img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        return img

    def _rrect(self, d, x1, y1, x2, y2, radius, fill=None, outline=None, width=CARD_BORDER):
        colors = self._colors
        if radius is PILL_RADIUS:
            radius = min(x2 - x1, y2 - y1) / 2
        d.rounded_rectangle(
            [int(x1 * SCALE), int(y1 * SCALE), int(x2 * SCALE), int(y2 * SCALE)],
            radius=max(1, int(radius * SCALE)),
            fill=colors[fill] if fill else None,
            outline=colors[outline] if outline else None,
            width=max(1, int(width * SCALE)),
        )

    def _line(self, d, points, fill, width=1):
        d.line(
            [(int(x * SCALE), int(y * SCALE)) for x, y in points],
            fill=self._colors[fill],
            width=max(1, int(width * SCALE)),
        )

    def _dot(self, d, x, y, radius, fill, outline=None):
        colors = self._colors
        d.ellipse(
            [int(value * SCALE) for value in (x - radius, y - radius, x + radius, y + radius)],
            fill=colors[fill] if fill else None,
            outline=colors[outline] if outline else None,
            width=SCALE,
        )

    def _display_size(self, size):
        if self.compact:
            return size
        return min(13.5, max(10, size * 1.28)) if size < 12 else size

    def _text(self, d, x, y, value, size=11, color=TEXT, bold=False,
              numeric=False, anchor="lm"):
        size = self._display_size(size)
        d.text(
            (int(x * SCALE), int(y * SCALE)),
            str(value),
            font=_font(size * SCALE, bold=bold, numeric=numeric),
            fill=self._colors[color],
            anchor=anchor,
        )

    def _fit_text(self, value, max_width, size=11, bold=False, numeric=False):
        value = str(value)
        size = self._display_size(size)
        font = _font(size * SCALE, bold=bold, numeric=numeric)
        if font.getlength(value) <= max_width * SCALE:
            return value
        suffix = "…"
        while value and font.getlength(value + suffix) > max_width * SCALE:
            value = value[:-1]
        return value + suffix

    def _tracked_text(self, d, x, y, value, size=8, color=MUTED, gap=1.2):
        size = self._display_size(size)
        cursor = x
        font = _font(size * SCALE, bold=True)
        color = self._colors[color]
        for char in value:
            d.text((int(cursor * SCALE), int(y * SCALE)), char, font=font, fill=color, anchor="lm")
            cursor += font.getlength(char) / SCALE + gap

    def _hit(self, x1, y1, x2, y2, name):
        self._hits.append((x1, y1, x2, y2, name))

    def _icon_button(self, d, x, y, kind, name, active=False):
        hot = self._hover_hit == name
        color = CORAL if hot else TEXT if active else MUTED
        self._rrect(d, x - 14, y - 14, x + 14, y + 14, CONTROL_RADIUS,
                    fill=ACCENT_PANEL if hot else PANEL_2 if active else PANEL)
        if kind == "refresh":
            d.arc(
                [int((x - 6) * SCALE), int((y - 6) * SCALE),
                 int((x + 6) * SCALE), int((y + 6) * SCALE)],
                start=35,
                end=315,
                fill=self._colors[color],
                width=int(1.6 * SCALE),
            )
            d.polygon(
                [(int((x + 4.4) * SCALE), int((y - 7.4) * SCALE)),
                 (int((x + 8.0) * SCALE), int((y - 6.1) * SCALE)),
                 (int((x + 6.0) * SCALE), int((y - 2.8) * SCALE))],
                fill=self._colors[color],
            )
        elif kind == "collapse":
            self._line(d, [(x - 6, y - 4), (x, y + 2), (x + 6, y - 4)], color, 1.6)
        elif kind == "theme" and self.theme == "dark":
            self._dot(d, x, y, 3.5, None, outline=color)
            for step in range(8):
                angle = step * math.pi / 4
                dx, dy = math.cos(angle), math.sin(angle)
                self._line(d, [(x + dx * 6, y + dy * 6), (x + dx * 8, y + dy * 8)],
                           color)
        elif kind == "theme":
            self._dot(d, x, y, 7, color)
            self._dot(d, x + 3, y - 3, 6, ACCENT_PANEL if hot else PANEL)
        self._hit(x - 15, y - 15, x + 15, y + 15, name)

    def _draw_header(self, d, w):
        self._rrect(d, 17, 13, 43, 39, CONTROL_RADIUS, fill=ACCENT_PANEL)
        self._dot(d, 30, 26, 7, None, outline=CORAL)
        self._dot(d, 30, 26, 2, CORAL)
        self._tracked_text(d, 52, 26, "TOKEN LENS", 10, TEXT, 1.0)
        self._icon_button(d, w - 98, 26, "theme", "theme")
        self._icon_button(d, w - 64, 26, "refresh", "refresh", active=self.busy)
        self._icon_button(d, w - 30, 26, "collapse", "collapse")
        hint = {
            "theme": self._theme_label(),
            "refresh": "立即刷新",
            "collapse": "收起为小窗",
        }.get(self._hover_hit, "")
        if self._refresh_status:
            self._text(d, 18, 47, self._refresh_status, 7.5, BAD, bold=True)
        if hint:
            self._text(d, w - 18, 47, hint, 7.5, MUTED, anchor="rm")
        self._line(d, [(17, 56), (w - 17, 56)], BORDER, 0.7)

    def _draw_nav(self, d, w, h):
        y0 = h - 55
        self._rrect(d, 12, y0, w - 12, h - 8, PANEL_RADIUS, fill=PANEL, outline=BORDER)
        step = (w - 32) / 4
        tabs = (
            ("overview", "总览"),
            ("conversations", "对话"),
            ("usage", "用量"),
            ("settings", "设置"),
        )
        for idx, (name, label) in enumerate(tabs):
            left = 16 + idx * step
            x = left + step / 2
            hit = "tab:" + name
            active = self.view == name
            hot = self._hover_hit == hit
            color = CORAL if active else DIM
            surface = ACCENT_PANEL if active else PANEL_2 if hot else PANEL
            if active or hot:
                self._rrect(d, left + 2, y0 + 3, left + step - 2, h - 11, CONTROL_RADIUS, fill=surface)
            if active:
                self._rrect(d, x - 8, y0 + 4, x + 8, y0 + 6, PILL_RADIUS, fill=CORAL)
            # Align all four glyphs on the same 24 px canvas with a 1.5 px stroke.
            cy = y0 + 20
            stroke = 1.5
            if name == "overview":
                for dx, dy in ((-7, -7), (2, -7), (-7, 2), (2, 2)):
                    self._rrect(d, x + dx, cy + dy, x + dx + 5, cy + dy + 5, 1,
                                outline=color, width=stroke)
            elif name == "usage":
                for offset, height in ((-6, 7), (0, 14), (6, 10)):
                    xx = x + offset
                    self._line(d, [(xx, cy + 7), (xx, cy + 7 - height)], color, stroke)
            elif name == "conversations":
                self._rrect(d, x - 8, cy - 7, x + 8, cy + 4, 3, outline=color, width=stroke)
                self._line(d, [(x - 2, cy + 4), (x - 6, cy + 8), (x - 6, cy + 4)], color, stroke)
            else:
                for yy, dx in ((-6, -3), (0, 3), (6, -1)):
                    self._line(d, [(x - 8, cy + yy), (x + 8, cy + yy)], color, stroke)
                    self._rrect(d, x + dx - 2, cy + yy - 2, x + dx + 2, cy + yy + 2,
                                PILL_RADIUS, fill=surface, outline=color, width=stroke)
            self._text(d, x, y0 + 37, label, 8, color, bold=active, anchor="mm")
            self._hit(left, y0, left + step, h - 8, hit)

    def _balance(self, data=None):
        data = (self.snapshot or {}) if data is None else data
        relay = data.get("relay") or {}
        coupons = data.get("coupons") or []
        aliyun = data.get("aliyun") or {}
        if relay and relay.get("remaining") is not None:
            total = _num(relay.get("remaining"))
            granted = _num(relay.get("granted"), 0)
            return {
                "currency": relay.get("currency"),
                "total": total,
                "granted": granted,
                "label": "API 额度",
                "detail": relay.get("provider") or "中转站",
                "expiry": "",
                "ratio": (total / granted) if granted else None,
            }
        if coupons:
            total = sum(_num(item.get("balance")) for item in coupons)
            nominal = sum(_num(item.get("amount")) for item in coupons)
            expiries = [item.get("expiry") for item in coupons if item.get("expiry")]
            expiry = min(expiries) if expiries else ""
            student = any("学生" in (item.get("name") or "") for item in coupons)
            return {
                "currency": "CNY",
                "total": total,
                "granted": nominal,
                "label": "可用余额",
                "detail": ("学生券" if student else "代金券") + (
                    " · %d 张" % len(coupons) if len(coupons) > 1 else ""
                ),
                "expiry": expiry,
                "ratio": (total / nominal) if nominal else None,
            }
        if aliyun:
            total = _num(aliyun.get("available"), _num(aliyun.get("cash")))
            return {
                "currency": aliyun.get("currency"),
                "total": total,
                "granted": 0,
                "label": "账户余额",
                "detail": "阿里云",
                "expiry": "",
                "ratio": None,
            }
        return {
            "currency": None,
            "total": None,
            "granted": 0,
            "label": "可用余额",
            "detail": "尚未连接",
            "expiry": "",
            "ratio": None,
        }

    def _usage_parts(self):
        usage = (self.snapshot or {}).get("usage") or {}
        current = usage.get("current") or {}
        today = usage.get("today") or {}
        week = usage.get("week") or {}
        model = current.get("model") or ""
        if not model and not usage.get("tracked_thread"):
            for item in usage.get("recent_turns") or []:
                model = item.get("model") or ""
                if model:
                    break
        pricing = usage.get("pricing") or {}
        multiplier = _num(pricing.get("multiplier"), 1.0)
        return current, today, week, model, multiplier

    def _draw_overview(self, d, w, h):
        bal = self._balance()
        currency = server.ESTIMATED_COST_CURRENCY
        current, today, week, model, multiplier = self._usage_parts()
        current_tokens = (current.get("tokens") or {})
        today_tokens = (today.get("tokens") or {})
        x, right = 27, w - 27
        self._rrect(d, 14, 66, w - 14, 147, PANEL_RADIUS, fill=PANEL, outline=BORDER)
        self._text(d, x, 84, self._fit_text(bal["label"], w - 150, 10), 10, MUTED)
        if self.fetching:
            status, status_color = "刷新中", GOLD
        elif self.last_error or (bal["total"] is None and self.snapshot.get("errors")):
            status, status_color = "刷新失败", BAD
        elif bal["total"] is None:
            status, status_color = "未连接", DIM
        elif self.last_data:
            status, status_color = "已更新", MINT
        else:
            status, status_color = "上次余额", DIM
        self._text(d, right, 84, status, 8, status_color, bold=True, anchor="rm")

        amount, _, currency_label = server.format_money(bal["total"], bal["currency"]).partition(" ")
        label_width = _font(10 * SCALE).getlength(currency_label) / SCALE
        amount = self._fit_text(amount, right - x - label_width - 8, 25, numeric=True)
        self._text(d, x, 111, amount, 25, TEXT, bold=True, numeric=bool(currency_label))
        if currency_label:
            amount_width = _font(25 * SCALE, numeric=True).getlength(amount) / SCALE
            self._text(d, x + amount_width + 7, 109, currency_label, 10, DIM)
        expiry_days = _days_left(bal["expiry"]) if bal.get("expiry") else None
        expiry_text = ("剩 %d 天" % expiry_days) if expiry_days is not None and expiry_days >= 0 else ""
        detail = self._fit_text(bal["detail"], right - x - (72 if expiry_text else 0), 8)
        self._text(d, x, 130, detail, 8, MUTED)
        if expiry_text:
            self._text(d, right, 130, expiry_text, 8, DIM, anchor="rm")

        ratio = bal.get("ratio")
        if ratio is not None:
            fraction = max(0.0, min(1.0, ratio))
            self._rrect(d, x, 137, right, 141, 2, fill=PANEL_2)
            if fraction > 0:
                self._rrect(d, x, 137, x + max(4, (right - x) * fraction), 141, 2,
                            fill=CORAL)
            self._text(d, x, 143, "%d%% 可用" % round(fraction * 100), 7, DIM)
        pricing = ((self.snapshot or {}).get("usage") or {}).get("pricing") or {}
        group = pricing.get("profile_name") or ""
        right_hint = (group + " · " if group else "") + "倍率 %g×" % multiplier
        if pricing.get("profile_ambiguous"):
            right_hint = "请选择计价分组"
        self._text(d, right, 143, self._fit_text(right_hint, w - 132, 7),
                   7, DIM, anchor="rm")

        middle = w / 2
        current_hit, today_hit = "card:conversations", "card:usage"
        hot = self._hover_hit in (current_hit, today_hit)
        self._rrect(d, 14, 157, w - 14, 262, PANEL_RADIUS,
                    fill=PANEL_2 if hot else PANEL, outline=BORDER)
        self._rrect(d, 14, 157, 18, 262, 1.5, fill=LENS)
        tracked = ((self.snapshot or {}).get("usage") or {}).get("tracked_thread")
        self._text(d, 28, 177, "跟踪对话" if tracked else "本对话", 9, MUTED, bold=True)
        self._hit(14, 157, middle, 262, current_hit)
        current_known = current.get("cost") is not None and current.get("cost_known", False)
        current_cost = server.format_money(current["cost"], currency) if current_known else "未设价"
        self._text(d, 28, 211, current_cost, 27 if current_known else 16,
                   TEXT, bold=True, numeric=current_known)
        self._text(d, 29, 241, "%s tokens · %s 轮" % (
            _short_tokens(current_tokens.get("total_tokens")), current.get("turns") or 0
        ), 8, DIM)
        self._line(d, [(middle, 173), (middle, 246)], BORDER, 0.7)
        self._hit(middle, 157, w - 14, 262, today_hit)
        self._text(d, middle + 15, 177,
                   "今日" if today.get("cost_known", True) else "今日估算下限", 8, MUTED)
        today_cost = server.format_money(today.get("cost"), currency)
        today_known = today.get("cost") is not None
        self._text(d, middle + 15, 211, today_cost,
                   17 if today_known else 14, TEXT, bold=True, numeric=today_known)
        self._text(d, middle + 15, 241, "%s tok · %s 轮" % (
            _short_tokens(today_tokens.get("total_tokens")), today.get("turns") or 0
        ), 7, DIM)

        week_prefix = "" if week.get("cost_known", True) else "估算下限 "
        summary = _short_tokens((week.get("tokens") or {}).get("total_tokens")) + " tokens"
        if week.get("cost") is not None:
            summary += "  ·  " + week_prefix + server.format_money(week["cost"], currency)
        series = ((self.snapshot or {}).get("usage") or {}).get("series") or []
        self._draw_chart(d, 18, 279, w - 36, 94, series, "近 7 天", summary)

        self._line(d, [(18, 391), (w - 18, 391)], BORDER, 0.7)
        pricing = ((self.snapshot or {}).get("usage") or {}).get("pricing") or {}
        provider_label = (pricing.get("catalog") or {}).get("label") or ""
        self._text(d, 18, 408,
                   self._fit_text("当前模型" + (" · " + provider_label if provider_label else ""),
                                  200, 8),
                   8, MUTED)
        model_name = server.model_display_name(model) if model else "等待首轮对话"
        self._text(d, 18, 428, self._fit_text(model_name, 235, 13, bold=True),
                   13, TEXT, bold=True)
        configured = (pricing.get("models") or {}).get(model)
        official = pricing.get("current_entry") if pricing.get("provider") else None
        if pricing.get("current_source") == "idle":
            price_label, price_color = "闲时价", GOLD
        elif configured:
            price_label, price_color = "标准价", MUTED
        elif pricing.get("provider") == "custom":
            price_label, price_color = "自定义", GOLD
        elif official:
            price_label, price_color = "官方价", MUTED
        elif model in server.REFERENCE_PRICES:
            price_label, price_color = "参考价", MUTED
        else:
            price_label, price_color = "未设价", MUTED
        chip_w = 62
        self._rrect(d, w - 18 - chip_w, 414, w - 18, 432, PILL_RADIUS,
                    fill=PANEL_2, outline=BORDER, width=0.6)
        self._text(d, w - 18 - chip_w / 2.0, 423, price_label, 7.5,
                   price_color, anchor="mm")
        transition = pricing.get("idle_transition") or {}
        if transition:
            to_idle = transition.get("to") == "idle"
            hint = "距%s %s" % (
                "闲时" if to_idle else "忙时",
                _duration_short(transition.get("seconds")),
            )
            self._text(d, w - 18, 407, self._fit_text(hint, 140, 8.5),
                       8.5, GOLD if to_idle else DIM, anchor="rm")

        parts = (
            ("输入", current_tokens.get("input_tokens")),
            ("缓存", current_tokens.get("cached_input_tokens")),
            ("输出", current_tokens.get("output_tokens")),
        )
        for idx, (label, value) in enumerate(parts):
            px = 18 + idx * 119
            self._text(d, px, 451, label, 7.5, DIM)
            self._text(d, px + 29, 451, _short_tokens(value), 8.5, MUTED, numeric=True)

        self._line(d, [(18, 470), (w - 18, 470)], BORDER, 0.7)
        self._text(d, 18, 486, "最近轮次", 9, TEXT, bold=True)
        self._text(d, w - 18, 486, "费用均为估算", 7, DIM, anchor="rm")
        rows = ((self.snapshot or {}).get("usage") or {}).get("recent_turns") or []
        for idx, item in enumerate(rows[:2]):
            y = 509 + idx * 28
            at = item.get("at") or ""
            try:
                time_text = datetime.fromisoformat(at).strftime("%H:%M")
            except ValueError:
                time_text = "--:--"
            self._text(d, 18, y, time_text, 8, MUTED, numeric=True)
            label = _short_model(item.get("model"))
            if item.get("price_source") == "idle":
                label += " · 闲"
            self._text(d, 55, y, self._fit_text(label, 145, 8.5), 8.5, TEXT)
            usage = item.get("usage") or {}
            self._text(d, 250, y, _short_tokens(usage.get("total_tokens")) + " tok",
                       7.5, DIM, anchor="rm")
            cost = item.get("cost")
            cost_text = server.format_money(cost, currency) if cost is not None else "未设价"
            self._text(d, w - 18, y, cost_text, 8.5, CORAL if idx == 0 else MUTED,
                       numeric=cost is not None, anchor="rm")

    def _draw_chart(self, d, x, y, width, height, series, title, summary=""):
        days = series[-7:]
        days = [None] * (7 - len(days)) + days
        values = [max(0, int(_num(day.get("total_tokens")))) if day else 0 for day in days]
        maximum = max(values)
        minimum = min((value for value in values if value > 0), default=1)
        logarithmic = maximum > CHART_LOG_RATIO * minimum
        if logarithmic:
            title += "（对数刻度）"
            low = math.floor(math.log10(minimum))
            high = math.log10(maximum)
            fractions = [(math.log10(value) - low) / (high - low) if value else 0
                         for value in values]
            ticks = (10 ** low, 10 ** ((low + high) / 2), maximum)
        else:
            axis_max = max(2, maximum)
            fractions = [value / axis_max for value in values]
            ticks = (0, axis_max / 2, axis_max)

        self._text(d, x, y - 18, title, 10, TEXT, bold=True)
        title_width = _font(self._display_size(10) * SCALE, bold=True).getlength(title) / SCALE
        tick_labels = [_chart_ticks_label(value) for value in ticks]
        axis_font = _font(self._display_size(7) * SCALE, numeric=True)
        axis_right = x + max(axis_font.getlength(label) for label in tick_labels) / SCALE
        plot_left = axis_right + 6
        track_top, track_bottom = y + 15, y + height - 16
        plot_height = track_bottom - track_top
        for index, label in enumerate(tick_labels):
            yy = track_bottom - index * plot_height / 2
            self._line(d, [(plot_left, yy), (x + width, yy)], BORDER, 0.5)
            self._text(d, axis_right, yy, label, 7, DIM, numeric=True, anchor="rm")

        bar_w = 27
        step = (x + width - plot_left) / 7
        summary_color = MUTED
        for idx, (value, fraction) in enumerate(zip(values, fractions)):
            left = plot_left + step * idx
            cx = left + step / 2
            bx1 = cx - bar_w / 2.0
            bx2 = cx + bar_w / 2.0
            day = days[idx]
            hit = "chart:%d" % idx
            hot = bool(day) and self._hover_hit == hit
            recorded = bool(value or (day and day.get("turns")))
            if day:
                self._hit(left, y, left + step, y + height + 3, hit)
            if hot:
                date_label = day.get("label") or day.get("date") or ""
                detail = f"{value:,} tokens  ·  {day.get('turns') or 0} 轮" if recorded else "无记录"
                summary = f"{date_label}  ·  {detail}"
                summary_color = CORAL
            color = CHART_ACTIVE if idx == 6 else CHART_BASE
            if value:
                bar_top = track_bottom - max(CHART_MIN_BAR_HEIGHT, fraction * plot_height)
                self._rrect(d, bx1, bar_top, bx2, track_bottom, 4, fill=color)
                self._text(d, cx, bar_top - 7, _chart_ticks_label(value), 7, TEXT,
                           numeric=True, anchor="mm")
            elif recorded:
                self._rrect(d, bx1, track_bottom - 2, bx2, track_bottom, 1, fill=color)
            else:
                for row in range(track_top, track_bottom, 6):
                    for bx in (bx1, bx2):
                        self._line(d, [(bx, row), (bx, min(row + 3, track_bottom))], CHART_OUTLINE, 0.5)
                for bx in range(math.ceil(bx1), math.floor(bx2), 6):
                    for row in (track_top, track_bottom):
                        self._line(d, [(bx, row), (min(bx + 3, bx2), row)], CHART_OUTLINE, 0.5)
            label = "今" if idx == 6 else (day or {}).get("weekday", "")
            emphasized = recorded and (hot or idx == 6)
            label_color = DIM if not recorded else CORAL if emphasized else MUTED
            self._text(d, cx, y + height - 4, label, 7, label_color, bold=emphasized, anchor="mm")
        if summary:
            self._text(d, x + width, y - 18,
                       self._fit_text(summary, width - title_width - 10, 7.5),
                       7.5, summary_color, anchor="rm")

    def _draw_usage(self, d, w, h):
        current, today, week, model, multiplier = self._usage_parts()
        currency = server.ESTIMATED_COST_CURRENCY
        today_usage = today.get("tokens") or {}
        week_usage = week.get("tokens") or {}
        self._text(d, 18, 77, "用量", 17, TEXT, bold=True)
        self._text(d, 62, 79, "近 7 天 · %s 轮" % ((self.snapshot or {}).get("usage", {}).get("week", {}).get("turns") or 0),
                   8, DIM)
        self._text(d, 18, 108, "今日估算" if today.get("cost_known", True) else "今日估算下限", 8, MUTED)
        self._draw_usage_total(d, 18, 132, today.get("cost"), currency, w / 2 - 26)
        self._text(d, 18, 155, "%s tokens · %s 轮" % (
            _short_tokens(today_usage.get("total_tokens")), today.get("turns") or 0
        ), 8, MUTED)
        self._line(d, [(w / 2.0, 101), (w / 2.0, 158)], BORDER, 0.7)
        self._text(d, w / 2.0 + 16, 108, "本周估算" if week.get("cost_known", True) else "本周估算下限", 8, MUTED)
        self._draw_usage_total(d, w / 2 + 16, 132, week.get("cost"), currency, w / 2 - 34)
        self._text(d, w / 2.0 + 16, 155, "%s tokens · %s 轮" % (
            _short_tokens(week_usage.get("total_tokens")), week.get("turns") or 0
        ), 8, MUTED)
        self._line(d, [(18, 174), (w - 18, 174)], BORDER, 0.7)

        series = (self.snapshot.get("usage") or {}).get("series") or []
        self._draw_chart(d, 18, 212, w - 36, 128, series, "每日消耗")

        self._line(d, [(18, 356), (w - 18, 356)], BORDER, 0.7)
        self._text(d, 18, 374, "模型分布", 10, TEXT, bold=True)
        models = (self.snapshot.get("usage") or {}).get("models") or []
        shares = _model_cost_shares(models)
        if not shares:
            self._text(d, 18, 397, "暂无可分配费用", 8.5, DIM)
        else:
            self._text(d, w - 18, 374, "已知估费占比", 7.5, DIM, anchor="rm")
        colors = (CORAL, DISTRIBUTION_SECONDARY, DISTRIBUTION_TERTIARY)
        for idx, (item, cost, share) in enumerate(shares):
            y = 395 + idx * 22
            label = self._fit_text(item.get("model_name") or item.get("model"), w - 190, 8.5)
            self._text(d, 18, y, label, 8.5, TEXT)
            cost_text = server.format_money(cost, currency)
            if not item.get("cost_known", True):
                cost_text = "下限 " + cost_text if cost else "未设价"
            self._text(d, w - 18, y, cost_text, 7.5, MUTED,
                       numeric=item.get("cost_known", True), anchor="rm")
            self._text(d, w - 137, y, f"{share}%", 7.5, MUTED, numeric=True, anchor="rm")
            self._rrect(d, 18, y + 9, w - 18, y + 12, 1.5, fill=PANEL_2)
            if share:
                self._rrect(d, 18, y + 9, 18 + (w - 36) * share / 100, y + 12, 1.5,
                            fill=colors[min(idx, len(colors) - 1)])

        self._line(d, [(18, 506), (w - 18, 506)], BORDER, 0.7)
        self._text(d, 18, 524, "最近轮次", 10, TEXT, bold=True)
        self._text(d, w - 18, 524, "估费 × %.2f" % multiplier, 7.5, DIM, anchor="rm")
        rows = (self.snapshot.get("usage") or {}).get("recent_turns") or []
        for idx, item in enumerate(rows[:2]):
            y = 548 + idx * 34
            at = item.get("at") or ""
            try:
                time_text = datetime.fromisoformat(at).strftime("%m/%d %H:%M")
            except ValueError:
                time_text = "--"
            title = self._fit_text(item.get("title") or "未命名对话", w - 142, 8)
            self._text(d, 18, y, title, 8, TEXT)
            cost_text = (server.format_money(item["cost"], currency)
                         if item.get("cost") is not None else "未设价")
            self._text(d, w - 18, y, cost_text, 8, CORAL if item.get("cost") is not None else MUTED,
                       numeric=item.get("cost") is not None, anchor="rm")
            meta = "%s  ·  %s  ·  %s tok" % (
                time_text,
                _short_model(item.get("model")),
                _short_tokens((item.get("usage") or {}).get("total_tokens")),
            )
            if item.get("price_source") == "idle":
                meta += "  ·  闲时"
            if item.get("profile_name"):
                meta += "  ·  %s ×%g" % (item["profile_name"], item.get("multiplier", 1))
            self._text(d, 18, y + 14, self._fit_text(meta, w - 36, 7.5), 7.5, MUTED)

    def _draw_usage_total(self, d, x, y, cost, currency, width):
        text = server.format_money(cost, currency)
        if cost is None:
            self._text(d, x, y, text, 16, DIM, bold=True)
        else:
            size = 25
            text_width = _font(size * SCALE, numeric=True).getlength(text) / SCALE
            self._text(d, x, y, text, min(size, size * width / text_width), TEXT, bold=True, numeric=True)

    def _draw_conversations(self, d, w, h):
        usage = (self.snapshot or {}).get("usage") or {}
        threads = usage.get("threads") or []
        current = usage.get("current") or {}
        pricing = usage.get("pricing") or {}
        multiplier = _num(pricing.get("multiplier"), 1.0)
        self._text(d, 18, 77, "对话账本", 17, TEXT, bold=True)
        self._text(d, 94, 79, "最近 45 天 · %d 段" % len(threads), 8, DIM)
        tracked = usage.get("tracked_thread")
        if tracked:
            self._text(d, 18, 106, "跟踪对话" if current else "未找到跟踪对话", 7.2, MUTED)
            self._text(d, 105, 106, "恢复最近活动", 7.2, CORAL)
            self._hit(97, 94, 182, 116, "track_thread:")
        else:
            self._text(d, 18, 106, "最近活动", 7.2, MUTED)
        self._text(d, w - 18, 106, "× %.2f" % multiplier, 8, CORAL,
                   bold=True, numeric=True, anchor="rm")
        self._line(d, [(18, 120), (w - 18, 120)], BORDER, 0.7)

        if not threads:
            self._text(d, w / 2.0, 300, "还没有可读取的对话记录", 9, MUTED, anchor="mm")
            return
        visible = threads[:7]
        if tracked and current and current not in visible:
            visible = [current] + visible[:6]
        for idx, item in enumerate(visible):
            y = 135 + idx * 63
            thread_id = item.get("id")
            is_current = thread_id and thread_id == current.get("id")
            if is_current:
                self._rrect(d, 12, y - 12, w - 12, y + 46, PANEL_RADIUS,
                            fill=ACCENT_PANEL, outline=BORDER)
                self._rrect(d, 12, y - 12, 15, y + 46, 1.5, fill=CORAL)
            self._dot(d, 23, y + 6, 3, CORAL if is_current else DIM)
            title = self._fit_text(item.get("title") or "未命名对话", w - 64 - LEDGER_NUMBER_WIDTH, 9, bold=True)
            self._text(d, 34, y + 2, title, 9, TEXT, bold=True)
            token_count = (item.get("tokens") or {}).get("total_tokens") or 0
            model = _short_model(item.get("model"))
            meta = "%s  ·  %s tokens  ·  %s 轮" % (
                self._fit_text(model, 135, 7.2),
                _short_tokens(token_count),
                item.get("turns") or 0,
            )
            self._text(d, 34, y + 19, meta, 7.2, MUTED)
            try:
                stamp = datetime.fromisoformat(item.get("updated_at") or "")
                date_text = stamp.strftime("%m/%d %H:%M")
            except ValueError:
                date_text = "--"
            self._text(d, 34, y + 33, date_text, 6.8, DIM, numeric=True)
            cost = item.get("cost") if item.get("cost_known", True) else None
            if cost is not None:
                currency = server.ESTIMATED_COST_CURRENCY
                cost_text = server.format_money(cost, currency)
                cost_color = _cost_color(cost, currency)
            else:
                cost_text = "未设价"
                cost_color = MUTED
            self._text(d, w - 22, y + 5, cost_text, 12, cost_color,
                       bold=is_current, numeric=cost is not None, anchor="rm")
            self._text(d, w - 22, y + 24, _short_tokens(token_count) + " tok",
                       7.2, MUTED, numeric=True, anchor="rm")
            if thread_id:
                label = "跟踪中" if thread_id == tracked else "跟踪"
                self._text(d, w - 22, y + 39, label, 7.2, CORAL, anchor="rm")
                self._hit(16, y - 10, w - 16, y + 48, "track_thread:" + thread_id)

    def _entry_colors(self):
        colors = self._colors
        return {
            "bg": colors[PANEL_2],
            "fg": colors[TEXT],
            "insertbackground": colors[TEXT],
            "highlightbackground": colors[PANEL_2],
            "highlightcolor": colors[CORAL],
            "selectbackground": colors[CORAL],
            "selectforeground": colors[ON_ACCENT],
        }

    @staticmethod
    def _field_units(key):
        if key == "multiplier":
            return "", "×"
        if key.startswith(("price_", "idle_", "model_")):
            return "¥", "¥/M tok"
        return "", ""

    def _draw_field(self, d, key, x, y, width):
        prefix, suffix = self._field_units(key)
        self._rrect(d, x, y, x + width, y + FIELD_HEIGHT, CONTROL_RADIUS, fill=PANEL_2, outline=BORDER)
        if prefix:
            self._text(d, x + 6, y + FIELD_HEIGHT / 2, prefix, 7, DIM, numeric=True)
        if suffix:
            self._text(d, x + width - 6, y + FIELD_HEIGHT / 2, suffix, 7, DIM, numeric=True, anchor="rm")

    def _entry(self, key, x, y, width, value, secret=False):
        prefix, suffix = self._field_units(key)
        units_font = _font(self._display_size(7) * SCALE, numeric=True)
        left = 7 + (math.ceil(units_font.getlength(prefix) / SCALE) + 3 if prefix else 0)
        right = 7 + (math.ceil(units_font.getlength(suffix) / SCALE) + 3 if suffix else 0)
        font = (FONT_UI, 10)
        entry = tk.Entry(
            self.root,
            relief="flat",
            bd=0,
            highlightthickness=1,
            font=font,
            show=SECRET_MASK if secret else "",
            **self._entry_colors(),
        )
        entry.insert(0, "" if value is None else str(value))
        entry.place(x=x + left, y=y + 4, width=width - left - right, height=FIELD_HEIGHT - 8)
        if prefix:
            placeholder = tk.Label(entry, text="0.00", font=font, bg=self._colors[PANEL_2],
                                   fg=self._colors[DIM], bd=0, padx=0, pady=0)
            entry._placeholder = placeholder

            def show_placeholder(text):
                if text or entry.focus_get() is entry:
                    placeholder.place_forget()
                else:
                    placeholder.place(x=1, rely=0.5, anchor="w")
                return True

            entry.configure(validate="key", validatecommand=(entry.register(show_placeholder), "%P"))
            entry.bind("<FocusIn>", lambda _event: placeholder.place_forget())
            entry.bind("<FocusOut>", lambda _event: show_placeholder(entry.get()))
            placeholder.bind("<Button-1>", lambda _event: entry.focus_set())
            show_placeholder(entry.get())
        self._entries[key] = entry
        return entry

    def _clear_entries(self):
        for entry in self._entries.values():
            try:
                entry.destroy()
            except tk.TclError:
                pass
        self._entries = {}

    def _load_idle_editor(self, idle):
        windows = idle.get("windows")
        self.idle_windows = []
        if isinstance(windows, list):
            for window in windows:
                if not isinstance(window, dict):
                    continue
                start, end = window.get("start"), window.get("end")
                if server._clock_minutes(start) is not None \
                        and server._clock_minutes(end) is not None:
                    self.idle_windows.append([str(start), str(end)])
        elif idle.get("start") and idle.get("end"):
            self.idle_windows.append([str(idle["start"]), str(idle["end"])])
        self.idle_weekend = bool(idle.get("weekend_all_day"))
        self.idle_days = bool(idle.get("days"))

    def _idle_summary(self):
        parts = []
        compact = len(self.idle_windows) > 1
        for start, end in self.idle_windows:
            end = "24:00" if end == "00:00" else end
            if compact:
                start = start[:2] if start.endswith(":00") else start
                end = end[:2] if end.endswith(":00") else end
            parts.append("%s-%s" % (start, end))
        if self.idle_weekend:
            parts.append("周末")
        if getattr(self, "idle_days", False):
            parts.append("节假日")
        return " · ".join(parts) or "尚未设置时段"

    def _settings_values(self):
        cfg = read_config()
        relay = dict(cfg.get("relay") or {})
        gateway = server._is_codex_gateway()
        aliyun = dict(cfg.get("aliyun") or {})
        volcengine = dict(cfg.get("volcengine") or {})
        pricing = server._price_config(cfg)
        provider_key = pricing.get("provider") or ""
        credentials = (
            aliyun if provider_key == "dashscope"
            else volcengine if provider_key == "ark"
            else {}
        )
        _, _, _, model, _ = self._usage_parts()
        configured = (pricing.get("models") or {}).get(model) or {}
        official = (pricing.get("official") or {}).get(server._official_model_id(model, pricing)) or {}
        entry = official or configured
        idle = entry.get("idle") or {}
        official_idle = official.get("idle") or {}
        profile = pricing.get("profile") or {}
        idle_key = (model, provider_key, pricing.get("profile_key"), bool(official_idle),
                    (pricing.get("catalog") or {}).get("fetched_at"))
        if self._idle_enabled_loaded_for != idle_key:
            self.idle_enabled = True if official_idle else bool(idle.get("enabled", False))
            self._load_idle_editor(idle)
            self._idle_enabled_loaded_for = idle_key
        reference = (pricing.get("reference") or {}).get(model) or {}
        if gateway and provider_key == "custom":
            _, selected = server._selected_sub2api_profile(cfg.get("pricing") or {})
            effective = {
                "base_url": selected.get("base_url") or relay.get("base_url"),
                "api_key": selected.get("sub2api_key"),
            }
        elif gateway:
            effective = (cfg.get("deepseek") or {}) if provider_key == "deepseek" else {}
        else:
            effective = server.relay_config()
        base = effective.get("base_url") or ""
        key = effective.get("api_key") or ""
        values = {
            "relay_base": base,
            "relay_key": key,
            "access_id": credentials.get("access_key_id") or "",
            "access_secret": credentials.get("access_key_secret") or "",
            "credential_provider": provider_key if credentials or provider_key in ("dashscope", "ark") else "",
            "multiplier": pricing.get("manual_multiplier", 1.0),
            "auto_multiplier": pricing.get("auto_multiplier"),
            "quote_usd_to_cny": profile.get("quote_usd_to_cny", ""),
            "gateway": gateway,
            "price_input": entry.get("input", reference.get("input", "")),
            "price_cached": entry.get("cached", reference.get("cached", "")),
            "price_output": entry.get("output", reference.get("output", "")),
            "idle_input": idle.get("input", ""),
            "idle_cached": idle.get("cached", ""),
            "idle_output": idle.get("output", ""),
            "provider": pricing.get("catalog") or {},
            "provider_key": provider_key,
            "official": bool(official),
            "official_idle": bool(official_idle),
            "profile_key": pricing.get("profile_key") or "",
            "profile_ambiguous": pricing.get("profile_ambiguous", False),
            "profile_name": profile.get("name") or (
                "请选择分组" if pricing.get("profile_ambiguous") else server._url_host(base)
            ) or "未命名 API",
            "refresh_sec": int(self.refresh_sec),
            "balance_refresh_sec": (server.SUB2API_TTL if gateway and provider_key == "custom"
                                    else int(self.balance_refresh_sec)),
        }
        return values, model

    @staticmethod
    def _settings_layout(values, width):
        custom = values.get("provider_key") == "custom"
        credentials = values.get("credential_provider") in ("dashscope", "ark")
        gateway_official = values.get("gateway") and not custom
        dy = -76 if gateway_official else 0 if credentials else -22 if custom else -42
        fields = {}
        if custom:
            fields["profile_name"] = (145, 64, width - 251)
            fields["quote_usd_to_cny"] = (width - 80, 191, 62)
        if not gateway_official:
            fields["relay_base"] = (18, 111, width - 36)
            fields["relay_key"] = (18, 161, width - 96)
        elif not credentials:
            fields["relay_key"] = (18, 125, width - 36)
        if credentials:
            y = 125 if gateway_official else 211
            fields["access_id"] = (18, y, 168)
            fields["access_secret"] = (204, y, width - 222)
        for idx, key in enumerate(("multiplier", "price_input", "price_cached", "price_output")):
            x = 18 if idx % 2 == 0 else 204
            fields[key] = (x, 274 + dy + idx // 2 * 40, width - 222)
        for idx, key in enumerate(("idle_input", "idle_cached", "idle_output")):
            fields[key] = (18 + idx * 119, 436 + dy, 100)
        fields["refresh_sec"] = (18, 493 + dy, 168)
        fields["balance_refresh_sec"] = (204, 493 + dy, width - 222)
        return dy, fields

    def _sync_entries(self):
        if (self.compact or self.view != "settings" or self.idle_editor_open
                or self._provider_menu or getattr(self, "_model_prices", None)):
            return
        values, model = self._settings_values()
        key = (model, values.get("provider_key"), values.get("profile_key"),
               values.get("profile_name"), values.get("relay_base"),
               server._pricing_key_fingerprint(values.get("relay_base"), values.get("relay_key")),
               (values.get("provider") or {}).get("fetched_at"))
        if self._entries and getattr(self, "_entries_key", None) == key:
            return
        self._clear_entries()
        self._entries_key = key
        _, fields = self._settings_layout(values, WIDTH)
        for name, bounds in fields.items():
            entry = self._entry(name, *bounds, values.get(name, ""), secret=name in ("relay_key", "access_secret"))
            if values.get("gateway") and (
                name == "balance_refresh_sec" if values.get("provider_key") == "custom" else
                name == "multiplier" or name.startswith(("price_", "idle_"))
            ):
                entry.configure(state="readonly", readonlybackground=self._colors[PANEL_2])

    def _draw_settings(self, d, w, h):
        values, model = self._settings_values()
        catalog = values.get("provider") or {}
        credential_provider = values.get("credential_provider")
        show_credentials = credential_provider in ("dashscope", "ark")
        dy, fields = self._settings_layout(values, w)
        self._text(d, 18, 77, "设置", 17, TEXT, bold=True)
        is_custom = values.get("provider_key") == "custom"
        if is_custom:
            self._text(d, 62, 79, "分组名称", 7.5, DIM)
        else:
            tracked = ((self.snapshot or {}).get("usage") or {}).get("tracked_thread")
            model_text = ("跟踪 · " if tracked else "最近 · ") + server.model_display_name(model)
            self._text(d, 62, 79, self._fit_text(model_text, w - 158, 8),
                       8, DIM)
        if self._hover_hit == "profile_new":
            self._rrect(d, w - 88, 65, w - 18, 91, CONTROL_RADIUS, fill=PANEL_2)
        self._text(d, w - 53, 78, "+ 新建", 7.5, CORAL, bold=True, anchor="mm")
        self._hit(w - 88, 65, w - 18, 91, "profile_new")
        self._text(d, 18, 102, "数据源", 8, TEXT, bold=True)
        if "relay_base" in fields:
            self._text(d, 62, 103, "供应商 API 地址" if values.get("gateway") else "API 地址", 7.5, DIM)
            self._text(d, 18, 155, "API Key", 7.5, DIM)
            self._draw_key_actions(d, w)
        elif "relay_key" in fields:
            self._text(d, 18, 119, "DeepSeek 官方 API Key", 7.5, DIM)
        if show_credentials:
            label = "阿里云" if credential_provider == "dashscope" else "火山"
            y = fields["access_id"][1] - 6
            self._text(d, 18, y, "%s AK（查余额用）" % label, 7.5, DIM)
            self._text(d, 204, y, "%s SK（查余额用）" % label, 7.5, DIM)
        if is_custom:
            self._text(d, 18, 204, self._fit_text("当前模型 · " + (model or "尚未识别"),
                                               w - 178, 9), 9, TEXT)
            self._text(d, w - 88, 204, "1 USD = ¥", 8, DIM, anchor="rm")

        self._text(d, 18, 248 + dy, "计费", 8, CORAL, bold=True)
        if is_custom and values.get("profile_key"):
            self._rrect(d, w - 208, 240 + dy, w - 120, 258 + dy, CONTROL_RADIUS,
                        fill=PANEL_2, outline=BORDER, width=0.6)
            self._text(d, w - 164, 249 + dy, "模型价格", 7.5, TEXT,
                       bold=True, anchor="mm")
            self._hit(w - 208, 240 + dy, w - 120, 258 + dy, "model_prices")
        for x1, x2, label, color, name in (
            (w - 112, w - 62, "切换", MUTED, "price_provider"),
            (w - 56, w - 8, "查价格" if is_custom or not values.get("provider_key") else "同步",
             CORAL, "price_sync"),
        ):
            self._rrect(d, x1, 240 + dy, x2, 258 + dy, CONTROL_RADIUS,
                        fill=PANEL_2, outline=BORDER, width=0.6)
            self._text(d, (x1 + x2) / 2, 249 + dy, label, 7.5, color,
                       bold=True, anchor="mm")
            self._hit(x1, 240 + dy, x2, 258 + dy, name)
        for key, label in (("multiplier", "倍率"), ("price_input", "输入"),
                           ("price_cached", "缓存"), ("price_output", "输出"),
                           ("idle_input", "输入"), ("idle_cached", "缓存"), ("idle_output", "输出"),
                           ("refresh_sec", "用量刷新 (秒)"), ("balance_refresh_sec", "余额刷新 (秒)")):
            x, y, _ = fields[key]
            if key == "multiplier" and values.get("gateway") and is_custom:
                rate = values.get("auto_multiplier")
                label = "手填倍率（备用）" if rate is None else "自动 ×%g · 手填备用" % rate
                label = self._fit_text(label, fields[key][2], 7)
            elif key == "balance_refresh_sec" and values.get("gateway") and is_custom:
                label = "余额缓存 (秒)"
            self._text(d, x, y - 7, label, 7, DIM)
        for key, bounds in fields.items():
            self._draw_field(d, key, *bounds)
        stamp = ""
        try:
            stamp = datetime.fromisoformat(catalog.get("fetched_at") or "").strftime("%m-%d %H:%M")
        except ValueError:
            pass
        if values.get("provider_key") == "custom":
            source_text = "%s · 自定义价" % values.get("profile_name")
            source_color = GOLD
        elif catalog.get("label"):
            source_text = "%s 官方价%s" % (catalog["label"], (" · " + stamp) if stamp else "")
            source_color = MUTED
        else:
            source_text, source_color = "未识别平台 · 点此选择", CORAL
        self._text(d, 18, 352 + dy, self._fit_text(source_text, w - 36, 7.5),
                   7.5, source_color)
        self._hit(18, 343 + dy, w - 18, 362 + dy, "price_provider")

        self._text(d, 18, 370 + dy, "闲时价", 8, CORAL, bold=True)
        if values.get("provider_key") == "custom":
            idle_note = "自定义时段"
        elif values.get("official_idle"):
            idle_note = "官网有闲时价"
        elif values.get("official"):
            idle_note = "官网无闲时价"
        elif self.idle_windows:
            idle_note = "手动时段"
        else:
            idle_note = ""
        if idle_note:
            self._text(d, 62, 370 + dy, self._fit_text(idle_note, 228, 7),
                       7, GOLD if values.get("official_idle") else DIM)
        gateway_official = values.get("gateway") and not is_custom
        if not gateway_official:
            self._draw_mini_switch(d, 300, 370 + dy, "启用", self.idle_enabled, "idle_toggle")
        self._rrect(d, 18, 384 + dy, w - 18, 419 + dy, CONTROL_RADIUS,
                    fill=PANEL_2, outline=BORDER, width=0.6)
        idle_summary = self._idle_summary()
        if idle_summary == "尚未设置时段" and values.get("official") \
                and not values.get("official_idle"):
            idle_summary = "官网无闲时价" if gateway_official else "官网无闲时价 · 可手动设置"
        self._text(d, 30, 395 + dy, self._fit_text(idle_summary, w - 104, 8),
                   8, MUTED)
        if not gateway_official:
            self._text(d, w - 30, 395 + dy, "编辑", 8, CORAL, bold=True, anchor="rm")
            self._text(d, 30, 410 + dy, "可添加多段并设置周末全天", 7, DIM)
            self._hit(18, 384 + dy, w - 18, 419 + dy, "idle_edit")

        self._text(d, 18, 471 + dy, "刷新与交互", 8, CORAL, bold=True)
        self._draw_switch_row(d, 18, 535 + dy, "跟随 ChatGPT 窗口", self.follow, "follow")
        self._draw_switch_row(d, 204, 535 + dy, "背景纹理", self.texture, "texture")

        self._rrect(d, 18, 550 + dy, 126, 580 + dy, CONTROL_RADIUS,
                    fill=PANEL_2, outline=BORDER, width=0.6)
        self._text(d, 72, 565 + dy, "测试连接", 8.5, TEXT, bold=True, anchor="mm")
        self._hit(18, 550 + dy, 126, 580 + dy, "test")
        self._rrect(d, 136, 550 + dy, 244, 580 + dy, CONTROL_RADIUS, fill=CORAL)
        self._text(d, 190, 565 + dy, "保存设置", 8.5, ON_ACCENT, bold=True, anchor="mm")
        self._hit(136, 550 + dy, 244, 580 + dy, "save")
        if self._settings_status:
            self._text(d, 18, 594 + dy, self._fit_text(self._settings_status, w - 36, 7.5),
                       7.5, self._settings_status_color)

    def _draw_key_actions(self, d, width):
        for x, name, hint in ((width - 58, "key_visibility", "显示 / 隐藏"),
                              (width - 30, "key_copy", "复制")):
            y = 174
            hot = self._hover_hit == name
            color = CORAL if hot else MUTED
            self._rrect(d, x - 12, y - 12, x + 12, y + 12, CONTROL_RADIUS,
                        fill=ACCENT_PANEL if hot else PANEL_2, outline=BORDER)
            if name == "key_visibility":
                self._line(d, [(x - 7, y), (x - 3, y - 4), (x + 3, y - 4), (x + 7, y),
                               (x + 3, y + 4), (x - 3, y + 4), (x - 7, y)], color)
                self._rrect(d, x - 2, y - 2, x + 2, y + 2, PILL_RADIUS, outline=color, width=1)
            else:
                self._rrect(d, x - 6, y - 6, x + 3, y + 3, 2, outline=color, width=1)
                self._rrect(d, x - 2, y - 2, x + 7, y + 7, 2,
                            fill=ACCENT_PANEL if hot else PANEL_2, outline=color, width=1)
            if hot:
                self._text(d, x + 12, 155, hint, 7.5, DIM, anchor="rm")
            self._hit(x - 12, y - 12, x + 12, y + 12, name)

    def _draw_idle_editor(self, d, w, h):
        self._text(d, 18, 77, "闲时时段", 17, TEXT, bold=True)
        self._text(d, w - 18, 79, "返回设置", 8, CORAL, bold=True, anchor="rm")
        self._hit(w - 92, 64, w - 10, 94, "idle_back")
        self._text(d, 18, 99, "点开时间直接选择，可添加多段；结束 00:00 视为当天结束",
                   7, DIM)

        if not self.idle_windows:
            self._text(d, w / 2.0, 145, "还没有闲时时段", 9, MUTED, anchor="mm")
        for idx, (start, end) in enumerate(self.idle_windows[:6]):
            y = 120 + idx * 40
            self._rrect(d, 18, y, 108, y + 30, CONTROL_RADIUS, fill=PANEL_2,
                        outline=BORDER, width=0.6)
            self._text(d, 63, y + 15, start, 10, TEXT, numeric=True, anchor="mm")
            self._hit(18, y, 108, y + 30, "idle_time:%d:start" % idx)
            self._text(d, 118, y + 15, "至", 7.5, DIM, anchor="mm")
            self._rrect(d, 128, y, 218, y + 30, CONTROL_RADIUS, fill=PANEL_2,
                        outline=BORDER, width=0.6)
            end_label = "24:00" if end == "00:00" else end
            self._text(d, 173, y + 15, end_label, 10, TEXT, numeric=True, anchor="mm")
            self._hit(128, y, 218, y + 30, "idle_time:%d:end" % idx)
            self._rrect(d, w - 50, y, w - 18, y + 30, CONTROL_RADIUS, fill=PANEL_2,
                        outline=BORDER, width=0.6)
            center_x, center_y = w - 34, y + 15
            self._line(d, [(center_x - 5, center_y - 5), (center_x + 5, center_y + 5)],
                       MUTED, 1.4)
            self._line(d, [(center_x + 5, center_y - 5), (center_x - 5, center_y + 5)],
                       MUTED, 1.4)
            self._hit(w - 52, y - 2, w - 16, y + 32, "idle_del:%d" % idx)

        add_y = 190 if not self.idle_windows else 120 + min(6, len(self.idle_windows)) * 40
        if len(self.idle_windows) < 6:
            self._rrect(d, 18, add_y, 136, add_y + 32, CONTROL_RADIUS, fill=ACCENT_PANEL,
                        outline=BORDER, width=0.7)
            icon_x, icon_y = 42, add_y + 16
            self._line(d, [(icon_x - 5, icon_y), (icon_x + 5, icon_y)], CORAL, 1.4)
            self._line(d, [(icon_x, icon_y - 5), (icon_x, icon_y + 5)], CORAL, 1.4)
            self._text(d, 106, add_y + 16, "添加时段", 8, CORAL, bold=True, anchor="mm")
            self._hit(18, add_y, 136, add_y + 32, "idle_add")

        weekend_y = add_y + 54
        self._draw_switch_row(d, 18, weekend_y, "周末全天闲时", self.idle_weekend,
                              "idle_weekend")
        self._text(d, 18, weekend_y + 28, "周六、周日全天都按闲时单价计算",
                   7, DIM)

    def _draw_time_picker(self, d, w, h):
        index, kind = self._time_pick
        self._rrect(d, 22, 88, w - 22, 462, PANEL_RADIUS, fill=PANEL, outline=BORDER)
        title = "选择开始时间" if kind == "start" else "选择结束时间"
        self._text(d, 38, 112, title, 10, TEXT, bold=True)
        chosen = "%02d:%02d" % (self._time_hour, self._time_minute)
        self._text(d, w - 38, 112, chosen, 13, GOLD, bold=True, numeric=True, anchor="rm")
        self._text(d, 38, 142, "小时", 7.5, MUTED)
        for value in range(24):
            col, row = value % 6, value // 6
            x = 38 + col * 52
            y = 154 + row * 31
            selected = value == self._time_hour
            self._rrect(d, x, y, x + 44, y + 25, CONTROL_RADIUS,
                        fill=CORAL if selected else PANEL_2,
                        outline=None if selected else BORDER, width=0.6)
            self._text(d, x + 22, y + 12.5, "%02d" % value, 8.5,
                       ON_ACCENT if selected else TEXT, numeric=True, anchor="mm")
            self._hit(x, y, x + 44, y + 25, "tp_h:%d" % value)

        self._text(d, 38, 296, "分钟", 7.5, MUTED)
        for value in range(0, 60, 5):
            col, row = (value // 5) % 6, (value // 5) // 6
            x = 38 + col * 52
            y = 308 + row * 31
            selected = value == self._time_minute
            self._rrect(d, x, y, x + 44, y + 25, CONTROL_RADIUS,
                        fill=CORAL if selected else PANEL_2,
                        outline=None if selected else BORDER, width=0.6)
            self._text(d, x + 22, y + 12.5, "%02d" % value, 8.5,
                       ON_ACCENT if selected else TEXT, numeric=True, anchor="mm")
            self._hit(x, y, x + 44, y + 25, "tp_m:%d" % value)

        self._rrect(d, 38, 404, 166, 438, CONTROL_RADIUS, fill=PANEL_2, outline=BORDER, width=0.6)
        self._text(d, 102, 421, "取消", 8.5, MUTED, anchor="mm")
        self._hit(38, 404, 166, 438, "tp_cancel")
        self._rrect(d, 224, 404, w - 38, 438, CONTROL_RADIUS, fill=CORAL)
        self._text(d, (224 + w - 38) / 2.0, 421, "确定", 8.5, ON_ACCENT,
                   bold=True, anchor="mm")
        self._hit(224, 404, w - 38, 438, "tp_ok")

    def _draw_provider_menu(self, d, w, h):
        gateway = server._is_codex_gateway()
        self._hit(0, 56, w, h, "provider_close")
        self._rrect(d, 22, 88, w - 22, 480, PANEL_RADIUS, fill=PANEL, outline=BORDER)
        self._text(d, 38, 112, "聚合模式 · 供应商分组" if gateway else "计价平台", 10, TEXT, bold=True)
        self._text(d, 38, 132, "请选择 Codex++ 正在使用的分组" if gateway else
                   "自动识别，或手动使用自定义价", 7, DIM)
        cfg = read_config()
        pricing = cfg.get("pricing") or {}
        profiles = pricing.get("profiles") or {}
        options = [] if gateway else [("", "自动识别")]
        options += [
            ("dashscope", "阿里云百炼"),
            ("deepseek", "DeepSeek"),
            ("ark", "火山方舟"),
        ]
        options.extend(
            ("custom:" + host, profile.get("name") or host)
            for host, profile in profiles.items()
            if isinstance(profile, dict)
        )
        options.append(("custom:new", "＋ 新建计价分组"))
        pages = max(1, math.ceil(len(options) / 6))
        self._provider_page = max(0, min(getattr(self, "_provider_page", 0), pages - 1))
        effective = server._price_config(cfg)
        current = effective.get("provider") or ""
        current_profile = effective.get("profile_key") or ""
        for idx, (key, label) in enumerate(options[self._provider_page * 6:(self._provider_page + 1) * 6]):
            y = 144 + idx * 42
            custom_profile = key.startswith("custom:") and key != "custom:new"
            active = key == current or (
                current == "custom"
                and key == "custom:" + current_profile
            )
            self._rrect(d, 34, y, w - 34, y + 36, CONTROL_RADIUS,
                        fill=ACCENT_PANEL if active else PANEL_2,
                        outline=CORAL if active else BORDER,
                        width=1.0 if active else 0.6)
            self._text(d, 48, y + (11 if custom_profile else 18),
                       self._fit_text(label, 220 if custom_profile else 210, 9),
                       9, TEXT if active else MUTED, bold=active)
            if custom_profile:
                profile_key = key.split(":", 1)[1]
                profile = profiles[profile_key]
                rate = effective.get("auto_multiplier") if gateway and active else None
                rate_label = "自动 " if rate is not None else "手填 " if gateway else ""
                detail = "%s · %s×%g" % (
                    server._url_host(profile.get("base_url") or profile_key),
                    rate_label, _num(profile.get("multiplier"), 1) if rate is None else rate,
                )
                if gateway and not profile.get("sub2api_key"):
                    detail += " · 未填 Key"
                if active:
                    detail = "使用中 · " + detail
                self._text(d, 48, y + 27, self._fit_text(detail, 220, 6.5),
                           6.5, CORAL if active else DIM)
            elif active:
                self._text(d, w - 48, y + 18, "使用中", 7, CORAL,
                           bold=True, anchor="rm")
            self._hit(34, y, w - 34, y + 36, "provider_pick:" + key)
            if custom_profile:
                copy_x = w - 80
                self._rrect(d, copy_x - 6, y + 11, copy_x + 3, y + 21,
                            1, outline=MUTED, width=0.8)
                self._rrect(d, copy_x - 2, y + 15, copy_x + 7, y + 25,
                            1, fill=PANEL_2, outline=MUTED, width=0.8)
                self._hit(copy_x - 14, y + 4, copy_x + 14, y + 32,
                          "profile_copy:" + profile_key)
                trash_x, trash_y = w - 48, y + 18
                self._rrect(d, trash_x - 13, trash_y - 13, trash_x + 13, trash_y + 13,
                            CONTROL_RADIUS, fill=ACCENT_PANEL, outline=BORDER, width=0.6)
                self._line(d, [(trash_x - 4, trash_y - 4), (trash_x + 4, trash_y + 4)],
                           CORAL, 1.2)
                self._line(d, [(trash_x + 4, trash_y - 4), (trash_x - 4, trash_y + 4)],
                           CORAL, 1.2)
                self._hit(trash_x - 14, trash_y - 14, trash_x + 14, trash_y + 14,
                          "profile_delete:" + key.split(":", 1)[1])
        if pages > 1:
            for x, direction, target in ((118, -1, self._provider_page - 1),
                                         (w - 118, 1, self._provider_page + 1)):
                color = MUTED if 0 <= target < pages else BORDER
                self._line(d, [(x - direction * 3, 403), (x + direction * 3, 408),
                               (x - direction * 3, 413)], color, 1.2)
                if 0 <= target < pages:
                    self._hit(x - 16, 395, x + 16, 423, "provider_page:%d" % target)
            self._text(d, w / 2, 408, "%d / %d" % (self._provider_page + 1, pages),
                       7.5, MUTED, anchor="mm")
        self._rrect(d, 135, 434, w - 135, 466, CONTROL_RADIUS, fill=PANEL_2,
                    outline=BORDER, width=0.6)
        self._text(d, w / 2.0, 450, "取消", 8.5, MUTED, anchor="mm")
        self._hit(135, 434, w - 135, 466, "provider_close")

    def _model_price_profile(self):
        state = getattr(self, "_model_prices", None) or {}
        profile = ((read_config().get("pricing") or {}).get("profiles") or {}).get(state.get("profile_id"))
        return profile if isinstance(profile, dict) else None

    def _draw_model_prices(self, d, w, h):
        state = self._model_prices
        model = state.get("model") or ""
        if not model:
            pricing = server._price_config(read_config())
            profile_id = pricing.get("profile_key") or ""
            if profile_id != state["profile_id"]:
                state.update(profile_id=profile_id, page=0)
                self._settings_status = ""
        profile = self._model_price_profile()
        self._text(d, 18, 77, "编辑单价" if model else "模型价格", 17, TEXT, bold=True)
        self._text(d, w - 18, 79, "返回列表" if model else "返回设置", 8, CORAL,
                   bold=True, anchor="rm")
        self._hit(w - 106, 64, w - 10, 94, "model_prices_back")
        if profile is None:
            self._text(d, 18, 124, "该计价分组已删除" if model else "请先在设置中选择自定义计价分组",
                       11, BAD)
            return
        name = profile.get("name") or state["profile_id"]
        multiplier = _num(profile.get("multiplier"), 1)
        self._text(d, 18, 107, self._fit_text(name, w - 120, 10, bold=True),
                   10, TEXT, bold=True)
        self._text(d, w - 18, 107, "×%g" % multiplier, 10, GOLD, numeric=True, anchor="rm")
        host = server._url_host(profile.get("base_url") or state["profile_id"])
        self._text(d, 18, 128, self._fit_text(host, w - 36, 8), 8, MUTED)
        models = profile.get("models") or {}
        if model:
            entry = models.get(model)
            if not isinstance(entry, dict):
                self._text(d, 18, 174, "该模型已不存在", 11, BAD)
                return
            title = self._fit_text(model, w - 36, 11, bold=True)
            self._text(d, 18, 157, title, 11, TEXT, bold=True)
            if title != model:
                self._text(d, 18, 175, self._fit_text(model[len(title) - 1:], w - 36, 9),
                           9, MUTED)
            self._text(d, 18, 196, "标准单价 · ¥ / 百万 token · 倍率前", 8, CORAL)
            self._rrect(d, w - 81, 186, w - 18, 207, CONTROL_RADIUS,
                        fill=PANEL_2, outline=BORDER)
            self._text(d, w - 49, 196, "查价格", 8, CORAL, anchor="mm")
            self._hit(w - 81, 186, w - 18, 207, "model_price_lookup")
            for x, label in ((18, "输入"), (139, "缓存"), (260, "输出")):
                self._text(d, x, 220, label, 9, MUTED)
                self._draw_field(d, "model_price", x, 232, 112)
            idle = entry.get("idle")
            if isinstance(idle, dict):
                self._text(d, 18, 285, "闲时单价", 10, GOLD, bold=True)
                self._text(d, w - 18, 285, "已启用" if idle.get("enabled", True) else "已停用",
                           8, MUTED, anchor="rm")
                for x, label in ((18, "输入"), (139, "缓存"), (260, "输出")):
                    self._text(d, x, 309, label, 9, MUTED)
                    self._draw_field(d, "model_price", x, 321, 112)
                windows = ["%s-%s" % (window.get("start", ""), window.get("end", ""))
                           for window in idle.get("windows") or [] if isinstance(window, dict)]
                if not windows and idle.get("start") and idle.get("end"):
                    windows.append("%s-%s" % (idle["start"], idle["end"]))
                if idle.get("weekend_all_day"):
                    windows.append("周末全天")
                if idle.get("days"):
                    windows.append("指定日期")
                self._text(d, 18, 371, self._fit_text(" · ".join(windows), w - 36, 8), 8, MUTED)
            self._rrect(d, 18, 426, w - 18, 466, CONTROL_RADIUS, fill=CORAL)
            self._text(d, w / 2, 446, "保存单价", 10, ON_ACCENT, bold=True, anchor="mm")
            self._hit(18, 426, w - 18, 466, "model_price_save")
            self._rrect(d, 18, 484, w - 18, 518, CONTROL_RADIUS, fill=PANEL_2,
                        outline=BAD, width=0.6)
            self._text(d, w / 2, 501, "删除此模型定价", 10, BAD, anchor="mm")
            self._hit(18, 484, w - 18, 518, "model_price_delete")
        else:
            rows = sorted(((key, value) for key, value in models.items() if isinstance(value, dict)),
                          key=lambda item: item[0].casefold())
            self._text(d, 18, 150, "单价 ¥ / 百万 token · 倍率前", 8, MUTED)
            self._text(d, w - 18, 150, "%d 个模型" % len(rows), 8, MUTED, anchor="rm")
            self._line(d, [(18, 165), (w - 18, 165)], BORDER, 0.7)
            pages = max(1, math.ceil(len(rows) / 6))
            state["page"] = max(0, min(state.get("page", 0), pages - 1))
            if not rows:
                self._text(d, w / 2, 274, "暂无已保存模型", 11, MUTED, anchor="mm")
            for index, (key, entry) in enumerate(rows[state["page"] * 6:(state["page"] + 1) * 6]):
                y = 174 + index * 62
                self._text(d, 18, y + 11, self._fit_text(key, w - 66, 10, bold=True),
                           10, TEXT, bold=True)
                for row, price_entry in enumerate((entry, entry.get("idle"))):
                    if not isinstance(price_entry, dict):
                        continue
                    for x, label, price_key in ((18, "输入", "input"), (139, "缓存", "cached"),
                                                 (260, "输出", "output")):
                        value = server._num(price_entry.get(price_key))
                        price = "%g" % value if value is not None and math.isfinite(value) and value >= 0 else "--"
                        prefix = ("闲 " if price_entry.get("enabled", True) else "闲(停) ") if row else ""
                        text = prefix + label + " " + price
                        self._text(d, x, y + 30 + row * 16, self._fit_text(text, 111, 8),
                                   8, GOLD if row else MUTED)
                self._line(d, [(w - 28, y + 7), (w - 23, y + 12), (w - 28, y + 17)], MUTED, 1)
                self._line(d, [(18, y + 59), (w - 18, y + 59)], BORDER, 0.6)
                self._hit(12, y, w - 12, y + 58, "model_price_edit:" + key)
            if pages > 1:
                for x, direction, target in ((118, -1, state["page"] - 1), (w - 118, 1, state["page"] + 1)):
                    color = MUTED if 0 <= target < pages else BORDER
                    self._line(d, [(x - direction * 3, 558), (x + direction * 3, 563),
                                   (x - direction * 3, 568)], color, 1.2)
                    if 0 <= target < pages:
                        self._hit(x - 18, 550, x + 18, 579, "model_prices_page:%d" % target)
                self._text(d, w / 2, 563, "%d / %d" % (state["page"] + 1, pages),
                           8, MUTED, anchor="mm")
        if self._settings_status:
            self._text(d, 18, 550 if model else 593,
                       self._fit_text(self._settings_status, w - 36, 8),
                       8, self._settings_status_color)

    def _sync_model_price_entries(self):
        state = self._model_prices
        model = state.get("model") or ""
        entry = ((self._model_price_profile() or {}).get("models") or {}).get(model)
        if not model or not isinstance(entry, dict):
            self._clear_entries()
            return
        key = ("model_prices", state["profile_id"], model)
        if self._entries and getattr(self, "_entries_key", None) == key:
            return
        self._clear_entries()
        self._entries_key = key
        for x, price_key in ((18, "input"), (139, "cached"), (260, "output")):
            self._entry("model_" + price_key, x, 232, 112, entry.get(price_key, ""))
            if isinstance(entry.get("idle"), dict):
                self._entry("model_idle_" + price_key, x, 321, 112, entry["idle"].get(price_key, ""))

    def _save_model_prices(self):
        state = self._model_prices
        cfg = read_config()
        profiles = (cfg.get("pricing") or {}).get("profiles") or {}
        profile = profiles.get(state["profile_id"])
        model = state.get("model") or ""
        entry = ((profile or {}).get("models") or {}).get(model)
        if not isinstance(profile, dict) or not isinstance(entry, dict):
            self._settings_status = "分组或模型已删除，请返回列表"
            self._settings_status_color = BAD
            self._render()
            return
        updated = copy.deepcopy(entry)
        try:
            for prefix, target in (("model_", updated), ("model_idle_", updated.get("idle"))):
                if not isinstance(target, dict):
                    continue
                if prefix == "model_idle_" and not target.get("enabled", True) and all(
                    target.get(key) is None and not self._entry_value(prefix + key)
                    for key in ("input", "cached", "output")
                ):
                    continue
                for key in ("input", "cached", "output"):
                    value = float(self._entry_value(prefix + key))
                    if not math.isfinite(value) or value < 0:
                        raise ValueError
                    target[key] = value
        except ValueError:
            self._settings_status = "三项单价都需填写非负数字，免费请填 0"
            self._settings_status_color = BAD
            self._render()
            return
        profile["models"][model] = updated
        if self._commit_pricing(cfg, "已保存单价：%s" % model):
            state["model"] = ""
            self._clear_entries()
            self._render()

    def _delete_model_price(self):
        state = self._model_prices
        profile_id, model = state["profile_id"], state.get("model") or ""
        profile = self._model_price_profile()
        if not model or not isinstance(((profile or {}).get("models") or {}).get(model), dict):
            return
        if not messagebox.askyesno(
            "删除模型定价",
            "确定删除分组“%s”中模型“%s”的定价吗？\n"
            "该模型的标准价和闲时配置会一起移除，其他分组与 API Key 不受影响。"
            % (profile.get("name") or profile_id, model),
            icon="warning", default=messagebox.NO, parent=self.root,
        ):
            self._render()
            return
        # The modal runs a Tk event loop; reload to preserve changes made while it was open.
        cfg = read_config()
        profile = ((cfg.get("pricing") or {}).get("profiles") or {}).get(profile_id)
        models = (profile or {}).get("models") or {}
        if not isinstance(models.get(model), dict):
            self._settings_status = "分组或模型已删除，请返回列表"
            self._settings_status_color = BAD
            self._render()
            return
        del models[model]
        if self._commit_pricing(cfg, "已删除定价：%s" % model):
            state["model"] = ""
            self._clear_entries()
            self._render()

    def _draw_switch_row(self, d, x, y, label, enabled, name):
        self._text(d, x, y, label, 8, MUTED)
        track_color = CORAL if enabled else CHART_BASE
        self._rrect(d, x + 127, y - 8, x + 161, y + 8, PILL_RADIUS, fill=track_color,
                    outline=BORDER if not enabled else None, width=0.6)
        knob_x = x + 153 if enabled else x + 135
        self._dot(d, knob_x, y, 6, ON_ACCENT if enabled else SWITCH_KNOB)
        self._hit(x, y - 13, x + 166, y + 13, name)

    def _draw_mini_switch(self, d, x, y, label, enabled, name):
        self._text(d, x, y, label, 7.5, MUTED)
        self._rrect(d, x + 36, y - 8, x + 70, y + 8, PILL_RADIUS,
                    fill=CORAL if enabled else CHART_BASE,
                    outline=BORDER if not enabled else None, width=0.6)
        knob_x = x + 62 if enabled else x + 44
        self._dot(d, knob_x, y, 6, ON_ACCENT if enabled else SWITCH_KNOB)
        self._hit(x - 2, y - 10, x + 72, y + 10, name)

    def _draw_compact(self, d, w, h):
        hot = self._hover_hit == "expand"
        if hot:
            self._rrect(d, 1, 1, w - 2, h - 2, CONTROL_RADIUS, fill=ACCENT_PANEL)
        bal = self._balance()
        pricing = ((self.snapshot or {}).get("usage") or {}).get("pricing") or {}
        source = pricing.get("current_source")
        entry = pricing.get("current_entry") or {}
        if source == "idle":
            mode, mode_color = "闲价", GOLD
        elif (entry.get("idle") or {}).get("enabled", False):
            mode, mode_color = "忙价", MUTED
        elif source in ("configured", "reference", "official"):
            mode, mode_color = "标准", MUTED
        else:
            mode, mode_color = "未设", DIM
        if pricing.get("profile_ambiguous"):
            mode, mode_color = "选组", GOLD
        group = pricing.get("profile_name") or ""
        cy = h / 2.0
        amount, _, currency_label = server.format_money(bal["total"], bal["currency"]).partition(" ")
        y = 9 if group else cy
        amount_right = w - 8
        if currency_label:
            self._text(d, amount_right, y, currency_label, 8.5, DIM, anchor="rm")
            amount_right -= _font(8.5 * SCALE).getlength(currency_label) / SCALE + 4
        amount = self._fit_text(amount, amount_right - 35, 10.5, numeric=bool(currency_label))
        self._text(d, 8, y, mode, 8.5, mode_color)
        self._text(d, amount_right, y, amount, 10.5, CORAL if hot else TEXT,
                   numeric=bool(currency_label), anchor="rm")
        if group:
            ratio = "×%g" % _num(pricing.get("multiplier"), 1)
            ratio = self._fit_text(ratio, w - 50, 9, numeric=True)
            ratio_width = _font(9 * SCALE, numeric=True).getlength(ratio) / SCALE
            self._text(d, 8, 23, self._fit_text(group, w - 21 - ratio_width, 9, bold=True),
                       9, TEXT, bold=True)
            self._text(d, w - 8, 23, ratio, 9, MUTED, numeric=True, anchor="rm")
        self._hit(0, 0, w, h, "expand")

    # --------------------------------------------------------------- rendering
    def _render(self):
        try:
            width, height = self.size
            self._draw_image(width, height)
            if not self.compact and self.view == "settings" and getattr(self, "_model_prices", None):
                self._sync_model_price_entries()
            elif (not self.compact and self.view == "settings"
                    and not self.idle_editor_open and not self._provider_menu):
                self._sync_entries()
            else:
                self._clear_entries()
        except Exception:  # noqa: BLE001
            log_exc(traceback.format_exc())

    def _apply_geometry(self, x, y):
        width, height = self.size
        self.root.geometry("%dx%d+%d+%d" % (width, height, int(x), int(y)))
        self.canvas.configure(width=width, height=height)
        self._geom = (int(x), int(y))

    def _apply_alpha(self):
        try:
            self.root.attributes("-alpha", 0.94 if self.compact else 1.0)
        except tk.TclError:
            pass

    def _schedule_position_save(self):
        if self._position_save_job is None:
            self._position_save_job = self.root.after(350, self._save_position_now)

    def _save_position_now(self):
        self._position_save_job = None
        if not self._dragging:
            self._persist_ui()

    def set_compact(self):
        if self.compact:
            return
        expanded_x, expanded_y = self.position
        target = self.compact_pos or [
            expanded_x + WIDTH - COMPACT_WIDTH,
            expanded_y,
        ]
        self.compact = True
        self.size = (COMPACT_WIDTH, COMPACT_HEIGHT)
        self._hover_hit = ""
        self.idle_editor_open = False
        self._provider_menu = False
        self._model_prices = None
        self._time_pick = None
        self._apply_alpha()
        self._clear_entries()
        self.root.geometry("%dx%d" % self.size)
        x, y = self._clamp(target[0], target[1], find_host_window())
        self.position = [x, y]
        self.compact_pos = list(self.position)
        self._apply_geometry(x, y)
        self._render()
        self._persist_ui()

    def set_expanded(self):
        if not self.compact:
            return
        self.compact_pos = list(self.position)
        target_x = self.position[0] + COMPACT_WIDTH - WIDTH
        target_y = self.position[1]
        self.compact = False
        self.size = (WIDTH, HEIGHT)
        self._hover_hit = ""
        self._apply_alpha()
        self.root.geometry("%dx%d" % self.size)
        x, y = self._clamp(target_x, target_y, find_host_window())
        self.position = [x, y]
        self._apply_geometry(x, y)
        self._render()
        self._persist_ui()

    def set_view(self, view):
        if view not in ("overview", "conversations", "usage", "settings"):
            return
        self.view = view
        self._hover_hit = ""
        self.idle_editor_open = False
        self._provider_menu = False
        self._model_prices = None
        self._time_pick = None
        self._clear_entries()
        self._render()
        self._persist_ui()

    # --------------------------------------------------------------- interaction
    def _bind(self):
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._menu)
        self.canvas.bind("<Motion>", self._on_hover)
        self.canvas.bind("<Leave>", lambda _e: self._set_hover(""))

    def _build_menu(self):
        self.menu = tk.Menu(self.root, tearoff=0, bd=0)
        self.follow_var = tk.BooleanVar(value=self.follow)
        self.menu.add_command(command=self._toggle_theme)
        self.menu.add_command(label="立即刷新", command=lambda: self.refresh(force_balance=True))
        self.menu.add_command(label="设置", command=lambda: self.set_view("settings"))
        self.menu.add_command(label="小窗 / 全窗", command=self.toggle_compact)
        self.menu.add_checkbutton(
            label="跟随 ChatGPT 窗口", variable=self.follow_var, command=self._toggle_follow
        )
        self.menu.add_command(label="重新加载界面", command=self._reload)
        self.menu.add_separator()
        self.menu.add_command(label="退出", command=self.quit)
        self._style_menu()

    def _theme_label(self):
        return "切换到日间主题" if self.theme == "dark" else "切换到夜间主题"

    def _style_menu(self):
        colors = self._colors
        self.menu.configure(bg=colors[PANEL], fg=colors[TEXT],
                            activebackground=colors[CORAL], activeforeground=colors[ON_ACCENT])
        self.menu.entryconfigure(0, label=self._theme_label())

    def _toggle_theme(self):
        theme = "light" if self.theme == "dark" else "dark"
        try:
            cfg = read_config(strict=True)
            cfg["ui"] = dict(cfg.get("ui") or {}, theme=theme)
            write_config(cfg)
        except (OSError, ValueError):
            messagebox.showerror("Token Lens", "无法保存主题设置。", parent=self.root)
            return
        self.config = cfg
        self.theme = theme
        self._style_menu()
        for entry in self._entries.values():
            entry.configure(**self._entry_colors())
            placeholder = getattr(entry, "_placeholder", None)
            if placeholder is not None:
                placeholder.configure(bg=self._colors[PANEL_2], fg=self._colors[DIM])
        self._render()

    def _toggle_follow(self):
        self.follow = bool(self.follow_var.get())
        self._persist_ui()
        self._render()

    def toggle_compact(self):
        if self.compact:
            self.set_expanded()
        else:
            self.set_compact()

    def _hit_at(self, x, y):
        for x1, y1, x2, y2, name in reversed(self._hits):
            if x1 <= x <= x2 and y1 <= y <= y2:
                return name
        return ""

    def _on_hover(self, event):
        self._set_hover(self._hit_at(event.x, event.y))

    def _set_hover(self, hit):
        if self._dragging:
            return
        chart = hit.startswith("chart:")
        self.canvas.configure(cursor="hand2" if hit and not chart else "")
        visible = hit if chart or hit.startswith(("tab:", "card:")) or hit in (
            "theme", "refresh", "collapse", "expand", "profile_new", "key_visibility", "key_copy"
        ) else ""
        if visible != self._hover_hit:
            self._hover_hit = visible
            self._render()

    def _on_press(self, event):
        hit = self._hit_at(event.x, event.y)
        self._press = (event.x_root, event.y_root, event.x, event.y, hit, time.monotonic())
        self._drag_win = (self.root.winfo_x(), self.root.winfo_y())
        self._dragging = False
        if self._hold_job:
            try:
                self.root.after_cancel(self._hold_job)
            except tk.TclError:
                pass
        self._hold_job = self.root.after(240, self._begin_drag)

    def _begin_drag(self):
        self._hold_job = None
        if not self._press or self._dragging:
            return
        self._dragging = True
        self._drag_origin = (self._press[0], self._press[1])
        if self.follow:
            self.follow = False
            self.follow_var.set(False)
        self.canvas.configure(cursor="fleur")

    def _on_motion(self, event):
        if not self._dragging:
            if not self._press:
                return
            if math.hypot(event.x_root - self._press[0], event.y_root - self._press[1]) < 4:
                return
            if self._hold_job:
                try:
                    self.root.after_cancel(self._hold_job)
                except tk.TclError:
                    pass
                self._hold_job = None
            self._begin_drag()
        dx = event.x_root - self._drag_origin[0]
        dy = event.y_root - self._drag_origin[1]
        x, y = self._clamp(self._drag_win[0] + dx, self._drag_win[1] + dy,
                           find_host_window())
        self.position = [x, y]
        self._apply_geometry(x, y)

    def _on_release(self, event):
        if self._hold_job:
            try:
                self.root.after_cancel(self._hold_job)
            except tk.TclError:
                pass
            self._hold_job = None
        if self._dragging:
            self._dragging = False
            self.canvas.configure(cursor="")
            self.position = list(self._clamp(self.root.winfo_x(), self.root.winfo_y(),
                                             find_host_window()))
            self._apply_geometry(*self.position)
            if self.compact:
                self.compact_pos = list(self.position)
            self._persist_ui()
        elif self._press:
            _rx, _ry, px, py, hit, _started = self._press
            if hit and hit == self._hit_at(event.x, event.y):
                self._invoke(hit)
        self._press = None

    def _commit_pricing(self, cfg, message):
        try:
            write_config(cfg)
        except OSError as exc:
            self._settings_status = "写入失败：%s" % exc
            self._settings_status_color = BAD
            self._render()
            return False
        self._provider_menu = False
        self._entries_key = None
        self._idle_enabled_loaded_for = None
        self._pending_base = ""
        self._clear_entries()
        self._settings_status = message
        self._settings_status_color = TEXT
        if server._is_codex_gateway():
            self._invalidate_sub2api_balance()
        snapshot = getattr(self, "snapshot", None)
        if snapshot and snapshot.get("usage"):
            pricing = server._price_config(cfg)
            model = (snapshot["usage"].get("current") or {}).get("model") or ""
            snapshot["usage"]["pricing"] = server._pricing_summary(
                pricing, model, datetime.now().astimezone()
            )
        self._render()
        if not getattr(self, "_sub2api_refresh_pending", False):
            self.refresh()
        return True

    def _create_profile(self, source_key=""):
        name = simpledialog.askstring(
            "复制计价分组" if source_key else "新建计价分组",
            "分组名称，例如：示例 API · 优惠组",
            parent=self.root,
        )
        if not name or not name.strip():
            self._render()
            return
        cfg = read_config()
        pricing = dict(cfg.get("pricing") or {})
        profiles = dict(pricing.get("profiles") or {})
        source = profiles.get(source_key) or {}
        gateway = server._is_codex_gateway()
        if source_key and not source:
            self._settings_status = "该分组已不存在，请重新选择"
            self._settings_status_color = BAD
            self._render()
            return
        base = (source.get("base_url")
                or self._entry_value("relay_base") or getattr(self, "_pending_base", "")
                or server._active_base_url(cfg)).rstrip("/")
        if not gateway and not server._url_host(base):
            self._settings_status = "请先填写 API 地址"
            self._settings_status_color = BAD
            self._render()
            return
        profile_key = server.uuid.uuid4().hex
        profile = copy.deepcopy(source) if source_key else {"models": {}, "multiplier": 1.0}
        profile.pop("sub2api_key", None)
        profile.update(name=name.strip(), base_url=base)
        profiles[profile_key] = profile
        pricing["profiles"] = profiles
        if gateway:
            pricing["sub2api_profile"] = profile_key
            pricing.pop("gateway_provider", None)
        else:
            active_base = server._active_base_url(cfg)
            api_key = self._entry_value("relay_key") or server._active_api_key(cfg)
            server._bind_pricing_profile(
                pricing, profile_key, base,
                api_key if server._url_host(base) == server._url_host(active_base) else "",
            )
        cfg["pricing"] = pricing
        self._commit_pricing(cfg, "已%s分组：%s" % ("复制" if source_key else "新建", name.strip()))

    def _invoke(self, hit):
        if hit == "refresh":
            if self.busy:
                return
            self.refresh(force_balance=True)
        elif hit == "collapse":
            self.set_compact()
        elif hit == "expand":
            self.set_expanded()
        elif hit == "theme":
            self._toggle_theme()
        elif hit in ("key_visibility", "key_copy"):
            entry = self._entries.get("relay_key")
            if entry is None:
                return
            if hit == "key_visibility":
                entry.configure(show="" if entry.cget("show") else SECRET_MASK)
            elif entry.get():
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(entry.get())
                    self._settings_status, self._settings_status_color = "已复制 API Key", TEXT
                except tk.TclError:
                    self._settings_status, self._settings_status_color = "复制失败", BAD
                self._render()
                self.root.after(1800, self._clear_settings_status)
        elif hit.startswith(("tab:", "card:")):
            self.set_view(hit.split(":", 1)[1])
        elif hit.startswith("track_thread:"):
            thread_id = hit.split(":", 1)[1]
            try:
                cfg = read_config(strict=True)
                ui = dict(cfg.get("ui") or {})
                if thread_id:
                    ui["tracked_thread"] = thread_id
                else:
                    ui.pop("tracked_thread", None)
                cfg["ui"] = ui
                write_config(cfg)
            except (OSError, ValueError):
                messagebox.showerror("Token Lens", "无法保存跟踪对话设置。", parent=self.root)
                return
            self.config, self.ui = cfg, ui
            self.refresh()
        elif hit == "follow":
            self.follow = not self.follow
            self.follow_var.set(self.follow)
            self._persist_ui()
            self._render()
        elif hit == "texture":
            self.texture = not self.texture
            self._persist_ui()
            self._render()
        elif hit == "idle_toggle":
            self.idle_enabled = not self.idle_enabled
            self._render()
        elif hit == "model_prices":
            pricing = server._price_config(read_config())
            if pricing.get("provider") != "custom" or not pricing.get("profile_key"):
                return
            self._model_prices = {"profile_id": pricing["profile_key"], "page": 0, "model": ""}
            self._settings_status = ""
            self._clear_entries()
            self._render()
        elif hit == "model_prices_back" and getattr(self, "_model_prices", None):
            if self._model_prices.get("model"):
                self._model_prices["model"] = ""
            else:
                self._model_prices = None
            self._settings_status = ""
            self._clear_entries()
            self._render()
        elif hit.startswith("model_prices_page:") and getattr(self, "_model_prices", None):
            self._model_prices["page"] = int(hit.split(":", 1)[1])
            self._render()
        elif hit.startswith("model_price_edit:") and getattr(self, "_model_prices", None):
            model = hit.split(":", 1)[1]
            entry = ((self._model_price_profile() or {}).get("models") or {}).get(model)
            if isinstance(entry, dict):
                self._model_prices["model"] = model
                self._settings_status = ""
                self._clear_entries()
                self._render()
        elif hit == "model_price_save" and getattr(self, "_model_prices", None):
            self._save_model_prices()
        elif hit == "model_price_lookup" and getattr(self, "_model_prices", None):
            self._lookup_model_price(self._model_prices.get("model"), "model_")
        elif hit == "model_price_delete" and getattr(self, "_model_prices", None):
            self._delete_model_price()
        elif hit == "price_sync":
            cfg = read_config()
            pricing = dict(cfg.get("pricing") or {})
            values, model = self._settings_values()
            if values.get("provider_key") in ("custom", "", None):
                self._lookup_model_price(model, "price_")
                return
            base = server._active_base_url(cfg)
            exact = server.pricing_catalog.detect(base)
            hint = exact or server.pricing_catalog.detect_hint(base)
            label = (values.get("provider") or {}).get("label") or ""
            if not values.get("gateway") and hint and (exact or not pricing.get("provider")):
                pricing["provider"] = hint
                pricing["provider_base"] = base
                cfg["pricing"] = pricing
                try:
                    write_config(cfg)
                except OSError:
                    pass
                label = (server.pricing_catalog.PROVIDERS.get(hint) or {}).get("label") or ""
            started = server.pricing_catalog.ensure_fresh(force=True)
            if label:
                self._settings_status = "正在同步 %s 官方价…" % label
            else:
                self._settings_status = "未识别当前 API 平台，请点「切换」选择"
            self._settings_status_color = MUTED
            if not getattr(self, "_price_watch", False):
                self._price_watch = True
                self.root.after(500, self._watch_price_sync)
            self._render()
        elif hit == "price_provider":
            self._pending_base = self._entry_value("relay_base") \
                if "relay_base" in self._entries else ""
            self._clear_entries()
            self._provider_page = 0
            self._provider_menu = True
            self._render()
        elif hit.startswith("provider_page:"):
            self._provider_page = int(hit.split(":", 1)[1])
            self._render()
        elif hit == "provider_close":
            self._provider_menu = False
            self._render()
        elif hit.startswith("profile_delete:"):
            profile_key = hit.split(":", 1)[1]
            cfg = read_config()
            pricing = dict(cfg.get("pricing") or {})
            profiles = dict(pricing.get("profiles") or {})
            profile = profiles.get(profile_key)
            if not isinstance(profile, dict):
                self._provider_menu = False
                self._render()
                return
            name = profile.get("name") or profile_key
            if not messagebox.askyesno(
                "删除计价分组",
                "确定删除“%s”及其保存的价格%s吗？" % (
                    name, "、分组查询 Key" if profile.get("sub2api_key") else ""
                ),
                icon="warning",
                parent=self.root,
            ):
                self._render()
                return
            active = server._price_config(cfg).get("profile_key")
            profiles.pop(profile_key, None)
            pricing["profiles"] = profiles
            pricing["profile_bindings"] = {
                key: value for key, value in (pricing.get("profile_bindings") or {}).items()
                if value != profile_key
            }
            if pricing.get("sub2api_profile") == profile_key:
                pricing.pop("sub2api_profile")
            if server._is_codex_gateway():
                if pricing.get("profile") == profile_key:
                    pricing["profile"] = ""
            elif active == profile_key or pricing.get("profile") == profile_key:
                base = server._active_base_url(cfg)
                replacement = server._pricing_profile_key(pricing, base, server._active_api_key(cfg))
                pricing["profile"] = replacement
                if replacement:
                    server._bind_pricing_profile(pricing, replacement, base, server._active_api_key(cfg))
                else:
                    pricing["provider"] = "custom" if server._pricing_profiles(pricing, base) else ""
                    pricing["models"] = {}
                    pricing["multiplier"] = 1.0
            cfg["pricing"] = pricing
            self._commit_pricing(cfg, "已删除分组：%s" % name)
        elif hit == "profile_new":
            self._create_profile()
        elif hit.startswith("profile_copy:"):
            self._create_profile(hit.split(":", 1)[1])
        elif hit.startswith("provider_pick:"):
            key = hit.split(":", 1)[1]
            if key in ("new", "custom:new"):
                self._create_profile()
                return
            cfg = read_config()
            pricing = dict(cfg.get("pricing") or {})
            if key.startswith("custom:"):
                profile_key = key.split(":", 1)[1]
                profile = (pricing.get("profiles") or {}).get(profile_key)
                if not isinstance(profile, dict):
                    self._settings_status = "该分组已不存在，请重新选择"
                    self._settings_status_color = BAD
                    self._render()
                    return
                base = profile.get("base_url") or profile_key
                if server._is_codex_gateway():
                    pricing["sub2api_profile"] = profile_key
                    pricing.pop("gateway_provider", None)
                else:
                    api_key = server._active_api_key(cfg) if server._url_host(base) == server._url_host(
                        server._active_base_url(cfg)
                    ) else ""
                    server._bind_pricing_profile(pricing, profile_key, base, api_key)
                key = "custom"
            elif key:
                if server._is_codex_gateway():
                    if not server._gateway_provider({"gateway_provider": key}):
                        return
                    pricing["gateway_provider"] = key
                else:
                    pricing["provider"] = key
                    pricing["provider_base"] = server._active_base_url(cfg)
            else:
                pricing.pop("provider", None)
                pricing.pop("provider_base", None)
            cfg["pricing"] = pricing
            label = (server.pricing_catalog.PROVIDERS.get(key) or {}).get("label")
            if key == "custom":
                label = profile.get("name") or profile_key
            self._commit_pricing(cfg, "已选择：%s" % (label or "自动识别"))
        elif hit == "idle_edit":
            self._clear_entries()
            self.idle_editor_open = True
            self._time_pick = None
            self._render()
        elif hit == "idle_back":
            self.idle_editor_open = False
            self._time_pick = None
            self._render()
        elif hit == "idle_add" and len(self.idle_windows) < 6:
            self.idle_windows.append(["00:00", "08:00"])
            self._render()
        elif hit.startswith("idle_del:"):
            idx = int(hit.split(":")[1])
            if 0 <= idx < len(self.idle_windows):
                self.idle_windows.pop(idx)
            self._render()
        elif hit == "idle_weekend":
            self.idle_weekend = not self.idle_weekend
            self._render()
        elif hit.startswith("idle_time:"):
            _, raw_idx, kind = hit.split(":")
            idx = int(raw_idx)
            value = self.idle_windows[idx][0 if kind == "start" else 1]
            hour, minute = (int(part) for part in value.split(":", 1))
            self._time_pick = (idx, kind)
            self._time_hour = 0 if hour >= 24 else hour
            self._time_minute = minute
            self._render()
        elif hit.startswith("tp_h:"):
            self._time_hour = int(hit.split(":")[1])
            self._render()
        elif hit.startswith("tp_m:"):
            self._time_minute = int(hit.split(":")[1])
            self._render()
        elif hit == "tp_cancel":
            self._time_pick = None
            self._render()
        elif hit == "tp_ok" and self._time_pick:
            idx, kind = self._time_pick
            slot = 0 if kind == "start" else 1
            self.idle_windows[idx][slot] = "%02d:%02d" % (
                self._time_hour, self._time_minute
            )
            self._time_pick = None
            self._render()
        elif hit == "save":
            self.save_settings()
        elif hit == "test":
            self.test_settings()

    def _clamp(self, x, y, rect):
        if not rect:
            return int(x), int(y)
        left, top, right, bottom = rect
        width, height = self.size
        min_x = left + EDGE
        max_x = right - width - EDGE
        min_y = top + EDGE
        max_y = bottom - height - EDGE
        if max_x < min_x:
            min_x = max_x = left + EDGE
        if max_y < min_y:
            min_y = max_y = top + EDGE
        return int(min(max(x, min_x), max_x)), int(min(max(y, min_y), max_y))

    def _default_position(self, rect):
        left, top, right, _bottom = rect
        return [right - self.size[0] - MARGIN, top + 82]

    def _menu(self, event):
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    # --------------------------------------------------------------- window
    def _show_at(self, x, y):
        key = (int(x), int(y))
        if not self.visible:
            self._apply_geometry(x, y)
            self.root.deiconify()
            self.visible = True
            self._set_timer_resolution(True)
            self._place_above_host()
            return
        if key != self._geom:
            self._apply_geometry(x, y)

    def _place_above_host(self, host_hwnd=None):
        host_hwnd = host_hwnd or self._host_hwnd
        if not host_hwnd or not self.visible:
            return
        try:
            own_hwnd = user32.GetAncestor(self.root.winfo_id(), 2)
            if not own_hwnd:
                return
            insert_after = user32.GetWindow(host_hwnd, 3)  # GW_HWNDPREV
            while insert_after:
                if insert_after == own_hwnd:
                    return
                style = int(user32.GetWindowLongPtrW(insert_after, -20) or 0)
                if not style & 0x8:  # WS_EX_TOPMOST
                    break
                insert_after = user32.GetWindow(insert_after, 3)
            user32.SetWindowPos(
                own_hwnd, insert_after or 0, 0, 0, 0, 0,
                0x0001 | 0x0002 | 0x0010,  # NOSIZE | NOMOVE | NOACTIVATE
            )
        except (OSError, tk.TclError):
            pass

    def _hide(self):
        if self.visible:
            self.root.withdraw()
            self.visible = False
            self._set_timer_resolution(False)

    def _set_timer_resolution(self, high):
        if winmm is None or high == self._high_timer:
            return
        try:
            if high:
                winmm.timeBeginPeriod(1)
            else:
                winmm.timeEndPeriod(1)
            self._high_timer = high
        except OSError:
            pass

    def tick(self):
        try:
            now = time.monotonic()
            if self.plugin_config and now - self._last_plugin_check >= 2.0:
                self._last_plugin_check = now
                enabled = plugin_enabled(self.plugin_config)
                self._disabled_checks = self._disabled_checks + 1 if enabled is False else 0
                if self._disabled_checks >= 2:
                    self.quit()
                    return
            hwnd = self._host_hwnd
            if hwnd and not host_alive(hwnd):
                hwnd = self._host_hwnd = None
            if hwnd is None or now - self._host_scan_at > 2.0:
                self._host_scan_at = now
                hwnd = self._host_hwnd = find_host_hwnd() or hwnd
            rect = _rect(hwnd) if hwnd else None
            if rect is None:
                self._hide()
            else:
                left, top, right, _bottom = rect
                moved = False
                if self._host_origin and not self.follow and not self._dragging:
                    dx = left - self._host_origin[0]
                    dy = top - self._host_origin[1]
                    if dx or dy:
                        self.position[0] += dx
                        self.position[1] += dy
                        if self.compact:
                            self.compact_pos = list(self.position)
                        moved = True
                self._host_origin = (left, top)
                if self.follow and not self._dragging:
                    x, y = self._default_position(rect)
                else:
                    x, y = self.position
                x, y = self._clamp(x, y, rect)
                if not self.compact or self.follow:
                    self.position = [x, y]
                if self.compact and self.follow:
                    self.compact_pos = [x, y]
                if moved:
                    self._schedule_position_save()
                pid = _foreground_pid()
                if pid != self._front_pid:
                    self._front_pid = pid
                    self._front_name = _process_name(pid).lower()
                if now - self._last_z_order > 0.12:
                    self._last_z_order = now
                    self._place_above_host(hwnd)
                self._show_at(x, y)
                self._set_timer_resolution(True)
        except Exception:  # noqa: BLE001
            log_exc(traceback.format_exc())
        self._tick_count += 1
        elapsed = time.monotonic() - self._tick_window
        if elapsed >= 2.0:
            self._tick_hz = self._tick_count / elapsed
            self._tick_count = 0
            self._tick_window = time.monotonic()
        self.root.after(12 if self.visible else 16, self.tick)

    # --------------------------------------------------------------- data
    def _periodic_refresh(self):
        if not self.busy:
            self.refresh()
        self.root.after(max(1000, int(self.refresh_sec * 1000)), self._periodic_refresh)

    def refresh(self, force_balance=False):
        if self.busy:
            return
        self.busy = True
        self.fetching = True
        self._render()
        threading.Thread(target=self._fetch, args=(force_balance,), daemon=True).start()

    def _fetch(self, force_balance=False):
        try:
            data = server.widget_snapshot(
                max_age=self.balance_refresh_sec,
                force=bool(force_balance),
            )
            self.root.after(0, lambda: self._apply(data, ""))
        except Exception as exc:  # noqa: BLE001
            self.root.after(0, lambda error=str(exc): self._apply(None, error))

    def _invalidate_sub2api_balance(self):
        snapshot = getattr(self, "snapshot", None)
        if snapshot:
            for key in ("relay", "aliyun", "coupons", "balance_history", "text"):
                snapshot.pop(key, None)
        self._sub2api_refresh_pending = bool(getattr(self, "busy", False))

    def _apply(self, data, error):
        self.busy = False
        self.fetching = False
        if getattr(self, "_sub2api_refresh_pending", False):
            self._sub2api_refresh_pending = False
            self.refresh(force_balance=True)
            return
        if data is not None:
            if data.get("usage"):
                cfg = read_config()
                tracked = data["usage"].get("tracked_thread")
                ui = cfg.get("ui")
                requested = ui.get("tracked_thread") if isinstance(ui, dict) else ""
                if tracked is not None and tracked != (requested if isinstance(requested, str) else ""):
                    self.refresh()
                    return
                model = (data["usage"].get("current") or {}).get("model") or ""
                data["usage"]["pricing"] = server._pricing_summary(
                    server._price_config(cfg), model, datetime.now().astimezone()
                )
            self.snapshot = data
            self.last_data = data
            self.last_error = ""
        else:
            self.last_error = error or "刷新失败"
        self._render()
        write_state(self._state())
        if data is None:
            self._set_refresh_status("失败")

    def _set_refresh_status(self, text):
        if self._refresh_job:
            try:
                self.root.after_cancel(self._refresh_job)
            except tk.TclError:
                pass
        self._refresh_status = text
        self._render()
        self._refresh_job = self.root.after(1600, self._clear_refresh_status)

    def _clear_refresh_status(self):
        self._refresh_job = None
        self._refresh_status = ""
        self._render()

    # --------------------------------------------------------------- settings
    def _entry_value(self, key, default=""):
        entry = self._entries.get(key)
        if entry is None:
            return default
        return entry.get().strip()

    def apply_config(self, config):
        self.config = config
        self.ui = dict(config.get("ui") or {})
        self.follow = bool(self.ui.get("follow", True))
        self.refresh_sec = max(1.0, _num(self.ui.get("refresh_sec"), self.refresh_sec))
        self.balance_refresh_sec = max(
            3.0, _num(self.ui.get("balance_refresh_sec"), self.balance_refresh_sec)
        )
        self.texture = bool(self.ui.get("texture", True))
        self.follow_var.set(self.follow)
        if server._is_codex_gateway():
            self._invalidate_sub2api_balance()
        if not getattr(self, "_sub2api_refresh_pending", False):
            self.refresh(force_balance=True)
        self._render()

    def save_settings(self):
        cfg = read_config()
        values, model = self._settings_values()
        provider = values.get("provider_key")
        gateway = server._is_codex_gateway()
        gateway_custom = gateway and provider == "custom"
        base, key = self._entry_value("relay_base"), self._entry_value("relay_key")
        if gateway_custom:
            if not server._sub2api_origin(base):
                self._settings_status = "请填写有效的 HTTPS 供应商地址"
                self._settings_status_color = BAD
                self._render()
                return
        if gateway and (key or self._entry_value("access_id") or self._entry_value("access_secret")):
            if any((parent / ".git").exists() for parent in Path(CONFIG_PATH).resolve().parents):
                self._settings_status = "查询凭据只能保存在仓库外的本机配置"
                self._settings_status_color = BAD
                self._render()
                return
        relay = dict(cfg.get("relay") or {})
        if not gateway:
            relay.update(base_url=base, api_key=key, inherit=False)
            cfg["relay"] = relay
        pricing = dict(cfg.get("pricing") or {})
        profile_key = ""
        if gateway_custom:
            profile_key = values.get("profile_key") or server.uuid.uuid4().hex
            profiles = dict(pricing.get("profiles") or {})
            profile = dict(profiles.get(profile_key) or {})
            profile.update(name=self._entry_value("profile_name") or profile.get("name")
                           or server._url_host(base), base_url=base)
            if key:
                profile["sub2api_key"] = key
            else:
                profile.pop("sub2api_key", None)
            profiles[profile_key] = profile
            pricing.update(profiles=profiles, sub2api_profile=profile_key)
            cfg["pricing"] = pricing
        elif gateway and provider == "deepseek" and "relay_key" in self._entries:
            cfg["deepseek"] = dict(cfg.get("deepseek") or {}, api_key=key)
        elif not gateway and provider == "custom" and relay["base_url"]:
            profile_key = values.get("profile_key") or server._pricing_profile_key(
                pricing, relay["base_url"], relay["api_key"]
            )
            if not profile_key and server._pricing_profiles(pricing, relay["base_url"]):
                self._settings_status = "同一 API 有多个分组，请先点「切换」选择"
                self._settings_status_color = GOLD
                self._render()
                return
            profile_key = profile_key or server.uuid.uuid4().hex
            profiles = dict(pricing.get("profiles") or {})
            profile = dict(profiles.get(profile_key) or {})
            profile["name"] = self._entry_value("profile_name").strip() or profile.get("name") or profile_key
            profile["base_url"] = relay["base_url"]
            profiles[profile_key] = profile
            pricing["profiles"] = profiles
            server._bind_pricing_profile(pricing, profile_key, relay["base_url"], relay["api_key"])
            cfg["pricing"] = pricing
        if "access_id" in self._entries:
            credentials = {
                "access_key_id": self._entry_value("access_id"),
                "access_key_secret": self._entry_value("access_secret"),
            }
            if provider == "ark":
                cfg["volcengine"] = credentials
            else:
                cfg["aliyun"] = credentials
        try:
            multiplier = float(self._entry_value("multiplier", "1") or 1)
            input_price = float(self._entry_value("price_input") or 0)
            cached_price = float(self._entry_value("price_cached") or 0)
            output_price = float(self._entry_value("price_output") or 0)
            if any(not math.isfinite(value) or value < 0
                   for value in (multiplier, input_price, cached_price, output_price)):
                raise ValueError
            idle_windows = []
            for start_text, end_text in self.idle_windows:
                start = server._clock_minutes(start_text)
                end = server._clock_minutes(end_text)
                if start is None or end is None or start >= 24 * 60 or start == end:
                    raise ValueError
                idle_windows.append({"start": start_text, "end": end_text})
            idle_weekend = bool(self.idle_weekend)
            idle_input_text = self._entry_value("idle_input")
            idle_cached_text = self._entry_value("idle_cached")
            idle_output_text = self._entry_value("idle_output")
            idle_prices = (
                idle_input_text,
                idle_cached_text,
                idle_output_text,
            )
            has_schedule = bool(idle_windows or idle_weekend)
            if any(idle_prices) or self.idle_enabled:
                if not has_schedule or not all(idle_prices):
                    raise ValueError
                idle_input = float(idle_input_text)
                idle_cached = float(idle_cached_text)
                idle_output = float(idle_output_text)
                if any(not math.isfinite(value) or value < 0
                       for value in (idle_input, idle_cached, idle_output)):
                    raise ValueError
            else:
                idle_input = idle_cached = idle_output = None
            refresh_sec = max(1, int(float(self._entry_value("refresh_sec", "2") or 2)))
            if not gateway_custom:
                balance_refresh_sec = max(
                    3, int(float(self._entry_value("balance_refresh_sec", "8") or 8))
                )
        except ValueError:
            self._settings_status = "开启时段计价需填时段和三项单价，其余数字也要正确"
            self._settings_status_color = BAD
            self._render()
            return
        pricing = dict(cfg.get("pricing") or {})
        profile = (
            dict((pricing.get("profiles") or {}).get(profile_key) or {})
            if profile_key else {}
        )
        if profile_key and "quote_usd_to_cny" in self._entries:
            text = self._entry_value("quote_usd_to_cny")
            ratio = server._num(text)
            if text and (ratio is None or not math.isfinite(ratio) or ratio <= 0):
                self._settings_status, self._settings_status_color = "报价比例需大于 0，留空只看美元价", BAD
                self._render()
                return
            if text:
                profile["quote_usd_to_cny"] = ratio
            else:
                profile.pop("quote_usd_to_cny", None)
        models = dict(profile.get("models") or {}) if profile_key else dict(pricing.get("models") or {})
        has_idle = bool(idle_windows or idle_weekend or any(idle_prices))
        if (not gateway or gateway_custom) and model and (any(self._entry_value(key) for key in
                         ("price_input", "price_cached", "price_output")) or has_idle):
            configured = dict(models.get(model) or {})
            configured.update({
                "input": input_price,
                "cached": cached_price,
                "output": output_price,
            })
            if has_idle:
                configured["idle"] = {
                    "enabled": bool(self.idle_enabled),
                    "windows": idle_windows,
                    "weekend_all_day": bool(idle_weekend),
                    "input": idle_input,
                    "cached": idle_cached,
                    "output": idle_output,
                }
            else:
                configured.pop("idle", None)
            models[model] = configured
        cfg["pricing"] = pricing
        if profile_key:
            profile["models"] = models
            profile["multiplier"] = multiplier
            profiles = dict(pricing.get("profiles") or {})
            profiles[profile_key] = profile
            cfg["pricing"]["profiles"] = profiles
            if not gateway:
                cfg["pricing"]["profile"] = profile_key
        elif not gateway:
            cfg["pricing"].update(multiplier=multiplier, models=models)
        ui = dict(cfg.get("ui") or {})
        ui["follow"] = self.follow
        ui["texture"] = self.texture
        ui["refresh_sec"] = refresh_sec
        if not gateway_custom:
            ui["balance_refresh_sec"] = balance_refresh_sec
        ui["compact"] = self.compact
        ui["view"] = self.view
        ui["pos"] = list(self.position)
        ui["compact_pos"] = list(self.compact_pos)
        cfg["ui"] = ui
        try:
            write_config(cfg)
        except OSError as exc:
            self._settings_status = "写入失败：%s" % exc
            self._settings_status_color = BAD
            self._render()
            return
        if values.get("provider_key") == "custom":
            self._settings_status = "已保存到配置档：%s" % self._entry_value("profile_name")
        elif values.get("official"):
            self._settings_status = "已保存，价格用官方价"
        else:
            self._settings_status = "已保存，正在刷新"
        self._settings_status_color = TEXT
        self.apply_config(cfg)
        self.root.after(1800, self._clear_settings_status)

    def _clear_settings_status(self):
        self._settings_status = ""
        if not self.compact and self.view == "settings":
            self._render()

    def _lookup_model_price(self, model, prefix):
        if not model:
            self._settings_status, self._settings_status_color = "当前没有可查询的模型", GOLD
            self._render()
            return
        fields = {
            key: self._entries.get(prefix + key) for key in ("input", "cached", "output")
        }
        if not all(fields.values()):
            return
        before = {key: entry.get() for key, entry in fields.items()}
        ratio_entry = self._entries.get("quote_usd_to_cny") if prefix == "price_" else None
        ratio_before = ratio_entry.get().strip() if ratio_entry is not None else None
        ratio = server._num(ratio_before if ratio_entry is not None else
                            (self._model_price_profile() or {}).get("quote_usd_to_cny"))
        if ratio is not None and (not math.isfinite(ratio) or ratio <= 0):
            ratio = None
        if getattr(self, "_price_lookup_pending", None) == fields:
            return
        self._price_lookup_pending = fields
        self._settings_status, self._settings_status_color = "正在联网查价…", MUTED
        self._render()

        def complete(prices, candidates, error):
            if self._price_lookup_pending is not fields:
                return
            self._price_lookup_pending = None
            if any(self._entries.get(prefix + key) is not entry for key, entry in fields.items()):
                return
            if prices:
                if ratio is None or (ratio_entry is not None and ratio_entry.get().strip() != ratio_before):
                    cached = " $%g" % prices["cached"] if "cached" in prices else " —"
                    self._settings_status = "USD/百万：入 $%g · 缓%s · 出 $%g" % (
                        prices["input"], cached, prices["output"],
                    )
                    self._settings_status_color = GOLD
                    self._render()
                    return
                prices = {key: round(value * ratio, 10) for key, value in prices.items()}
                if not all(map(math.isfinite, prices.values())):
                    self._settings_status, self._settings_status_color = "报价超出范围，原值已保留", BAD
                    self._render()
                    return
                for key, value in prices.items():
                    entry = fields[key]
                    if entry.get() == before[key]:
                        entry.delete(0, "end")
                        entry.insert(0, str(value))
                message = ("参考价已填 · 未保存" if "cached" in prices else
                           "参考价已填 · 缓存价未改 · 未保存")
            else:
                message = "联网查价失败，原值已保留" if error else "未找到唯一可用报价，原值已保留"
            self._settings_status, self._settings_status_color = message, MINT if prices else GOLD
            self._render()
            if candidates:
                messagebox.showinfo("参考模型", "未确认同款，未填入价格。\n\n" + "\n".join(candidates),
                                    parent=self.root)

        def fetch():
            try:
                prices, candidates = server.pricing_catalog.lookup_model_price(model, with_candidates=True)
            except (OSError, ValueError):
                self.root.after(0, complete, None, [], True)
            else:
                self.root.after(0, complete, prices, candidates, False)

        threading.Thread(target=fetch, name="model-price-lookup", daemon=True).start()

    def _watch_price_sync(self):
        state = server.pricing_catalog.sync_state()
        if state["busy"]:
            self.root.after(700, self._watch_price_sync)
            return
        self._price_watch = False
        stamp = ""
        if state.get("at"):
            stamp = datetime.fromtimestamp(state["at"]).strftime(" · %H:%M")
        values, _model = self._settings_values()
        label = (values.get("provider") or {}).get("label") or ""
        failures = [
            item for item in state.get("error") or []
            if not label or item.startswith(label)
        ]
        if failures:
            self._settings_status = "同步完成，个别平台保留旧价" + stamp
            self._settings_status_color = GOLD
        elif not values.get("official"):
            self._settings_status = "官方价表未收录该模型，已保留自定义单价" + stamp
            self._settings_status_color = GOLD
        else:
            self._settings_status = "官方价已更新" + stamp
            self._settings_status_color = MINT
        self.refresh(force_balance=True)
        self._render()
        self.root.after(4000, self._clear_settings_status)

    def test_settings(self):
        base = self._entry_value("relay_base").rstrip("/")
        key = self._entry_value("relay_key")
        gateway = server._is_codex_gateway()
        self._settings_status = "正在测试…"
        self._settings_status_color = GOLD
        self._render()

        def run():
            if gateway and not server._gateway_provider(read_config().get("pricing") or {}):
                rate, balance = server._sub2api_billing(
                    read_config(), {"base_url": base, "sub2api_key": key}, fetch=True
                )
                parts = []
                if rate is not None:
                    parts.append("倍率 ×%g" % rate)
                if balance is not None:
                    parts.append("余额 " + server.format_money(balance["remaining"], balance["currency"]))
                message = " · ".join(parts) or "未查到倍率或余额，请检查供应商地址和 Key"
                self.root.after(0, lambda: self._test_done(message, MINT if parts else BAD))
                return
            try:
                _text, data = server.report_balance()
                total = server._balance_total(data)
            except Exception:  # noqa: BLE001
                total = None
            if total is not None:
                account = data.get("relay") or ({} if data.get("coupons") else data.get("aliyun")) or {}
                message = "账单接口正常：" + server.format_money(total, account.get("currency") or "CNY")
                color = MINT
            elif gateway:
                message = "未查到余额，请保存官方凭据后重试"
                color = BAD
            elif base:
                root = base[:-3] if base.endswith("/v1") else base
                origin = "/".join(root.split("/")[:3])
                probe = {
                    "base_url": base,
                    "api_key": key,
                    "root": root,
                    "origin": origin,
                    "name": "relay",
                    "endpoint": "",
                }
                try:
                    result, _diag = server.probe_relay(probe)
                    message = "余额接口正常：" + server.format_money(result.get("remaining"), result.get("currency"))
                    color = MINT
                except Exception as exc:  # noqa: BLE001
                    message = "连接失败：%s" % str(exc)[:72]
                    color = BAD
            else:
                message = "未查到可用余额，检查 API Key 或 AccessKey"
                color = BAD
            self.root.after(0, lambda: self._test_done(message, color))

        threading.Thread(target=run, daemon=True).start()

    def _test_done(self, message, color):
        self._settings_status = message
        self._settings_status_color = color
        self.refresh(force_balance=True)
        self._render()

    def _persist_ui(self):
        try:
            cfg = read_config(strict=True)
        except (OSError, ValueError):
            return
        ui = dict(cfg.get("ui") or {})
        ui["pos"] = list(self.position)
        ui["compact_pos"] = list(self.compact_pos)
        ui["follow"] = self.follow
        ui["refresh_sec"] = int(self.refresh_sec)
        ui["balance_refresh_sec"] = int(self.balance_refresh_sec)
        ui["compact"] = self.compact
        ui["view"] = self.view
        ui["texture"] = self.texture
        cfg["ui"] = ui
        try:
            write_config(cfg)
            self.config = cfg
        except OSError:
            pass

    def show_error(self):
        if not self.last_error:
            messagebox.showinfo("Token Lens", "暂时没有错误信息。", parent=self.root)
            return
        messagebox.showerror("刷新失败", self.last_error[:1500], parent=self.root)

    def quit(self):
        self._set_timer_resolution(False)
        self._persist_ui()
        write_state({"running": False, "pid": os.getpid()})
        try:
            self._srv.close()
        except OSError:
            pass
        self.root.destroy()


def acquire_control_socket():
    sock = socket.socket()
    exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
    if exclusive is not None:
        sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
    else:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", CONTROL_PORT))
        sock.listen(5)
        return sock
    except OSError:
        sock.close()
        return None


def _ask_running(command, timeout=2.0):
    try:
        with socket.create_connection(("127.0.0.1", CONTROL_PORT), timeout=timeout) as sock:
            sock.sendall(command.encode("utf-8"))
            return sock.recv(64).decode("utf-8", "replace").strip().lower()
    except OSError:
        return ""


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        pass
    control = acquire_control_socket()
    if control is None:
        if _ask_running("ping") == "pong":
            if not ("--recover-hidden" in sys.argv and find_host_hwnd()
                    and _ask_running("visibility") == "no-host"):
                return 0
            if _ask_running("quit") != "bye":
                return 1
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and control is None:
            time.sleep(0.25)
            control = acquire_control_socket()
        if control is None:
            return 1
    plugin_config = None
    server.pricing_catalog.ensure_fresh()
    try:
        idx = sys.argv.index("--plugin-config")
        plugin_config = sys.argv[idx + 1]
    except (ValueError, IndexError):
        pass
    try:
        Widget(control, plugin_config=plugin_config).root.mainloop()
    except Exception:  # noqa: BLE001
        log_exc(traceback.format_exc())
        return 1
    finally:
        write_state({"running": False, "pid": os.getpid()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
