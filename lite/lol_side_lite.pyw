"""LOL Side Indicator (Lite) - Ultra-lightweight, zero-dependency single-file edition.

Only requires Python 3 standard library (no pip install needed).
Read-only local LCU API, zero injection, auto-hides outside ChampSelect.
"""
import base64
import ctypes
from ctypes import wintypes
import json
import re
import ssl
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "pos_lite.json"

POLL_INTERVAL_CONNECTED = 0.6
POLL_INTERVAL_IDLE = 2.0
AUTO_EXIT_MISS_LIMIT = 3        # ~6s after client closes
AUTO_EXIT_WAIT_TIMEOUT = 900.0  # 15 min if client never starts

# Subtle Hextech dark-gold palette: (bg, border, corner_gold, accent_bar, fg)
THEME = {
    "blue": ("#09111B", "#2A475C", "#785A28", "#2E9FD6", "#A6D9F2"),
    "red":  ("#130C0F", "#592A30", "#785A28", "#C4454B", "#E89A9E"),
    "warn": ("#15110B", "#5E4824", "#C89B3C", "#C89B3C", "#C8AA6E"),
}

DEFAULT_REL_X = 18
DEFAULT_REL_Y = 10

_MUTEX_HANDLE = None
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    dwmapi = ctypes.windll.dwmapi
except Exception:
    dwmapi = None

GW_HWNDPREV = 3
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000
DWMWA_CLOAKED = 14

_NON_OCCLUDING_CLASSES = {
    "shell_traywnd",
    "shell_secondarytraywnd",
    "progman",
    "workerw",
    "tooltips_class32",
    "notifyiconoverflowwindow",
}
_NON_OCCLUDING_PROCS = (
    "screenclippinghost",
    "snippingtool",
    "snipaste",
    "pixpin",
    "sharex",
    "fsviewer",
    "fscapture",
    "leagueclient",
    "riotclient",
    "wegame",
    "tgp",
    "cross",
    "lol",
    "pythonw",
    "python",
)


def enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def acquire_single_instance(allow_multiple: bool = False) -> bool:
    global _MUTEX_HANDLE
    if allow_multiple or sys.platform != "win32":
        return True
    try:
        handle = kernel32.CreateMutexW(None, True, "Local\\LolSideIndicatorLiteSingleton")
        if not handle:
            return True
        if kernel32.GetLastError() == 183:
            kernel32.CloseHandle(handle)
            return False
        _MUTEX_HANDLE = handle
    except Exception:
        pass
    return True


def is_admin() -> bool:
    if sys.platform != "win32":
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(extra_args: list[str] | None = None) -> bool:
    if sys.platform != "win32":
        return False
    try:
        exe = sys.executable
        if exe.lower().endswith("python.exe"):
            pythonw = Path(exe).with_name("pythonw.exe")
            if pythonw.exists():
                exe = str(pythonw)
        arg_parts = [f'"{Path(__file__).resolve()}"']
        if extra_args:
            arg_parts.extend(extra_args)
        arg_parts.append("--relaunch")
        params = " ".join(arg_parts)
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, str(APP_DIR), 1)
        return int(ret) > 32
    except Exception:
        return False


def _get_process_name_by_hwnd(hwnd: int) -> str:
    if not hwnd:
        return ""
    try:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        hproc = kernel32.OpenProcess(0x1000, False, pid.value)
        if not hproc:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = wintypes.DWORD(512)
            if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name.lower()
        finally:
            kernel32.CloseHandle(hproc)
    except Exception:
        pass
    return ""


def _is_window_cloaked(hwnd: int) -> bool:
    if not dwmapi:
        return False
    try:
        cloaked = wintypes.DWORD(0)
        res = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_CLOAKED),
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return res == 0 and cloaked.value != 0
    except Exception:
        return False


