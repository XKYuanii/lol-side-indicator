import base64
import ctypes
from ctypes import wintypes
import json
import random
import re
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from PIL import Image

from badge_renderer import (
    render_3d_bridge_all_frames_bgra,
    render_3d_bridge_dual_frames_bgra,
    render_3d_bridge_first_frame_bgra,
    render_bridge_badge,
    render_hextech_menu_states,
)

APP_DIR = Path(__file__).resolve().parent
ASSETS_DIR = APP_DIR / "assets"
ANIM_3D_DIR = ASSETS_DIR / "3d"
CHAMPIE_DIR = ASSETS_DIR / "champies"
CONFIG_PATH = APP_DIR / "pos.json"

POLL_INTERVAL_CONNECTED = 0.4
POLL_INTERVAL_IDLE = 2.0
AUTO_EXIT_MISS_LIMIT = 3       # ~6s after client closes
AUTO_EXIT_WAIT_TIMEOUT = 900.0 # 15 min if client never starts

# Default relative anchor as ratio of LoL client size (top-left dark blank header)
DEFAULT_REL_X_RATIO = 0.010
DEFAULT_REL_Y_RATIO = 0.002

_MUTEX_HANDLE = None
_RELATED_PROC_HINTS = ("leagueclient", "riotclient", "wegame", "tgp", "cross", "lol")

# Win32 constants
WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

WM_DESTROY = 0x0002
WM_TIMER = 0x0113
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_MOUSEMOVE = 0x0200
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
WM_MOUSELEAVE = 0x02A3
WM_SETCURSOR = 0x0020

TME_LEAVE = 0x00000002
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_MBUTTON = 0x04
VK_ESCAPE = 0x1B
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080

IDC_HAND = 32649

MENU_RANDOM_HERO = 1001
MENU_DELETE_HERO = 1004
MENU_SIZE_UP = 1005
MENU_SIZE_DOWN = 1006
MENU_RESET_POS = 1002
MENU_EXIT = 1003

MIN_USER_SCALE = 0.65
MAX_USER_SCALE = 2.00
SCALE_STEP = 0.15

FO_DELETE = 0x0003
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400

TIMER_TICK_ID = 1
TIMER_ANIM_ID = 2

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
winmm = ctypes.windll.winmm
try:
    dwmapi = ctypes.windll.dwmapi
except Exception:
    dwmapi = None

GW_HWNDPREV = 3
GWL_EXSTYLE = -20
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

QS_ALLINPUT = 0x04FF
PM_REMOVE = 0x0001
WM_QUIT = 0x0012

user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.MsgWaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, wintypes.DWORD]
user32.MsgWaitForMultipleObjects.restype = wintypes.DWORD
user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
user32.PeekMessageW.restype = wintypes.BOOL
winmm.timeBeginPeriod.argtypes = [wintypes.UINT]
winmm.timeBeginPeriod.restype = wintypes.UINT
winmm.timeEndPeriod.argtypes = [wintypes.UINT]
winmm.timeEndPeriod.restype = wintypes.UINT

LRESULT = ctypes.c_ssize_t
WNDPROCTYPE = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.SetCapture.argtypes = [wintypes.HWND]
user32.SetCapture.restype = wintypes.HWND
user32.ReleaseCapture.argtypes = []
user32.ReleaseCapture.restype = wintypes.BOOL
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wintypes.BOOL
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.SetCursor.argtypes = [wintypes.HANDLE]
user32.SetCursor.restype = wintypes.HANDLE
user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.AppendMenuW.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
user32.TrackPopupMenu.restype = wintypes.UINT
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.DestroyMenu.restype = wintypes.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROCTYPE),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("hwndTrack", wintypes.HWND),
        ("dwHoverTime", wintypes.DWORD),
    ]


user32.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
user32.TrackMouseEvent.restype = wintypes.BOOL


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(BITMAPINFO),
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP

user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND,
    wintypes.HDC,
    ctypes.POINTER(wintypes.POINT),
    ctypes.POINTER(wintypes.SIZE),
    wintypes.HDC,
    ctypes.POINTER(wintypes.POINT),
    wintypes.COLORREF,
    ctypes.POINTER(BLENDFUNCTION),
    wintypes.DWORD,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    wintypes.HMENU,
    wintypes.HINSTANCE,
    wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", wintypes.WORD),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


shell32 = ctypes.windll.shell32
shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
shell32.SHFileOperationW.restype = ctypes.c_int


def send_to_recycle_bin(path: Path) -> bool:
    """Move a file to Windows Recycle Bin (recoverable) without confirmation popup."""
    try:
        if not path.exists():
            return False
        op = SHFILEOPSTRUCTW()
        op.hwnd = None
        op.wFunc = FO_DELETE
        op.pFrom = str(path.resolve()) + "\0\0"
        op.pTo = None
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        res = shell32.SHFileOperationW(ctypes.byref(op))
        return res == 0 and not path.exists()
    except Exception:
        return False


def enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def acquire_single_instance(allow_multiple: bool = False) -> bool:
    global _MUTEX_HANDLE
    if allow_multiple:
        return True
    try:
        handle = kernel32.CreateMutexW(None, True, "Local\\LolSideIndicatorSingleton")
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
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(extra_args: list[str] | None = None) -> bool:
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


def find_lol_launcher() -> Path | None:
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
                        cand = Path(install_path) / "WeGameLauncher" / "launcher.exe"
                        if cand.exists():
                            return cand
            except OSError:
                pass
    except Exception:
        pass
    for drive in ("C", "D", "E", "F", "G"):
        for rel in (
            r"WeGameApps\英雄联盟\WeGameLauncher\launcher.exe",
            r"Riot Games\League of Legends\LeagueClient.exe",
        ):
            cand = Path(f"{drive}:\\{rel}")
            if cand.exists():
                return cand
    return None


def launch_lol_client() -> None:
    if is_ux_running():
        return
    launcher = find_lol_launcher()
    if not launcher:
        return
    try:
        subprocess.Popen([str(launcher)], cwd=str(launcher.parent))
    except Exception:
        pass


def _get_process_name_by_hwnd(hwnd: int) -> str:
    if not hwnd:
        return ""
    try:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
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