def get_rclient_window_info() -> tuple[int, tuple[int, int, int, int]] | None:
    try:
        hwnd = user32.FindWindowW("RCLIENT", None)
        if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return None
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        if rect.right - rect.left < 200 or rect.bottom - rect.top < 150:
            return None
        return int(hwnd), (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        return None


def is_badge_area_unobstructed(
    rclient_hwnd: int,
    self_hwnd: int,
    badge_rect: tuple[int, int, int, int],
) -> bool:
    try:
        bl, bt, br, bb = badge_rect
        badge_area = max(1, (br - bl) * (bb - bt))
        cur = user32.GetWindow(rclient_hwnd, GW_HWNDPREV)
        steps = 0
        while cur and steps < 120:
            steps += 1
            if cur != self_hwnd and user32.IsWindowVisible(cur) and not user32.IsIconic(cur):
                ex_style = user32.GetWindowLongW(cur, GWL_EXSTYLE)
                if not (ex_style & WS_EX_TOOLWINDOW) and not _is_window_cloaked(cur):
                    cls_buf = ctypes.create_unicode_buffer(128)
                    user32.GetClassNameW(cur, cls_buf, 128)
                    if cls_buf.value.lower() not in _NON_OCCLUDING_CLASSES:
                        rect = wintypes.RECT()
                        if user32.GetWindowRect(cur, ctypes.byref(rect)):
                            ix0 = max(bl, rect.left)
                            iy0 = max(bt, rect.top)
                            ix1 = min(br, rect.right)
                            iy1 = min(bb, rect.bottom)
                            if ix1 > ix0 and iy1 > iy0:
                                inter = (ix1 - ix0) * (iy1 - iy0)
                                if inter >= badge_area * 0.25:
                                    proc = _get_process_name_by_hwnd(cur)
                                    if not any(h in proc for h in _NON_OCCLUDING_PROCS):
                                        return False
            cur = user32.GetWindow(cur, GW_HWNDPREV)
        return True
    except Exception:
        return True


def apply_non_intrusive_window_style(tk_root: tk.Tk) -> int:
    try:
        tk_root.update_idletasks()
        hwnd = user32.GetParent(tk_root.winfo_id()) or tk_root.winfo_id()
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style = (style | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        return int(hwnd)
    except Exception:
        return 0


def _run_hidden(cmd: list[str], timeout: float = 4.0) -> str:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        out = subprocess.check_output(
            cmd,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            timeout=timeout,
        )
        return out.decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _parse_cmdline(text: str) -> tuple[str, str] | None:
    if not text:
        return None
    port_m = re.search(r"--app-port=(\d+)", text)
    token_m = re.search(r"--remoting-auth-token=([\w-]+)", text)
    if port_m and token_m:
        return port_m.group(1), token_m.group(1)
    return None


def _read_lockfile_candidates() -> tuple[str, str] | None:
    candidates: list[Path] = []
    try:
        import winreg

        for root, sub in (
            (winreg.HKEY_CURRENT_USER, r"Software\Tencent\LOL"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Tencent\LOL"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Tencent\LOL"),
        ):
            try:
                with winreg.OpenKey(root, sub) as k:
                    install_path, _ = winreg.QueryValueEx(k, "InstallPath")
                    if install_path:
                        candidates.append(Path(install_path) / "LeagueClient" / "lockfile")
            except OSError:
                pass
    except Exception:
        pass
    for drive in ("C", "D", "E", "F", "G"):
        candidates.append(Path(f"{drive}:\\Riot Games\\League of Legends\\lockfile"))
    for p in candidates:
        try:
            if p.exists() and p.stat().st_size > 0:
                parts = p.read_text(encoding="utf-8", errors="ignore").strip().split(":")
                if len(parts) >= 4 and parts[2].isdigit() and parts[3]:
                    return parts[2], parts[3]
        except OSError:
            pass
    return None


def is_ux_running() -> bool:
    out = _run_hidden(["tasklist", "/FI", "IMAGENAME eq LeagueClientUx.exe", "/NH"], timeout=3.0)
    return "LeagueClientUx.exe" in out


def discover_lcu() -> tuple[str, str] | None:
    if not is_ux_running():
        return None
    ps_cmd = "(Get-CimInstance Win32_Process -Filter \"Name='LeagueClientUx.exe'\").CommandLine"
    out = _run_hidden(
        ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_cmd],
        timeout=4.0,
    )
    cred = _parse_cmdline(out)
    if cred:
        return cred
    return _read_lockfile_candidates()


class LCUClient:
    def __init__(self) -> None:
        self.port: str | None = None
        self.token: str | None = None
        self._ctx = ssl.create_default_context()
        self._ctx.check_hostname = False
        self._ctx.verify_mode = ssl.CERT_NONE
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=self._ctx),
        )

    def reset(self) -> None:
        self.port = None
        self.token = None

    def connect(self) -> bool:
        cred = discover_lcu()
        if not cred:
            self.reset()
            return False
        self.port, self.token = cred
        return True

    def get_json(self, path: str) -> tuple[int, object]:
        if not self.port or not self.token:
            return 0, None
        url = f"https://127.0.0.1:{self.port}{path}"
        auth = base64.b64encode(f"riot:{self.token}".encode("utf-8")).decode("ascii")
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Basic {auth}", "Accept": "application/json"},
            method="GET",
        )
        try:
            with self._opener.open(req, timeout=1.5) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            return e.code, None
        except Exception:
            self.reset()
            return 0, None