def get_rclient_window_info() -> tuple[int, tuple[int, int, int, int]] | None:
    try:
        hwnd = user32.FindWindowW("RCLIENT", None)
        if not hwnd:
            return None
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return None
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        if rect.right - rect.left < 200 or rect.bottom - rect.top < 150:
            return None
        return int(hwnd), (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        return None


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


def is_badge_area_unobstructed(
    rclient_hwnd: int,
    self_hwnd: int,
    badge_rect: tuple[int, int, int, int],
) -> bool:
    """Return True if the LoL client region under badge_rect is NOT covered by another normal window.

    Clicking the taskbar, opening Snipping Tool, or moving focus to a non-overlapping window
    will keep the badge visible so screenshots work smoothly; switching to a window that actually
    covers the LoL client badge area hides the badge immediately.
    """
    try:
        bl, bt, br, bb = badge_rect
        badge_area = max(1, (br - bl) * (bb - bt))
        cur = user32.GetWindow(rclient_hwnd, GW_HWNDPREV)
        steps = 0
        while cur and steps < 120:
            steps += 1
            if cur != self_hwnd and user32.IsWindowVisible(cur) and not user32.IsIconic(cur):
                ex_style = user32.GetWindowLongW(cur, GWL_EXSTYLE)
                # Ignore floating toolwindows/overlays
                if not (ex_style & WS_EX_TOOLWINDOW) and not _is_window_cloaked(cur):
                    cls_buf = ctypes.create_unicode_buffer(128)
                    user32.GetClassNameW(cur, cls_buf, 128)
                    cls_lower = cls_buf.value.lower()
                    if cls_lower not in _NON_OCCLUDING_CLASSES:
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


# Fallback championId -> Riot English alias (supplemented live via LCU /lol-game-data/assets/v1/champion-summary.json)
_CHAMPION_ALIAS_FALLBACK: dict[int, str] = {
    1: "Annie", 2: "Olaf", 4: "TwistedFate", 7: "Leblanc", 11: "MasterYi",
    15: "Sivir", 17: "Teemo", 19: "Warwick", 20: "Nunu", 21: "MissFortune",
    22: "Ashe", 25: "Morgana", 30: "Karthus", 31: "Chogath", 36: "DrMundo",
    37: "Sona", 39: "Irelia", 54: "Malphite", 55: "Katarina", 57: "Maokai",
    59: "JarvanIV", 62: "MonkeyKing", 63: "Brand", 64: "LeeSin", 67: "Vayne",
    75: "Nasus", 79: "Gragas", 80: "Pantheon", 81: "Ezreal", 82: "Mordekaiser",
    84: "Akali", 86: "Garen", 92: "Riven", 99: "Lux", 102: "Shyvana",
    103: "Ahri", 107: "Rengar", 122: "Darius", 126: "Jayce", 145: "Kaisa",
    157: "Yasuo", 166: "Akshan", 202: "Jhin", 222: "Jinx", 235: "Senna",
    236: "Lucian", 245: "Ekko", 254: "Vi", 412: "Thresh", 523: "Aphelios",
    555: "Pyke", 777: "Yone", 875: "Sett", 887: "Gwen", 901: "Smolder",
}

_EXTRA_ALIAS_TOKENS: dict[str, list[tuple[str, ...]]] = {
    "monkeyking": [("wukong",)],
    "nunu": [("nunu", "willump")],
    "twistedfate": [("twisted", "fate")],
    "missfortune": [("miss", "fortune")],
    "leesin": [("lee", "sin")],
    "masteryi": [("master", "yi")],
    "drmundo": [("dr", "mundo"), ("mundo",)],
    "jarvaniv": [("jarvan", "iv"), ("jarvan",)],
    "xinzhao": [("xin", "zhao")],
    "aurelionsol": [("aurelion", "sol")],
    "tahmkench": [("tahm", "kench")],
    "chogath": [("cho", "gath")],
    "kaisa": [("kai", "sa")],
    "khazix": [("kha", "zix")],
    "kogmaw": [("kog", "maw")],
    "reksai": [("rek", "sai")],
    "velkoz": [("vel", "koz")],
    "belveth": [("bel", "veth")],
    "ksante": [("k", "sante")],
    "leblanc": [("le", "blanc")],
    "renata": [("renata", "glasc")],
    "fiddlesticks": [("fiddle", "sticks")],
}


def _alias_to_token_patterns(alias: str) -> list[tuple[str, ...]]:
    """Build exact word-token patterns for a Riot champion alias (zero substring false positives)."""
    raw = (alias or "").strip()
    if not raw:
        return []
    joined = re.sub(r"[^a-z0-9]", "", raw.lower())
    if not joined:
        return []
    patterns: list[tuple[str, ...]] = [(joined,)]
    camel_parts = tuple(p.lower() for p in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|\d|\b)|\d+", raw) if p)
    if len(camel_parts) > 1 and camel_parts not in patterns:
        patterns.append(camel_parts)
    for extra in _EXTRA_ALIAS_TOKENS.get(joined, ()):
        if extra not in patterns:
            patterns.append(extra)
    return patterns


def _stem_matches_patterns(stem: str, patterns: list[tuple[str, ...]]) -> bool:
    tokens = tuple(t for t in re.split(r"[^a-z0-9]+", stem.lower()) if t)
    if not tokens:
        return False
    n = len(tokens)
    for pat in patterns:
        m = len(pat)
        if m == 0 or m > n:
            continue
        for i in range(n - m + 1):
            if tokens[i : i + m] == pat:
                return True
    return False


# Chinese skinline / skin-title keywords -> English filename token patterns (supports CN client localized skin names)
_ZH_SKIN_TO_EN_TOKENS: list[tuple[str, tuple[tuple[str, ...], ...]]] = [
    ("西部魔影", (("high", "noon"),)),
    ("西部天使", (("high", "noon"),)),
    ("神王", (("god", "king"),)),
    ("源计划", (("project",),)),
    ("光明哨兵", (("sentinel",),)),
    ("黑夜使者", (("nightbringer",),)),
    ("黎明使者", (("dawnbringer",),)),
    ("暗星尊", (("dark", "cosmic"), ("dark", "star"))),
    ("暗星", (("dark", "star"), ("dark", "cosmic"))),
    ("神拳", (("god", "fist"),)),
    ("龙的传人", (("dragon", "fist"),)),
    ("神龙尊者", (("dragonmancer",),)),
    ("真龙", (("dragonmancer",),)),
    ("昼日", (("dragonmancer",),)),
    ("灵魂莲华", (("spirit", "blossom"),)),
    ("莲华温泉", (("spirit", "blossom", "springs"), ("spirit", "blossom"))),
    ("魔女", (("coven",),)),
    ("屠龙勇士", (("dragonslayer",),)),
    ("剪纸仙灵", (("mythmaker",),)),
    ("青花瓷", (("porcelain",),)),
    ("腥红之月", (("blood", "moon"),)),
    ("咖啡甜心", (("cafe", "cuties"),)),
    ("星之吞噬者", (("star", "nemesis"),)),
    ("星之守护者", (("star", "guardian"),)),
    ("玉剑传说", (("immortal", "journey"), ("valiant", "sword"))),
    ("武剑仙", (("valiant", "sword"),)),
    ("双城之战", (("arcane",),)),
    ("灵能特工", (("psyops",),)),
    ("太空律动", (("space", "groove"),)),
    ("小蜜蜂", (("beemo",), ("bee",))),
    ("欧米伽小队", (("omega", "squad"),)),
    ("小恶魔", (("little", "devil"), ("devil",))),
    ("宇航员", (("astronaut",),)),
    ("大魔王", (("little", "devil"),)),
    ("熊猫", (("panda",),)),
    ("泳池派对", (("pool", "party"),)),
    ("海克斯科技", (("hextech",),)),
    ("霸天", (("mecha",),)),
    ("炼狱", (("infernal",),)),
    ("地狱", (("infernal",),)),
    ("单身贵族", (("archduke",),)),
    ("单身狗", (("space", "groove"),)),
    ("创世魔神", (("worldbreaker",),)),
    ("战地机甲", (("battlecast",),)),
    ("死兆星", (("dark", "star"),)),
    ("战斗学院", (("battle", "academia"),)),
    ("福牛守护者", (("lunar", "beast"),)),
    ("狼神", (("chosen", "of", "the", "wolf"),)),
    ("北极星", (("winterblessed",),)),
    ("品酒大师", (("gragas", "esq"), ("esq",))),
    ("飞车暴走族", (("vandal",),)),
    ("圣诞老人", (("santa",),)),
    ("K/DA", (("k", "da"), ("kda",))),
    ("T1", (("t1",),)),
    ("企鹅", (("pengu",),)),
]


def _skin_name_to_patterns(skin_name: str, champ_alias: str) -> list[tuple[str, ...]]:
    """Extract normalized skin-specific English token patterns from either EN or ZH skin names."""
    patterns: list[tuple[str, ...]] = []
    if not skin_name:
        return patterns
    # 1. Chinese skin-line mappings
    for zh_key, en_pats in _ZH_SKIN_TO_EN_TOKENS:
        if zh_key in skin_name:
            for p in en_pats:
                if p not in patterns:
                    patterns.append(p)
    # 2. English words (minus the champion's own alias tokens)
    champ_tokens: set[str] = set()
    for p in _alias_to_token_patterns(champ_alias):
        champ_tokens.update(p)
    en_words = [
        w
        for w in re.findall(r"[a-z0-9]+", skin_name.lower())
        if w not in champ_tokens and w not in ("the", "of", "and", "prestige", "edition") and len(w) >= 2
    ]
    if en_words:
        full_pat = tuple(en_words)
        if full_pat not in patterns:
            patterns.append(full_pat)
        if len(en_words) >= 2:
            # Also allow 2-word prefix (e.g. "high noon", "god king", "space groove")
            p2 = (en_words[0], en_words[1])
            if p2 not in patterns:
                patterns.append(p2)
        elif len(en_words) == 1 and len(en_words[0]) >= 3:
            p1 = (en_words[0],)
            if p1 not in patterns:
                patterns.append(p1)
    return patterns


def extract_session_info(session: object) -> tuple[str | None, int | None, int | None]:
    if not isinstance(session, dict):
        return None, None, None
    my_team = session.get("myTeam")
    if not isinstance(my_team, list) or not my_team:
        return None, None, None

    local_cell_id = session.get("localPlayerCellId")
    team_val = None
    champ_id = None
    pick_intent = None
    skin_id = None
    if local_cell_id is not None:
        for member in my_team:
            if isinstance(member, dict) and member.get("cellId") == local_cell_id:
                team_val = member.get("team")
                cid = member.get("championId")
                if isinstance(cid, int) and cid > 0:
                    champ_id = cid
                intent = member.get("championPickIntent")
                if isinstance(intent, int) and intent > 0:
                    pick_intent = intent
                sid = member.get("selectedSkinId")
                if isinstance(sid, int) and sid > 0:
                    skin_id = sid
                break
        # In Draft/Blind Pick before locking in, check local player's active pick action
        if champ_id is None:
            actions = session.get("actions")
            if isinstance(actions, list):
                for group in actions:
                    if not isinstance(group, list):
                        continue
                    for act in group:
                        if (
                            isinstance(act, dict)
                            and act.get("actorCellId") == local_cell_id
                            and act.get("type") == "pick"
                        ):
                            cid = act.get("championId")
                            if isinstance(cid, int) and cid > 0:
                                champ_id = cid
        if champ_id is None and pick_intent is not None:
            champ_id = pick_intent
    if team_val is None:
        first = my_team[0]
        if isinstance(first, dict):
            team_val = first.get("team")

    side = None
    if team_val in (1, 100):
        side = "blue"
    elif team_val in (2, 200):
        side = "red"
    return side, champ_id, skin_id


class HeroAssetLibrary:
    """Manages user-supplied local animations (assets/3d/) and static avatars (assets/champies/)."""

    def __init__(self) -> None:
        ANIM_3D_DIR.mkdir(parents=True, exist_ok=True)
        CHAMPIE_DIR.mkdir(parents=True, exist_ok=True)
        self._alias_lock = threading.Lock()
        self._champ_aliases: dict[int, str] = dict(_CHAMPION_ALIAS_FALLBACK)
        self._skin_names: dict[int, str] = {}
        self._chroma_to_base_skin: dict[int, int] = {}
        self._loaded_skin_champs: set[int] = set()

    def update_champion_aliases(self, mapping: dict[int, str]) -> None:
        if not mapping:
            return
        with self._alias_lock:
            self._champ_aliases.update(mapping)

    def has_champion_skins_loaded(self, champion_id: int) -> bool:
        with self._alias_lock:
            return champion_id in self._loaded_skin_champs

    def update_champion_skins(
        self,
        champion_id: int,
        skin_names: dict[int, str],
        chroma_map: dict[int, int],
    ) -> None:
        with self._alias_lock:
            self._skin_names.update(skin_names)
            self._chroma_to_base_skin.update(chroma_map)
            self._loaded_skin_champs.add(champion_id)

    def resolve_base_skin_id(self, skin_id: int | None) -> int | None:
        if not skin_id or skin_id <= 0:
            return None
        with self._alias_lock:
            return self._chroma_to_base_skin.get(skin_id, skin_id)

    def get_skin_name(self, skin_id: int | None) -> str:
        base_sid = self.resolve_base_skin_id(skin_id)
        if not base_sid:
            return ""
        with self._alias_lock:
            return self._skin_names.get(base_sid, "")

    def get_champion_alias(self, champion_id: int | None) -> str:
        if not champion_id or champion_id <= 0:
            return ""
        with self._alias_lock:
            return self._champ_aliases.get(champion_id, "")

    def local_3d_anims(self) -> list[Path]:
        files = []
        for ext in ("*.webp", "*.gif"):
            files.extend(p for p in ANIM_3D_DIR.glob(ext) if p.stat().st_size > 1000)
        return sorted(files)

    def pick_random_3d(self, exclude: Path | None = None) -> Path | None:
        files = self.local_3d_anims()
        if not files:
            return None
        if exclude and len(files) > 1:
            files = [f for f in files if f != exclude]
        return random.choice(files)

    def find_3d_for_champion(self, champion_id: int | None) -> list[Path]:
        alias = self.get_champion_alias(champion_id)
        if not alias:
            return []
        patterns = _alias_to_token_patterns(alias)
        if not patterns:
            return []
        return [p for p in self.local_3d_anims() if _stem_matches_patterns(p.stem, patterns)]

    def find_3d_for_skin(self, champion_id: int | None, skin_id: int | None) -> list[Path]:
        """Find local 3D animations matching the exact selected skin (resolving chromas to parent skin)."""
        base_sid = self.resolve_base_skin_id(skin_id)
        if not base_sid or base_sid <= 0:
            return []
        # 1. Exact numeric skin ID in filename (e.g., lol_nasus_75011.webp or 75011_space_groove_nasus.webp)
        sid_str = str(base_sid)
        all_files = self.local_3d_anims()
        by_id = [p for p in all_files if _stem_matches_patterns(p.stem, [(sid_str,)])]
        if by_id:
            return by_id

        # 2. Match within this champion's files using skin-line / skin-name tokens
        champ_files = self.find_3d_for_champion(champion_id)
        if not champ_files:
            return []
        # Base skin (skinNum == 0): do NOT force ugly base skin over fancy skins unless no fancy skin exists
        if base_sid % 1000 == 0:
            return []
        skin_name = self.get_skin_name(base_sid)
        alias = self.get_champion_alias(champion_id)
        skin_pats = _skin_name_to_patterns(skin_name, alias)
        if not skin_pats:
            return []
        return [p for p in champ_files if _stem_matches_patterns(p.stem, skin_pats)]

    def pick_3d_for_selection(
        self,
        champion_id: int | None,
        skin_id: int | None = None,
        exclude: Path | None = None,
    ) -> Path | None:
        # Tier 1: Exact skin match (including chromas)
        skin_matches = self.find_3d_for_skin(champion_id, skin_id)
        if skin_matches:
            cands = [m for m in skin_matches if m != exclude] if (exclude and len(skin_matches) > 1) else skin_matches
            return random.choice(cands)
        # Tier 2: Same-champion match (prefer styled/TFT/skin assets over plain lol_<champ> base if both exist)
        champ_matches = self.find_3d_for_champion(champion_id)
        if not champ_matches:
            return None
        alias = self.get_champion_alias(champion_id)
        base_stems = {f"lol_{p[0]}" for p in _alias_to_token_patterns(alias) if len(p) == 1}
        styled = [m for m in champ_matches if m.stem.lower() not in base_stems]
        pool = styled if styled else champ_matches
        if exclude and len(pool) > 1:
            pool = [m for m in pool if m != exclude]
        return random.choice(pool)

    def pick_3d_for_champion(self, champion_id: int | None, exclude: Path | None = None) -> Path | None:
        return self.pick_3d_for_selection(champion_id, None, exclude=exclude)

    def local_champies(self) -> list[Path]:
        files = []
        for ext in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
            files.extend(p for p in CHAMPIE_DIR.glob(ext) if p.stat().st_size > 500)
        return sorted(files)

    def pick_random_champie(self, exclude: Path | None = None) -> Path | None:
        files = self.local_champies()
        if not files:
            return None
        if exclude and len(files) > 1:
            files = [f for f in files if f != exclude]
        return random.choice(files)

    def get_champie_for(self, champion_id: int | None, fallback: Path | None) -> Path | None:
        alias = self.get_champion_alias(champion_id)
        if alias:
            patterns = _alias_to_token_patterns(alias)
            if patterns:
                matches = [p for p in self.local_champies() if _stem_matches_patterns(p.stem, patterns)]
                if matches:
                    return matches[0]
        return fallback


def pil_to_premult_bgra(image: Image.Image) -> bytes:
    return image.convert("RGBa").tobytes("raw", "BGRa")


class LayeredSurface:
    """Reusable Win32 32-bit DIB surface for near-zero-CPU animated UpdateLayeredWindow pushes."""

    def __init__(self, hwnd: int) -> None:
        self.hwnd = hwnd
        self.w = 0
        self.h = 0
        self._screen_dc = user32.GetDC(None)
        self._mem_dc = gdi32.CreateCompatibleDC(self._screen_dc)
        self._hbitmap = None
        self._old_bmp = None
        self._bits_ptr = ctypes.c_void_p()

    def _ensure_size(self, w: int, h: int) -> bool:
        if self._hbitmap and self.w == w and self.h == h:
            return True
        self._free_bitmap()
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(
            self._mem_dc,
            ctypes.byref(bmi),
            DIB_RGB_COLORS,
            ctypes.byref(bits),
            None,
            0,
        )
        if not hbmp:
            return False
        self._old_bmp = gdi32.SelectObject(self._mem_dc, hbmp)
        self._hbitmap = hbmp
        self._bits_ptr = bits
        self.w, self.h = w, h
        return True

    def present(self, bgra: bytes, w: int, h: int, x: int, y: int) -> None:
        if not self._ensure_size(w, h):
            return
        ctypes.memmove(self._bits_ptr, bgra, len(bgra))
        pt_dst = wintypes.POINT(int(x), int(y))
        sz = wintypes.SIZE(w, h)
        pt_src = wintypes.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(
            self.hwnd,
            self._screen_dc,
            ctypes.byref(pt_dst),
            ctypes.byref(sz),
            self._mem_dc,
            ctypes.byref(pt_src),
            0,
            ctypes.byref(blend),
            ULW_ALPHA,
        )

    def _free_bitmap(self) -> None:
        if self._hbitmap:
            if self._old_bmp:
                gdi32.SelectObject(self._mem_dc, self._old_bmp)
                self._old_bmp = None
            gdi32.DeleteObject(self._hbitmap)
            self._hbitmap = None

    def close(self) -> None:
        self._free_bitmap()
        if self._mem_dc:
            gdi32.DeleteDC(self._mem_dc)
            self._mem_dc = None
        if self._screen_dc:
            user32.ReleaseDC(None, self._screen_dc)
            self._screen_dc = None


class LayeredBadgeApp:
    def __init__(
        self,
        demo_mode: str | None = None,
        auto_exit: bool = False,
        demo_hero: str | None = None,
    ) -> None:
        self.demo_mode = demo_mode
        self.auto_exit = auto_exit
        self.library = HeroAssetLibrary()
        self._running = True
        self._should_quit = False
        self._lock = threading.Lock()

        self._poll_state: tuple[str | None, int | None, int | None, int] = (None, None, None, 0)
        self._last_session_token = -1
        self._last_champ_id: int | None = None
        self._last_skin_id: int | None = None
        picked_3d: Path | None = None
        if demo_hero:
            cand = ANIM_3D_DIR / demo_hero
            if cand.exists():
                picked_3d = cand
        self._default_3d: Path | None = picked_3d or self.library.pick_random_3d()
        self._session_3d: Path | None = self._default_3d
        self._session_champie: Path | None = self.library.pick_random_champie()
        self._override_random_only = False

        # Active precomputed animation frames (premultiplied BGRA bytes)
        self._rendered_key: tuple[str, str, int, int] | None = None
        self._frames_bgra: list[bytes] = []
        self._frame_idx = 0
        self._frame_interval_s = 1.0 / 60.0
        self._anim_t0 = 0.0
        self._high_res_timer_on = False
        self._load_gen = 0
        self._pending_anim: tuple[int, list[bytes], list[bytes] | None, float] | None = None

        # Secondary preview window for side-by-side Red showcase
        self._extra_hwnd = 0
        self._extra_surface: LayeredSurface | None = None
        self._extra_frames_bgra: list[bytes] = []
        self._extra_x = 0
        self._extra_y = 0

        self._visible = False
        self._win_x = 0
        self._win_y = 0
        self._win_w = 320
        self._win_h = 256
        self._last_client_rect: tuple[int, int, int, int] | None = None
        self._rx_ratio, self._ry_ratio, self._user_scale = self._load_config()

        self._dragging = False
        self._drag_hwnd = 0
        self._drag_start_cursor = (0, 0)
        self._drag_start_win = (0, 0)

        self._hwnd = 0
        self._surface: LayeredSurface | None = None
        self._menu_hwnd = 0
        self._menu_surface: LayeredSurface | None = None
        self._menu_visible = False
        self._menu_x = 0
        self._menu_y = 0
        self._menu_w = 0
        self._menu_h = 0
        self._menu_hits: list[tuple[int, int, int, int, int]] = []
        self._menu_states: dict[int, bytes] = {}
        self._menu_hover_cmd = -1
        self._menu_armed = False
        self._menu_prev_btn_down = False
        self._menu_tracking_leave = False
        self._wndproc = WNDPROCTYPE(self._handle_msg)
        self._class_name = f"LolSide3DWnd_{id(self)}"
        self._hinstance = kernel32.GetModuleHandleW(None)

    def _load_config(self) -> tuple[float, float, float]:
        rx, ry, sc = DEFAULT_REL_X_RATIO, DEFAULT_REL_Y_RATIO, 1.0
        try:
            if CONFIG_PATH.exists():
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if "rx_ratio" in data and "ry_ratio" in data:
                    rx = max(0.0, min(0.90, float(data["rx_ratio"])))
                    ry = max(0.0, min(0.86, float(data["ry_ratio"])))
                if "scale" in data:
                    sc = max(MIN_USER_SCALE, min(MAX_USER_SCALE, float(data["scale"])))
        except Exception:
            pass
        return rx, ry, sc

    def _save_config(self) -> None:
        try:
            CONFIG_PATH.write_text(
                json.dumps({
                    "rx_ratio": round(self._rx_ratio, 4),
                    "ry_ratio": round(self._ry_ratio, 4),
                    "scale": round(self._user_scale, 2),
                }),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _adjust_scale(self, delta: float) -> None:
        new_scale = round(max(MIN_USER_SCALE, min(MAX_USER_SCALE, self._user_scale + delta)), 2)
        if abs(new_scale - self._user_scale) < 1e-4:
            return
        self._user_scale = new_scale
        self._save_config()
        self._rendered_key = None
        if self.demo_mode:
            self._start_demo()

    def _create_layered_hwnd(self, title: str, x: int, y: int, w: int, h: int) -> int:
        ex_style = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        hwnd = user32.CreateWindowExW(
            ex_style,
            self._class_name,
            title,
            WS_POPUP,
            x,
            y,
            w,
            h,
            None,
            None,
            self._hinstance,
            None,
        )
        if not hwnd:
            raise RuntimeError("Failed to create layered window")
        return int(hwnd)

    def _register_and_create(self) -> None:
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = self._hinstance
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_HAND))
        wc.lpszClassName = self._class_name
        user32.RegisterClassExW(ctypes.byref(wc))

        self._hwnd = self._create_layered_hwnd("LolSide3D", 0, 0, self._win_w, self._win_h)
        self._surface = LayeredSurface(self._hwnd)

    def _enable_high_res_timer(self, enable: bool) -> None:
        if enable and not self._high_res_timer_on:
            try:
                winmm.timeBeginPeriod(1)
                self._high_res_timer_on = True
            except Exception:
                pass
        elif not enable and self._high_res_timer_on:
            try:
                winmm.timeEndPeriod(1)
            except Exception:
                pass
            self._high_res_timer_on = False

    def _hide_context_menu(self) -> None:
        if not self._menu_visible:
            return
        self._menu_visible = False
        self._menu_hover_cmd = -1
        self._menu_armed = False
        self._menu_prev_btn_down = False
        self._menu_tracking_leave = False
        if self._menu_hwnd:
            user32.ShowWindow(self._menu_hwnd, SW_HIDE)

    def _poll_menu_dismiss(self) -> None:
        if not self._menu_visible:
            return
        if user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
            self._hide_context_menu()
            return
        btn_down = bool(
            (user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
            or (user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000)
            or (user32.GetAsyncKeyState(VK_MBUTTON) & 0x8000)
        )
        if not self._menu_armed:
            if not btn_down:
                self._menu_armed = True
                self._menu_prev_btn_down = False
            return
        if btn_down and not self._menu_prev_btn_down:
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            pad = 10
            inside = (
                (self._menu_x + pad) <= pt.x <= (self._menu_x + self._menu_w - pad)
                and (self._menu_y + pad) <= pt.y <= (self._menu_y + self._menu_h - pad)
            )
            if not inside:
                self._hide_context_menu()
                return
        self._menu_prev_btn_down = btn_down

    def _hit_test_menu(self, lx: int, ly: int) -> int:
        for x0, y0, x1, y1, cmd_id in self._menu_hits:
            if x0 <= lx <= x1 and y0 <= ly <= y1:
                return cmd_id
        return -1

    def _execute_menu_cmd(self, cmd: int) -> None:
        if cmd == MENU_RANDOM_HERO:
            if self._session_3d:
                self._session_3d = self.library.pick_random_3d(exclude=self._session_3d)
            else:
                self._session_champie = self.library.pick_random_champie(exclude=self._session_champie)
                self._override_random_only = True
            self._rendered_key = None
            if self.demo_mode:
                self._start_demo()
        elif cmd == MENU_DELETE_HERO:
            current = self._session_3d
            if current and current.exists():
                send_to_recycle_bin(current)
            if current == self._default_3d:
                self._default_3d = self.library.pick_random_3d()
            if not self.demo_mode and self._last_champ_id:
                matched = self.library.pick_3d_for_selection(self._last_champ_id, self._last_skin_id)
                self._session_3d = matched if matched else self._default_3d
            else:
                self._session_3d = self.library.pick_random_3d()
            self._rendered_key = None
            if self.demo_mode:
                self._start_demo()
        elif cmd == MENU_SIZE_UP:
            self._adjust_scale(SCALE_STEP)
        elif cmd == MENU_SIZE_DOWN:
            self._adjust_scale(-SCALE_STEP)
        elif cmd == MENU_RESET_POS:
            self._rx_ratio = DEFAULT_REL_X_RATIO
            self._ry_ratio = DEFAULT_REL_Y_RATIO
            self._user_scale = 1.0
            self._save_config()
            self._rendered_key = None
            if self.demo_mode:
                self._start_demo()
        elif cmd == MENU_EXIT:
            self._quit_now()

    def _show_context_menu(self, _target_hwnd: int) -> None:
        entries: list[tuple[int, str, bool]] = []
        if len(self.library.local_3d_anims()) > 1 or not self._session_3d:
            entries.append((MENU_RANDOM_HERO, "换个英雄", False))
        if self._session_3d and self._session_3d.exists():
            entries.append((MENU_DELETE_HERO, "删除当前英雄", True))
        if entries:
            entries.append((0, "", False))
        entries.extend(
            [
                (MENU_SIZE_UP, "放大", False),
                (MENU_SIZE_DOWN, "缩小", False),
                (MENU_RESET_POS, "重置大小与位置", False),
                (0, "", False),
                (MENU_EXIT, "退出", False),
            ]
        )

        mw, mh, hits, states = render_hextech_menu_states(entries)
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))

        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN) or user32.GetSystemMetrics(0)
        vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN) or user32.GetSystemMetrics(1)
        pad = 10
        mx = pt.x - pad + 4
        my = pt.y - pad + 4
        if mx + mw - pad > vx + vw:
            mx = pt.x - mw + pad - 4
        if my + mh - pad > vy + vh:
            my = pt.y - mh + pad - 4
        mx = max(vx, min(mx, vx + vw - mw))
        my = max(vy, min(my, vy + vh - mh))

        if not self._menu_hwnd:
            self._menu_hwnd = self._create_layered_hwnd("LolSideMenu", mx, my, mw, mh)
            self._menu_surface = LayeredSurface(self._menu_hwnd)

        self._menu_x, self._menu_y = mx, my
        self._menu_w, self._menu_h = mw, mh
        self._menu_hits = hits
        self._menu_states = states
        self._menu_hover_cmd = -1
        self._menu_armed = False
        self._menu_prev_btn_down = True
        self._menu_tracking_leave = False

        if self._menu_surface:
            self._menu_surface.present(states[-1], mw, mh, mx, my)
        user32.SetWindowPos(self._menu_hwnd, HWND_TOPMOST, mx, my, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)
        user32.ShowWindow(self._menu_hwnd, SW_SHOWNOACTIVATE)
        self._menu_visible = True

    def _quit_now(self) -> None:
        self._running = False
        self._load_gen += 1
        self._hide_context_menu()
        self._enable_high_res_timer(False)
        if self._hwnd:
            user32.KillTimer(self._hwnd, TIMER_TICK_ID)
        if self._menu_surface:
            self._menu_surface.close()
            self._menu_surface = None
        if self._extra_surface:
            self._extra_surface.close()
            self._extra_surface = None
        if self._surface:
            self._surface.close()
            self._surface = None
        if self._menu_hwnd:
            user32.DestroyWindow(self._menu_hwnd)
            self._menu_hwnd = 0
        if self._extra_hwnd:
            user32.DestroyWindow(self._extra_hwnd)
            self._extra_hwnd = 0
        if self._hwnd:
            user32.DestroyWindow(self._hwnd)
            self._hwnd = 0
        user32.PostQuitMessage(0)

    def _present_frame_at(self, now: float) -> None:
        n = len(self._frames_bgra)
        if not self._visible or n <= 1 or not self._surface:
            return
        idx = int((now - self._anim_t0) / self._frame_interval_s) % n
        if idx == self._frame_idx:
            return
        self._frame_idx = idx
        self._surface.present(
            self._frames_bgra[idx],
            self._win_w,
            self._win_h,
            self._win_x,
            self._win_y,
        )
        if self._extra_surface and self._extra_frames_bgra:
            idx2 = idx % len(self._extra_frames_bgra)
            self._extra_surface.present(
                self._extra_frames_bgra[idx2],
                self._win_w,
                self._win_h,
                self._extra_x,
                self._extra_y,
            )

    def _handle_msg(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if hwnd == self._menu_hwnd:
            if msg == WM_SETCURSOR:
                user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(IDC_HAND)))
                return 1
            if msg == WM_MOUSEMOVE:
                lx = ctypes.c_short(lparam & 0xFFFF).value
                ly = ctypes.c_short((lparam >> 16) & 0xFFFF).value
                if not self._menu_tracking_leave:
                    tme = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), TME_LEAVE, hwnd, 0)
                    user32.TrackMouseEvent(ctypes.byref(tme))
                    self._menu_tracking_leave = True
                hov = self._hit_test_menu(lx, ly)
                if hov != self._menu_hover_cmd and self._menu_surface:
                    self._menu_hover_cmd = hov
                    bgra = self._menu_states.get(hov) or self._menu_states.get(-1)
                    if bgra:
                        self._menu_surface.present(bgra, self._menu_w, self._menu_h, self._menu_x, self._menu_y)
                return 0
            if msg == WM_MOUSELEAVE:
                self._menu_tracking_leave = False
                if self._menu_hover_cmd != -1 and self._menu_surface:
                    self._menu_hover_cmd = -1
                    bgra = self._menu_states.get(-1)
                    if bgra:
                        self._menu_surface.present(bgra, self._menu_w, self._menu_h, self._menu_x, self._menu_y)
                return 0
            if msg == WM_LBUTTONDOWN:
                return 0
            if msg == WM_LBUTTONUP:
                lx = ctypes.c_short(lparam & 0xFFFF).value
                ly = ctypes.c_short((lparam >> 16) & 0xFFFF).value
                cmd = self._hit_test_menu(lx, ly)
                self._hide_context_menu()
                if cmd > 0:
                    self._execute_menu_cmd(cmd)
                return 0
            if msg == WM_RBUTTONUP:
                self._hide_context_menu()
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        if msg == WM_TIMER:
            if wparam == TIMER_TICK_ID:
                self._on_tick()
                return 0
        if msg == WM_SETCURSOR:
            user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(IDC_HAND)))
            return 1
        if msg == WM_LBUTTONDOWN and hwnd in (self._hwnd, self._extra_hwnd):
            self._hide_context_menu()
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            self._dragging = True
            self._drag_hwnd = hwnd
            self._drag_start_cursor = (pt.x, pt.y)
            if hwnd == self._hwnd:
                self._drag_start_win = (self._win_x, self._win_y)
            else:
                self._drag_start_win = (self._extra_x, self._extra_y)
            user32.SetCapture(hwnd)
            return 0
        if msg == WM_MOUSEMOVE and self._dragging and hwnd == self._drag_hwnd:
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            nx = self._drag_start_win[0] + (pt.x - self._drag_start_cursor[0])
            ny = self._drag_start_win[1] + (pt.y - self._drag_start_cursor[1])
            if hwnd == self._hwnd:
                self._win_x, self._win_y = nx, ny
            else:
                self._extra_x, self._extra_y = nx, ny
            user32.SetWindowPos(hwnd, HWND_TOPMOST, nx, ny, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)
            return 0
        if msg == WM_LBUTTONUP and self._dragging and hwnd == self._drag_hwnd:
            self._dragging = False
            self._drag_hwnd = 0
            user32.ReleaseCapture()
            if hwnd == self._hwnd and self._last_client_rect and not self.demo_mode:
                left, top, right, bottom = self._last_client_rect
                cw = max(1, right - left)
                ch = max(1, bottom - top)
                self._rx_ratio = max(0.0, min((self._win_x - left) / cw, 0.90))
                self._ry_ratio = max(0.0, min((self._win_y - top) / ch, 0.86))
                self._save_config()
            return 0
        if msg == WM_MOUSEWHEEL:
            self._hide_context_menu()
            wheel_delta = ctypes.c_short((wparam >> 16) & 0xFFFF).value
            if wheel_delta > 0:
                self._adjust_scale(SCALE_STEP)
            elif wheel_delta < 0:
                self._adjust_scale(-SCALE_STEP)
            return 0
        if msg == WM_RBUTTONUP:
            self._show_context_menu(hwnd)
            return 0
        if msg == WM_DESTROY and hwnd == self._hwnd:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _set_visible(self, show: bool) -> None:
        if show and not self._visible:
            user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            self._visible = True
            self._anim_t0 = time.perf_counter()
            if len(self._frames_bgra) > 1:
                self._enable_high_res_timer(True)
        elif not show and self._visible:
            self._hide_context_menu()
            user32.ShowWindow(self._hwnd, SW_HIDE)
            self._visible = False
            self._enable_high_res_timer(False)

    def _apply_pending_anim(self) -> None:
        with self._lock:
            pending = self._pending_anim
            self._pending_anim = None
        if not pending:
            return
        gen, primary_bgra, extra_bgra, interval_s = pending
        if gen != self._load_gen or not primary_bgra:
            return
        self._frames_bgra = primary_bgra
        if extra_bgra is not None:
            self._extra_frames_bgra = extra_bgra
        self._frame_interval_s = interval_s
        self._frame_idx = 0
        self._anim_t0 = time.perf_counter()
        if self._visible and self._surface:
            self._surface.present(
                self._frames_bgra[0],
                self._win_w,
                self._win_h,
                self._win_x,
                self._win_y,
            )
            if self._extra_surface and self._extra_frames_bgra:
                self._extra_surface.present(
                    self._extra_frames_bgra[0],
                    self._win_w,
                    self._win_h,
                    self._extra_x,
                    self._extra_y,
                )
            if len(self._frames_bgra) > 1:
                self._enable_high_res_timer(True)

    def _build_frames(self, side: str, anim_3d: Path | None, champie: Path | None, bw: int, bh: int) -> None:
        self._load_gen += 1
        gen = self._load_gen
        with self._lock:
            self._pending_anim = None
        if anim_3d and anim_3d.exists():
            first_bgra, interval_s = render_3d_bridge_first_frame_bgra(side, anim_3d, bw, bh)
            self._frames_bgra = [first_bgra]
            self._frame_interval_s = interval_s
            self._frame_idx = 0
            self._anim_t0 = time.perf_counter()

            def _loader() -> None:
                res = render_3d_bridge_all_frames_bgra(
                    side,
                    anim_3d,
                    bw,
                    bh,
                    cancel_check=lambda: (not self._running) or (self._load_gen != gen),
                )
                if res is None:
                    return
                frames_bgra, iv = res
                with self._lock:
                    if self._load_gen == gen and self._running:
                        self._pending_anim = (gen, frames_bgra, None, iv)

            threading.Thread(target=_loader, daemon=True).start()
        else:
            img = render_bridge_badge(side, champie, bw, bh)
            self._frames_bgra = [pil_to_premult_bgra(img)]
            self._frame_interval_s = 0.1
            self._frame_idx = 0
            self._anim_t0 = time.perf_counter()

    def _on_tick(self) -> None:
        self._apply_pending_anim()
        with self._lock:
            should_quit = self._should_quit
            side, champ_id, skin_id, session_token = self._poll_state

        if should_quit:
            self._quit_now()
            return

        if not side:
            self._set_visible(False)
            if self._frames_bgra or self._rendered_key is not None:
                self._load_gen += 1
                self._frames_bgra.clear()
                self._rendered_key = None
            return

        info = get_rclient_window_info()
        if not info:
            self._set_visible(False)
            return

        rclient_hwnd, rect = info
        self._last_client_rect = rect

        if session_token != self._last_session_token:
            self._last_session_token = session_token
            self._override_random_only = False
            self._last_champ_id = None
            self._last_skin_id = None
            self._default_3d = self.library.pick_random_3d(exclude=self._default_3d)
            self._session_3d = self._default_3d
            self._session_champie = self.library.pick_random_champie(exclude=self._session_champie)

        resolved_skin = self.library.resolve_base_skin_id(skin_id)
        if champ_id != self._last_champ_id or resolved_skin != self._last_skin_id:
            prev_champ = self._last_champ_id
            self._last_champ_id = champ_id
            self._last_skin_id = resolved_skin
            self._override_random_only = False
            if champ_id:
                if prev_champ == champ_id:
                    # User switched skin on the same champion: switch immediately if exact skin exists
                    exact = self.library.find_3d_for_skin(champ_id, resolved_skin)
                    if exact:
                        self._session_3d = random.choice(exact)
                    elif self._session_3d is None or self._session_3d not in self.library.find_3d_for_champion(champ_id):
                        matched = self.library.pick_3d_for_selection(champ_id, resolved_skin)
                        self._session_3d = matched if matched else self._default_3d
                else:
                    matched = self.library.pick_3d_for_selection(champ_id, resolved_skin)
                    self._session_3d = matched if matched else self._default_3d
            else:
                self._session_3d = self._default_3d

        anim_3d = self._session_3d
        champie = (
            self._session_champie
            if self._override_random_only
            else self.library.get_champie_for(champ_id, self._session_champie)
        )

        left, top, right, bottom = rect
        cw = right - left
        ch = bottom - top
        bw = max(168, int(round(cw * 226 / 1280 * self._user_scale)))
        bh = max(134, int(round(bw * 0.80)))

        if not self._dragging:
            rx = max(0, min(int(round(cw * self._rx_ratio)), cw - bw))
            ry = max(0, min(int(round(ch * self._ry_ratio)), ch - bh))
            tx, ty = left + rx, top + ry
        else:
            tx, ty = self._win_x, self._win_y

        if not self._dragging and not is_badge_area_unobstructed(
            rclient_hwnd, self._hwnd, (tx, ty, tx + bw, ty + bh)
        ):
            self._set_visible(False)
            return

        asset_key = str(anim_3d) if anim_3d else (str(champie) if champie else "")
        rkey = (side, asset_key, bw, bh)
        if rkey != self._rendered_key:
            self._rendered_key = rkey
            self._win_w, self._win_h = bw, bh
            self._win_x, self._win_y = tx, ty
            self._build_frames(side, anim_3d, champie, bw, bh)
            if self._surface and self._frames_bgra:
                self._surface.present(self._frames_bgra[0], bw, bh, tx, ty)
            if self._visible and len(self._frames_bgra) > 1:
                self._enable_high_res_timer(True)
        elif tx != self._win_x or ty != self._win_y:
            self._win_x, self._win_y = tx, ty
            user32.SetWindowPos(self._hwnd, HWND_TOPMOST, tx, ty, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)

        self._set_visible(True)

    def _start_demo(self) -> None:
        anim_3d = self._session_3d
        champie = self._session_champie
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        bw = max(180, int(round(320 * self._user_scale)))
        bh = max(144, int(round(bw * 0.80)))

        if self.demo_mode in ("preview", "3d"):
            gap = 40
            if not self._extra_hwnd:
                bx = (sw - bw * 2 - gap) // 2
                by = int(sh * 0.16)
                rx = bx + bw + gap
                ry = by
                self._win_x, self._win_y = bx, by
                self._extra_x, self._extra_y = rx, ry
            else:
                bx, by = self._win_x, self._win_y
                rx, ry = self._extra_x, self._extra_y

            self._win_w, self._win_h = bw, bh
            self._load_gen += 1
            gen = self._load_gen
            with self._lock:
                self._pending_anim = None

            if not self._extra_hwnd:
                self._extra_hwnd = self._create_layered_hwnd("LolSide3DRed", rx, ry, bw, bh)
                self._extra_surface = LayeredSurface(self._extra_hwnd)

            if anim_3d and anim_3d.exists():
                b0, iv = render_3d_bridge_first_frame_bgra("blue", anim_3d, bw, bh)
                r0, _ = render_3d_bridge_first_frame_bgra("red", anim_3d, bw, bh)
                self._frames_bgra = [b0]
                self._extra_frames_bgra = [r0]
                self._frame_interval_s = iv
                self._frame_idx = 0
                self._anim_t0 = time.perf_counter()

                def _dual_loader() -> None:
                    res = render_3d_bridge_dual_frames_bgra(
                        anim_3d,
                        bw,
                        bh,
                        cancel_check=lambda: (not self._running) or (self._load_gen != gen),
                    )
                    if res is None:
                        return
                    b_list, r_list, iv_all = res
                    with self._lock:
                        if self._load_gen == gen and self._running:
                            self._pending_anim = (gen, b_list, r_list, iv_all)

                threading.Thread(target=_dual_loader, daemon=True).start()
            else:
                blue_im = render_bridge_badge("blue", champie, bw, bh)
                red_im = render_bridge_badge("red", champie, bw, bh)
                self._frames_bgra = [pil_to_premult_bgra(blue_im)]
                self._extra_frames_bgra = [pil_to_premult_bgra(red_im)]
                self._frame_interval_s = 0.1

            if self._surface and self._frames_bgra:
                self._surface.present(self._frames_bgra[0], bw, bh, bx, by)
            user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            if self._extra_surface and self._extra_frames_bgra:
                self._extra_surface.present(self._extra_frames_bgra[0], bw, bh, rx, ry)
            user32.ShowWindow(self._extra_hwnd, SW_SHOWNOACTIVATE)

            self._visible = True
            self._anim_t0 = time.perf_counter()
            if len(self._frames_bgra) > 1:
                self._enable_high_res_timer(True)
        else:
            side = "red" if self.demo_mode == "red" else "blue"
            bx = (sw - bw) // 2
            by = int(sh * 0.18)
            self._win_w, self._win_h = bw, bh
            self._win_x, self._win_y = bx, by
            self._build_frames(side, anim_3d, champie, bw, bh)
            if self._surface and self._frames_bgra:
                self._surface.present(self._frames_bgra[0], bw, bh, bx, by)
            user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            self._visible = True
            self._anim_t0 = time.perf_counter()
            if len(self._frames_bgra) > 1:
                self._enable_high_res_timer(True)

    def _poll_loop(self) -> None:
        client = LCUClient()
        start_time = time.monotonic()
        seen_client = False
        miss_count = 0
        in_champ_select = False
        session_token = 0
        champ_summary_loaded = False

        while self._running:
            if not client.port:
                champ_summary_loaded = False
                if not client.connect():
                    in_champ_select = False
                    with self._lock:
                        self._poll_state = (None, None, None, session_token)
                    ux_up = is_ux_running()
                    if ux_up:
                        seen_client = True
                        miss_count = 0
                    else:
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

            if not champ_summary_loaded:
                sc_sum, summary = client.get_json("/lol-game-data/assets/v1/champion-summary.json")
                if sc_sum == 200 and isinstance(summary, list):
                    mapping: dict[int, str] = {}
                    for item in summary:
                        if isinstance(item, dict):
                            cid = item.get("id")
                            alias = item.get("alias")
                            if isinstance(cid, int) and cid > 0 and isinstance(alias, str) and alias:
                                mapping[cid] = alias
                    if mapping:
                        self.library.update_champion_aliases(mapping)
                        champ_summary_loaded = True

            code, phase = client.get_json("/lol-gameflow/v1/gameflow-phase")
            if code == 0:
                in_champ_select = False
                with self._lock:
                    self._poll_state = (None, None, session_token)
                time.sleep(POLL_INTERVAL_IDLE)
                continue

            if phase == "ChampSelect":
                if not in_champ_select:
                    in_champ_select = True
                    session_token += 1
                sc, session = client.get_json("/lol-champ-select/v1/session")
                side, champ_id, skin_id = extract_session_info(session) if sc == 200 else (None, None, None)
                if champ_id and not self.library.has_champion_skins_loaded(champ_id):
                    sc_sk, cdata = client.get_json(f"/lol-game-data/assets/v1/champions/{champ_id}.json")
                    if sc_sk == 200 and isinstance(cdata, dict):
                        snames: dict[int, str] = {}
                        cmap: dict[int, int] = {}
                        for sk in cdata.get("skins") or []:
                            if not isinstance(sk, dict):
                                continue
                            sid = sk.get("id")
                            sname = sk.get("name")
                            if isinstance(sid, int) and sid > 0:
                                if isinstance(sname, str) and sname:
                                    snames[sid] = sname
                                for ch in sk.get("chromas") or []:
                                    if isinstance(ch, dict) and isinstance(ch.get("id"), int):
                                        cmap[ch["id"]] = sid
                        self.library.update_champion_skins(champ_id, snames, cmap)
                with self._lock:
                    self._poll_state = (side, champ_id, skin_id, session_token)
            else:
                in_champ_select = False
                with self._lock:
                    self._poll_state = (None, None, None, session_token)

            time.sleep(POLL_INTERVAL_CONNECTED)

    def run(self) -> None:
        self._register_and_create()

        if self.demo_mode in ("preview", "3d", "blue", "red"):
            self._start_demo()
        else:
            threading.Thread(target=self._poll_loop, daemon=True).start()
            user32.SetTimer(self._hwnd, TIMER_TICK_ID, 140, None)

        msg = wintypes.MSG()
        try:
            while self._running:
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    if msg.message == WM_QUIT:
                        return
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))

                if not self._running:
                    break

                if self._pending_anim is not None:
                    self._apply_pending_anim()
                if self._menu_visible:
                    self._poll_menu_dismiss()

                if self._visible and len(self._frames_bgra) > 1:
                    now = time.perf_counter()
                    self._present_frame_at(now)
                    elapsed = now - self._anim_t0
                    next_step = int(elapsed / self._frame_interval_s) + 1
                    rem_s = self._anim_t0 + next_step * self._frame_interval_s - time.perf_counter()
                    if rem_s > 0.0022:
                        wait_ms = max(1, int((rem_s - 0.0012) * 1000))
                        user32.MsgWaitForMultipleObjects(0, None, False, min(wait_ms, 20), QS_ALLINPUT)
                    elif rem_s > 0:
                        time.sleep(0)
                else:
                    wait_idle = 16 if self._menu_visible else 140
                    user32.MsgWaitForMultipleObjects(0, None, False, wait_idle, QS_ALLINPUT)
        finally:
            self._enable_high_res_timer(False)


def main() -> None:
    enable_dpi_awareness()
    demo = None
    demo_hero = None
    relaunch = False
    launch_lol = False
    auto_exit = False
    for arg in sys.argv[1:]:
        if arg.startswith("--demo="):
            demo = arg.split("=", 1)[1].strip()
        elif arg.startswith("--hero="):
            demo_hero = arg.split("=", 1)[1].strip()
        elif arg == "--relaunch":
            relaunch = True
        elif arg == "--launch-lol":
            launch_lol = True
        elif arg == "--auto-exit":
            auto_exit = True

    if launch_lol:
        launch_lol_client()
        if not is_admin():
            extra = ["--auto-exit"] if auto_exit else None
            relaunch_as_admin(extra_args=extra)
            return

    if relaunch:
        time.sleep(0.4)
    if not acquire_single_instance(allow_multiple=bool(demo)):
        return
    app = LayeredBadgeApp(demo_mode=demo, auto_exit=auto_exit, demo_hero=demo_hero)
    app.run()


if __name__ == "__main__":
    main()