def extract_team_side(session: object) -> str | None:
    if not isinstance(session, dict):
        return None
    my_team = session.get("myTeam")
    if not isinstance(my_team, list) or not my_team:
        return None
    local_cell_id = session.get("localPlayerCellId")
    team_val = None
    if local_cell_id is not None:
        for member in my_team:
            if isinstance(member, dict) and member.get("cellId") == local_cell_id:
                team_val = member.get("team")
                break
    if team_val is None and isinstance(my_team[0], dict):
        team_val = my_team[0].get("team")
    if team_val in (1, 100):
        return "blue"
    if team_val in (2, 200):
        return "red"
    return None


class LiteSideBadgeApp:
    def __init__(self, demo_state: str | None = None, auto_exit: bool = False) -> None:
        self.demo_state = demo_state
        self.auto_exit = auto_exit
        self.root = tk.Tk()
        self.root.title("红蓝方")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.90)

        try:
            self.scale = max(1.0, float(self.root.winfo_fpixels("1i")) / 96.0)
        except Exception:
            self.scale = 1.0

        self.width = int(76 * self.scale)
        self.height = int(26 * self.scale)

        self._drag_x = 0
        self._drag_y = 0
        self._dragging = False
        self._running = True
        self._should_quit = False
        self._lock = threading.Lock()
        self._state: tuple[str | None, str, bool] = (None, "", False)
        self._drawn_key: tuple[str | None, str] | None = None
        self._last_geom: str | None = None
        self._last_client_rect: tuple[int, int, int, int] | None = None
        self._rel_x, self._rel_y = self._load_relative_offset()

        self.canvas = tk.Canvas(
            self.root,
            width=self.width,
            height=self.height,
            highlightthickness=0,
            bd=0,
            cursor="fleur",
        )
        self.canvas.pack(fill="both", expand=True)

        self._menu = tk.Menu(self.root, tearoff=0)
        self._menu.add_command(label="重置位置", command=self._reset_position)
        self._menu.add_separator()
        self._menu.add_command(label="退出", command=self.quit)

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<ButtonRelease-3>", self._on_right_click)
        self.canvas.bind("<Double-Button-1>", self._on_double_click)

        self._self_hwnd = apply_non_intrusive_window_style(self.root)

        if self.demo_state:
            self._apply_demo(self.demo_state)
        else:
            self.root.withdraw()
            threading.Thread(target=self._poll_loop, daemon=True).start()
            self.root.after(140, self._ui_tick)

    def _load_relative_offset(self) -> tuple[int, int]:
        try:
            if CONFIG_PATH.exists():
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if "rx" in data and "ry" in data:
                    return int(data["rx"]), int(data["ry"])
        except Exception:
            pass
        return int(DEFAULT_REL_X * self.scale), int(DEFAULT_REL_Y * self.scale)

    def _save_relative_offset(self) -> None:
        try:
            CONFIG_PATH.write_text(
                json.dumps({"rx": int(self._rel_x), "ry": int(self._rel_y)}),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _reset_position(self) -> None:
        self._rel_x = int(DEFAULT_REL_X * self.scale)
        self._rel_y = int(DEFAULT_REL_Y * self.scale)
        self._save_relative_offset()
        self._last_geom = None

    def _draw_badge_on(self, canvas: tk.Canvas, theme_name: str, text: str) -> None:
        bg, border, corner_gold, accent, fg = THEME[theme_name]
        w, h = self.width, self.height
        s = self.scale
        canvas.delete("all")
        canvas.configure(bg=bg)

        canvas.create_rectangle(0, 0, w - 1, h - 1, fill=bg, outline=border, width=1)
        tick = max(4, int(5 * s))
        canvas.create_line(0, 0, tick, 0, fill=corner_gold, width=1)
        canvas.create_line(0, 0, 0, tick, fill=corner_gold, width=1)
        canvas.create_line(w - 1, h - 1, w - 1 - tick, h - 1, fill=corner_gold, width=1)
        canvas.create_line(w - 1, h - 1, w - 1, h - 1 - tick, fill=corner_gold, width=1)

        bar_w = max(2, int(2.2 * s))
        pad_x = max(5, int(6 * s))
        pad_y = max(5, int(6 * s))
        canvas.create_rectangle(pad_x, pad_y, pad_x + bar_w, h - pad_y, fill=accent, outline="")

        text_x = pad_x + bar_w + (w - pad_x - bar_w) // 2 - int(1 * s)
        canvas.create_text(
            text_x,
            h // 2,
            text=text,
            fill=fg,
            font=("Microsoft YaHei UI", 9, "normal"),
            anchor="center",
        )

    def _apply_demo(self, mode: str) -> None:
        if mode == "preview":
            self._draw_badge_on(self.canvas, "blue", "蓝色方")
            sx = (self.root.winfo_screenwidth() - self.width * 2 - int(16 * self.scale)) // 2
            sy = int(90 * self.scale)
            self.root.geometry(f"{self.width}x{self.height}+{sx}+{sy}")
            self.root.deiconify()

            red_win = tk.Toplevel(self.root)
            red_win.overrideredirect(True)
            red_win.attributes("-topmost", True)
            red_win.attributes("-alpha", 0.90)
            red_canvas = tk.Canvas(
                red_win,
                width=self.width,
                height=self.height,
                highlightthickness=0,
                bd=0,
                cursor="fleur",
            )
            red_canvas.pack(fill="both", expand=True)
            self._draw_badge_on(red_canvas, "red", "红色方")
            red_win.geometry(f"{self.width}x{self.height}+{sx + self.width + int(16 * self.scale)}+{sy}")
            red_canvas.bind("<ButtonRelease-3>", self._on_right_click)
            return

        mapping = {
            "blue": ("blue", "蓝色方"),
            "red": ("red", "红色方"),
            "warn": ("warn", "双击提权"),
        }
        theme_name, text = mapping.get(mode, ("blue", "蓝色方"))
        self._draw_badge_on(self.canvas, theme_name, text)
        x = (self.root.winfo_screenwidth() - self.width) // 2
        self.root.geometry(f"{self.width}x{self.height}+{x}+{int(80 * self.scale)}")
        self.root.deiconify()

    def _on_press(self, event: tk.Event) -> None:
        self._drag_x = event.x
        self._drag_y = event.y
        self._dragging = False

    def _on_drag(self, event: tk.Event) -> None:
        dx = event.x - self._drag_x
        dy = event.y - self._drag_y
        if abs(dx) > 2 or abs(dy) > 2:
            self._dragging = True
        geom = f"{self.width}x{self.height}+{self.root.winfo_x() + dx}+{self.root.winfo_y() + dy}"
        self._last_geom = geom
        self.root.geometry(geom)

    def _on_release(self, _event: tk.Event) -> None:
        if self._dragging:
            self._dragging = False
            if self._last_client_rect:
                left, top, right, bottom = self._last_client_rect
                cw = right - left
                ch = bottom - top
                self._rel_x = max(0, min(self.root.winfo_x() - left, cw - self.width))
                self._rel_y = max(0, min(self.root.winfo_y() - top, ch - self.height))
                self._save_relative_offset()

    def _on_double_click(self, _event: tk.Event) -> None:
        with self._lock:
            theme = self._state[0]
        if theme == "warn" and not is_admin():
            extra = ["--auto-exit"] if self.auto_exit else None
            if relaunch_as_admin(extra_args=extra):
                self.quit()

    def _on_right_click(self, event: tk.Event) -> None:
        try:
            self._menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu.grab_release()

    def _set_visible(self, show: bool) -> None:
        if show:
            if self.root.state() == "withdrawn":
                self.root.deiconify()
        else:
            if self.root.state() != "withdrawn":
                self.root.withdraw()

    def _ui_tick(self) -> None:
        if not self._running:
            return
        with self._lock:
            should_quit = self._should_quit
            theme_name, text, want_show = self._state

        if should_quit:
            self.quit()
            return

        if not want_show or not theme_name:
            self._set_visible(False)
            self.root.after(150, self._ui_tick)
            return

        info = get_rclient_window_info()
        if not info:
            self._set_visible(False)
            self.root.after(150, self._ui_tick)
            return

        rclient_hwnd, rect = info
        self._last_client_rect = rect
        left, top, right, bottom = rect
        cw = right - left
        ch = bottom - top

        if not self._dragging:
            rx = max(0, min(self._rel_x, cw - self.width))
            ry = max(0, min(self._rel_y, ch - self.height))
            tx, ty = left + rx, top + ry
        else:
            tx, ty = self.root.winfo_x(), self.root.winfo_y()

        if not self._dragging and not is_badge_area_unobstructed(
            rclient_hwnd, self._self_hwnd, (tx, ty, tx + self.width, ty + self.height)
        ):
            self._set_visible(False)
            self.root.after(150, self._ui_tick)
            return

        draw_key = (theme_name, text)
        if draw_key != self._drawn_key:
            self._drawn_key = draw_key
            self._draw_badge_on(self.canvas, theme_name, text)

        if not self._dragging:
            geom = f"{self.width}x{self.height}+{tx}+{ty}"
            if geom != self._last_geom:
                self._last_geom = geom
                self.root.geometry(geom)

        self._set_visible(True)
        self.root.after(150, self._ui_tick)

    def _poll_loop(self) -> None:
        client = LCUClient()
        start_time = time.monotonic()
        seen_client = False
        miss_count = 0

        while self._running:
            if not client.port:
                if not client.connect():
                    ux_up = is_ux_running()
                    if ux_up:
                        seen_client = True
                        miss_count = 0
                        if not is_admin():
                            with self._lock:
                                self._state = ("warn", "双击提权", True)
                        else:
                            with self._lock:
                                self._state = (None, "", False)
                    else:
                        with self._lock:
                            self._state = (None, "", False)
                        if self.auto_exit:
                            if seen_client:
                                miss_count += 1
                                if miss_count >= AUTO_EXIT_MISS_LIMIT:
                                    with self._lock:
                                        self._should_quit = True
                                    return
                            elif time.monotonic() - start_time > AUTO_EXIT_WAIT_TIMEOUT:
                                with self._lock:
                                    self._should_quit = True
                                return
                    time.sleep(POLL_INTERVAL_IDLE)
                    continue

            seen_client = True
            miss_count = 0

            code, phase = client.get_json("/lol-gameflow/v1/gameflow-phase")
            if code == 0:
                with self._lock:
                    self._state = (None, "", False)
                time.sleep(POLL_INTERVAL_IDLE)
                continue

            if phase == "ChampSelect":
                sc, session = client.get_json("/lol-champ-select/v1/session")
                side = extract_team_side(session) if sc == 200 else None
                if side == "blue":
                    with self._lock:
                        self._state = ("blue", "蓝色方", True)
                elif side == "red":
                    with self._lock:
                        self._state = ("red", "红色方", True)
                else:
                    with self._lock:
                        self._state = (None, "", False)
            else:
                with self._lock:
                    self._state = (None, "", False)

            time.sleep(POLL_INTERVAL_CONNECTED)

    def quit(self) -> None:
        self._running = False
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    enable_dpi_awareness()
    demo = None
    relaunch = False
    auto_exit = False
    for arg in sys.argv[1:]:
        if arg.startswith("--demo="):
            demo = arg.split("=", 1)[1].strip()
        elif arg == "--relaunch":
            relaunch = True
        elif arg == "--auto-exit":
            auto_exit = True
    if relaunch:
        time.sleep(0.4)
    if not acquire_single_instance(allow_multiple=bool(demo)):
        return
    app = LiteSideBadgeApp(demo_state=demo, auto_exit=auto_exit)
    app.run()


if __name__ == "__main__":
    main()
