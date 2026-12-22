"""Windows native borderless-chrome, theme, DPI work-area sizing, and window controls."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import functools
import importlib.metadata
import os
from pathlib import Path
import threading
import time
from typing import Callable, Optional, Tuple

if os.name == "nt":
    import winreg


WINDOW_TITLE = "APK / HAP 安装工具"
SINGLE_INSTANCE_MUTEX_NAME = r"Local\install_new_apk_hap_single_instance_v1"

DEFAULT_WINDOW_WIDTH = 860
DEFAULT_WINDOW_HEIGHT = 860
MIN_WINDOW_WIDTH = 700
MIN_WINDOW_HEIGHT = 660

_ERROR_ACCESS_DENIED = 5
_ERROR_ALREADY_EXISTS = 183

_SPI_GETWORKAREA = 0x0030
_GWLP_WNDPROC = -4
_WM_CLOSE = 0x0010
_WM_NCDESTROY = 0x0082
_WM_NCCALCSIZE = 0x0083
_WM_NCLBUTTONDOWN = 0x00A1
_WM_SYSCOMMAND = 0x0112
_SC_MINIMIZE = 0xF020
_SC_MAXIMIZE = 0xF030
_SC_RESTORE = 0xF120
_SW_SHOW = 5
_SW_RESTORE = 9
_HTCAPTION = 2
_HTLEFT = 10
_HTRIGHT = 11
_HTTOP = 12
_HTTOPLEFT = 13
_HTTOPRIGHT = 14
_HTBOTTOM = 15
_HTBOTTOMLEFT = 16
_HTBOTTOMRIGHT = 17

_RESIZE_HIT_MAP = {
    "left": _HTLEFT,
    "right": _HTRIGHT,
    "top": _HTTOP,
    "top-left": _HTTOPLEFT,
    "top-right": _HTTOPRIGHT,
    "bottom": _HTBOTTOM,
    "bottom-left": _HTBOTTOMLEFT,
    "bottom-right": _HTBOTTOMRIGHT,
}

_SM_CXFRAME = 32
_SM_CYFRAME = 33
_SM_CXPADDEDBORDER = 92

_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020

_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWCP_ROUND = 2


def system_prefers_dark() -> bool:
    """Read Windows AppsUseLightTheme without importing .NET/WinForms."""
    if os.name != "nt":
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            0,
            winreg.KEY_READ,
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(value) == 0
    except OSError:
        return False


def resolve_theme_dark(theme: str) -> bool:
    if theme == "dark":
        return True
    if theme == "light":
        return False
    return system_prefers_dark()


def theme_background_color(theme: str) -> str:
    return "#0b0e14" if resolve_theme_dark(theme) else "#f3f5f8"


@functools.lru_cache(maxsize=1)
def _pywebview_major_version() -> int:
    try:
        return int(importlib.metadata.version("pywebview").split(".", 1)[0])
    except Exception:
        return 6


def enable_dpi_awareness() -> None:
    """Enable Windows process DPI awareness before querying primary work area."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except OSError:
        pass


def get_primary_work_area_logical() -> Optional[Tuple[int, int]]:
    """Return primary monitor working area (width, height) in logical pixels."""
    if os.name != "nt":
        return None
    try:
        rect = wintypes.RECT()
        ok = ctypes.windll.user32.SystemParametersInfoW(_SPI_GETWORKAREA, 0, ctypes.byref(rect), 0)
        if not ok:
            return None
        phys_w = max(0, rect.right - rect.left)
        phys_h = max(0, rect.bottom - rect.top)
        try:
            dpi = int(ctypes.windll.user32.GetDpiForSystem())
        except Exception:
            dpi = 96
        scale = max(1.0, (dpi or 96) / 96.0)
        return max(320, int(phys_w / scale)), max(240, int(phys_h / scale))
    except (OSError, AttributeError, ValueError):
        return None


def compute_initial_window_size(
    saved_width: Optional[int],
    saved_height: Optional[int],
    *,
    default_width: int = DEFAULT_WINDOW_WIDTH,
    default_height: int = DEFAULT_WINDOW_HEIGHT,
    min_width: int = MIN_WINDOW_WIDTH,
    min_height: int = MIN_WINDOW_HEIGHT,
    work_area: Optional[Tuple[int, int]] = None,
) -> Tuple[int, int, Tuple[int, int]]:
    """Resolve initial window width/height and clamped min_size for the active screen."""
    width = saved_width if isinstance(saved_width, int) and saved_width >= min_width else default_width
    height = saved_height if isinstance(saved_height, int) and saved_height >= min_height else default_height

    area = work_area if work_area is not None else get_primary_work_area_logical()
    if area is not None:
        avail_w, avail_h = area
        max_w = max(560, avail_w - 40)
        max_h = max(500, avail_h - 40)
        width = min(width, max_w)
        height = min(height, max_h)

    eff_min_w = min(min_width, width)
    eff_min_h = min(min_height, height)
    width = max(width, eff_min_w)
    height = max(height, eff_min_h)
    return int(width), int(height), (int(eff_min_w), int(eff_min_h))


if os.name == "nt":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32 = ctypes.windll.user32
    _dwmapi = ctypes.windll.dwmapi

    _LONG_PTR = ctypes.c_ssize_t
    _UINT_PTR = ctypes.c_size_t
    _WNDPROC = ctypes.WINFUNCTYPE(_LONG_PTR, wintypes.HWND, wintypes.UINT, _UINT_PTR, _LONG_PTR)

    class _NCCALCSIZE_PARAMS(ctypes.Structure):
        _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]

    class _MARGINS(ctypes.Structure):
        _fields_ = [
            ("cxLeftWidth", ctypes.c_int),
            ("cxRightWidth", ctypes.c_int),
            ("cyTopHeight", ctypes.c_int),
            ("cyBottomHeight", ctypes.c_int),
        ]

    _CreateMutexW = _kernel32.CreateMutexW
    _CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _CreateMutexW.restype = wintypes.HANDLE

    _CloseHandle = _kernel32.CloseHandle
    _CloseHandle.argtypes = [wintypes.HANDLE]
    _CloseHandle.restype = wintypes.BOOL

    if ctypes.sizeof(ctypes.c_void_p) == 8:
        _SetWindowLongPtr = _user32.SetWindowLongPtrW
    else:
        _SetWindowLongPtr = _user32.SetWindowLongW
    _SetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int, _WNDPROC]
    _SetWindowLongPtr.restype = _LONG_PTR

    _CallWindowProc = _user32.CallWindowProcW
    _CallWindowProc.argtypes = [_LONG_PTR, wintypes.HWND, wintypes.UINT, _UINT_PTR, _LONG_PTR]
    _CallWindowProc.restype = _LONG_PTR

    _DefWindowProc = _user32.DefWindowProcW
    _DefWindowProc.argtypes = [wintypes.HWND, wintypes.UINT, _UINT_PTR, _LONG_PTR]
    _DefWindowProc.restype = _LONG_PTR

    _GetDpiForWindow = getattr(_user32, "GetDpiForWindow", None)
    if _GetDpiForWindow is not None:
        _GetDpiForWindow.argtypes = [wintypes.HWND]
        _GetDpiForWindow.restype = wintypes.UINT

    _GetSystemMetricsForDpi = getattr(_user32, "GetSystemMetricsForDpi", None)
    if _GetSystemMetricsForDpi is not None:
        _GetSystemMetricsForDpi.argtypes = [ctypes.c_int, wintypes.UINT]
        _GetSystemMetricsForDpi.restype = ctypes.c_int

    _IsZoomed = _user32.IsZoomed
    _IsZoomed.argtypes = [wintypes.HWND]
    _IsZoomed.restype = wintypes.BOOL

    _IsIconic = _user32.IsIconic
    _IsIconic.argtypes = [wintypes.HWND]
    _IsIconic.restype = wintypes.BOOL

    _IsWindow = _user32.IsWindow
    _IsWindow.argtypes = [wintypes.HWND]
    _IsWindow.restype = wintypes.BOOL

    _FindWindowW = _user32.FindWindowW
    _FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    _FindWindowW.restype = wintypes.HWND

    _ShowWindow = _user32.ShowWindow
    _ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _ShowWindow.restype = wintypes.BOOL

    _BringWindowToTop = _user32.BringWindowToTop
    _BringWindowToTop.argtypes = [wintypes.HWND]
    _BringWindowToTop.restype = wintypes.BOOL

    _SetForegroundWindow = _user32.SetForegroundWindow
    _SetForegroundWindow.argtypes = [wintypes.HWND]
    _SetForegroundWindow.restype = wintypes.BOOL

    _SendMessageW = _user32.SendMessageW
    _SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, _UINT_PTR, _LONG_PTR]
    _SendMessageW.restype = _LONG_PTR

    _PostMessageW = _user32.PostMessageW
    _PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, _UINT_PTR, _LONG_PTR]
    _PostMessageW.restype = wintypes.BOOL

    _SetWindowPos = _user32.SetWindowPos
    _SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _SetWindowPos.restype = wintypes.BOOL


def activate_existing_window(
    title: str = WINDOW_TITLE,
    *,
    retries: int = 10,
    delay_s: float = 0.15,
) -> bool:
    """Locate an existing top-level window by title and bring it to the foreground."""
    if os.name != "nt" or not title:
        return False
    attempts = max(1, int(retries))
    for attempt in range(attempts):
        try:
            hwnd = int(_FindWindowW(None, title) or 0)
            if hwnd and _IsWindow(hwnd):
                _ShowWindow(hwnd, _SW_RESTORE if _IsIconic(hwnd) else _SW_SHOW)
                _BringWindowToTop(hwnd)
                _SetForegroundWindow(hwnd)
                return True
        except Exception:
            return False
        if attempt + 1 < attempts and delay_s > 0:
            time.sleep(delay_s)
    return False


class SingleInstanceGuard:
    """Windows named-mutex guard preventing concurrent instances from contending on EBWebView."""

    def __init__(
        self,
        mutex_name: str = SINGLE_INSTANCE_MUTEX_NAME,
        *,
        window_title: str = WINDOW_TITLE,
        create_mutex: Optional[Callable[[str], Tuple[int, int]]] = None,
        close_handle: Optional[Callable[[int], None]] = None,
        activate_window: Optional[Callable[[str], bool]] = None,
    ) -> None:
        self.mutex_name = mutex_name
        self.window_title = window_title
        self._create_mutex = create_mutex
        self._close_handle = close_handle
        self._activate_window = activate_window
        self._handle: int = 0
        self.acquired: bool = False
        self.already_running: bool = False

    def _call_create_mutex(self) -> Tuple[int, int]:
        if self._create_mutex is not None:
            return self._create_mutex(self.mutex_name)
        if os.name != "nt":
            return 1, 0
        ctypes.set_last_error(0)
        handle = int(_CreateMutexW(None, False, self.mutex_name) or 0)
        err = int(ctypes.get_last_error())
        return handle, err

    def _call_close_handle(self, handle: int) -> None:
        if not handle:
            return
        if self._close_handle is not None:
            self._close_handle(handle)
            return
        if os.name == "nt":
            try:
                _CloseHandle(handle)
            except Exception:
                pass

    def acquire(self) -> bool:
        """Attempt to claim single-instance ownership; returns False when another instance exists."""
        if self.acquired:
            return True
        try:
            handle, last_error = self._call_create_mutex()
        except Exception:
            # Fail open on unexpected OS errors rather than blocking desktop launch.
            self.acquired = True
            self.already_running = False
            return True

        if handle and last_error == _ERROR_ALREADY_EXISTS:
            self._call_close_handle(handle)
            self.acquired = False
            self.already_running = True
            return False

        if not handle:
            if last_error == _ERROR_ACCESS_DENIED:
                self.acquired = False
                self.already_running = True
                return False
            self.acquired = True
            self.already_running = False
            return True

        self._handle = handle
        self.acquired = True
        self.already_running = False
        return True

    def activate_existing(self) -> bool:
        if self._activate_window is not None:
            return bool(self._activate_window(self.window_title))
        return activate_existing_window(self.window_title)

    def release(self) -> None:
        handle = self._handle
        self._handle = 0
        self.acquired = False
        if handle and (self._close_handle is not None or os.name == "nt"):
            self._call_close_handle(handle)

    def __enter__(self) -> SingleInstanceGuard:
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class NativeWindowController:
    """Manages Win32 borderless frame (WM_NCCALCSIZE), icon, theme, and window actions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._form = None
        self._hwnd: int = 0
        self._old_wndproc: int = 0
        self._wndproc_ref = None
        self._attached = False
        self._closing = False
        self._close_requested = False
        self._events_detached = False
        self._close_timer: Optional[threading.Timer] = None

    def attach(self, window, icon_path: Optional[Path], theme: str) -> None:
        if os.name != "nt" or self._attached:
            return
        form = getattr(window, "native", None)
        if form is None:
            return
        with self._lock:
            self._form = form
            try:
                self._hwnd = int(form.Handle.ToInt64())
            except Exception:
                self._hwnd = int(form.Handle.ToInt32())
            self._attached = True
            self._closing = False
            self._close_requested = False
            self._events_detached = False

        if icon_path is not None and icon_path.is_file():
            try:
                from System.Drawing import Icon

                form.Icon = Icon(str(icon_path))
            except Exception:
                pass

        self._install_borderless_frame()
        self.apply_theme_mode(theme)

    def _detach_system_events(self) -> None:
        """Unsubscribe pywebview's static SystemEvents handler before WinForms teardown."""
        with self._lock:
            if self._events_detached:
                return
            self._events_detached = True
            form = self._form
        if os.name != "nt" or form is None:
            return
        try:
            handler = getattr(form, "on_system_theme_changed", None)
            if handler is not None:
                from Microsoft.Win32 import SystemEvents

                SystemEvents.UserPreferenceChanged -= handler
        except Exception:
            pass

    def begin_closing(self) -> None:
        """Stop all further cross-thread WinForms dispatches and release static event hooks."""
        with self._lock:
            self._closing = True
            timer = self._close_timer
            self._close_timer = None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass
        self._detach_system_events()

    def _install_borderless_frame(self) -> None:
        hwnd = self._hwnd
        if not hwnd:
            return

        def _wnd_proc(h: int, msg: int, w_param: int, l_param: int) -> int:
            if msg == _WM_NCCALCSIZE and w_param:
                params = _NCCALCSIZE_PARAMS.from_address(l_param)
                dpi = int(_GetDpiForWindow(h)) if _GetDpiForWindow is not None else 96
                if dpi <= 0:
                    dpi = 96
                if _GetSystemMetricsForDpi is not None:
                    frame_x = int(_GetSystemMetricsForDpi(_SM_CXFRAME, dpi)) + int(
                        _GetSystemMetricsForDpi(_SM_CXPADDEDBORDER, dpi)
                    )
                    frame_y = int(_GetSystemMetricsForDpi(_SM_CYFRAME, dpi)) + int(
                        _GetSystemMetricsForDpi(_SM_CXPADDEDBORDER, dpi)
                    )
                else:
                    frame_x = int(_user32.GetSystemMetrics(_SM_CXFRAME)) + int(
                        _user32.GetSystemMetrics(_SM_CXPADDEDBORDER)
                    )
                    frame_y = int(_user32.GetSystemMetrics(_SM_CYFRAME)) + int(
                        _user32.GetSystemMetrics(_SM_CXPADDEDBORDER)
                    )

                rect = params.rgrc[0]
                rect.left += frame_x
                rect.right -= frame_x
                rect.bottom -= frame_y
                if _IsZoomed(h):
                    # Compensate maximized over-hang so top bar and taskbar remain exact.
                    rect.top += frame_y
                return 0

            if msg == _WM_NCDESTROY:
                with self._lock:
                    self._closing = True
                    old = self._old_wndproc
                    self._old_wndproc = 0
                    self._hwnd = 0
                    self._form = None
                if old:
                    _CallWindowProc(old, h, msg, w_param, l_param)
                self._wndproc_ref = None
                return 0

            old = self._old_wndproc
            if old:
                return _CallWindowProc(old, h, msg, w_param, l_param)
            return _DefWindowProc(h, msg, w_param, l_param)

        self._wndproc_ref = _WNDPROC(_wnd_proc)
        self._old_wndproc = int(_SetWindowLongPtr(hwnd, _GWLP_WNDPROC, self._wndproc_ref))

        try:
            margins = _MARGINS(0, 0, 1, 0)
            _dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
            corner = ctypes.c_int(_DWMWCP_ROUND)
            _dwmapi.DwmSetWindowAttribute(hwnd, _DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(corner), 4)
        except Exception:
            pass

        _SetWindowPos(
            hwnd,
            None,
            0,
            0,
            0,
            0,
            _SWP_FRAMECHANGED | _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE,
        )

    def _invoke_ui(self, fn) -> bool:
        with self._lock:
            if self._closing:
                return False
            form = self._form
            hwnd = self._hwnd
        if form is None:
            return False
        if os.name == "nt" and hwnd:
            try:
                if not _IsWindow(hwnd):
                    return False
            except Exception:
                return False

        def _guarded() -> None:
            with self._lock:
                if self._closing or self._form is not form:
                    return
            try:
                if form.IsDisposed:
                    return
            except Exception:
                return
            fn()

        try:
            if form.IsDisposed:
                return False
            if hasattr(form, "IsHandleCreated") and not form.IsHandleCreated:
                return False
            if form.InvokeRequired:
                from System import Action

                form.BeginInvoke(Action(_guarded))
            else:
                _guarded()
            return True
        except Exception:
            return False

    def execute_js_async(self, script: str) -> Optional[bool]:
        """Fire-and-forget WebView2 JS execution without blocking on pywebview's semaphore.

        Returns:
            True: scheduled onto the WinForms UI thread for WebView2.ExecuteScriptAsync.
            False: suppressed because window is closing/disposed (caller must NOT fallback).
            None: native WebView2 async dispatch is not active (caller may use evaluate_js).
        """
        with self._lock:
            if self._closing:
                return False
            if os.name != "nt" or not self._attached or self._form is None:
                return None

        def _exec() -> None:
            form = self._form
            if form is None or self._closing:
                return
            try:
                browser = getattr(form, "browser", None)
                wv = getattr(browser, "webview", None) if browser is not None else None
                core = getattr(wv, "CoreWebView2", None) if wv is not None else None
                if core is not None:
                    core.ExecuteScriptAsync(script)
            except Exception:
                pass

        return self._invoke_ui(_exec)

    def apply_theme_mode(self, theme: str) -> None:
        is_dark = resolve_theme_dark(theme)
        hex_color = "#0b0e14" if is_dark else "#f3f5f8"

        def _apply() -> None:
            hwnd = self._hwnd
            if os.name == "nt" and hwnd and _IsWindow(hwnd):
                try:
                    dark_val = ctypes.c_int(1 if is_dark else 0)
                    _dwmapi.DwmSetWindowAttribute(
                        hwnd, _DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark_val), 4
                    )
                except Exception:
                    pass
            form = self._form
            if form is None or self._closing:
                return
            try:
                from System.Drawing import ColorTranslator

                color = ColorTranslator.FromHtml(hex_color)
                form.BackColor = color
                browser = getattr(form, "browser", None)
                wv = getattr(browser, "webview", None) if browser is not None else None
                if wv is not None:
                    wv.DefaultBackgroundColor = color
            except Exception:
                pass

        self._invoke_ui(_apply)

    def start_drag(self) -> bool:
        if os.name != "nt" or self._closing or not self._hwnd:
            return False

        def _drag() -> None:
            hwnd = self._hwnd
            if not hwnd or self._closing or not _IsWindow(hwnd):
                return
            _user32.ReleaseCapture()
            _SendMessageW(hwnd, _WM_NCLBUTTONDOWN, _HTCAPTION, 0)

        return self._invoke_ui(_drag)

    def start_resize(self, edge: str) -> bool:
        if os.name != "nt" or self._closing or not self._hwnd:
            return False
        hit = _RESIZE_HIT_MAP.get(edge)
        if hit is None:
            return False

        def _resize() -> None:
            hwnd = self._hwnd
            if not hwnd or self._closing or not _IsWindow(hwnd):
                return
            _user32.ReleaseCapture()
            _SendMessageW(hwnd, _WM_NCLBUTTONDOWN, hit, 0)

        return self._invoke_ui(_resize)

    def minimize(self) -> bool:
        with self._lock:
            if self._closing:
                return False
            hwnd = self._hwnd
        if os.name == "nt" and hwnd:
            try:
                if not _IsWindow(hwnd):
                    return False
                return bool(_PostMessageW(hwnd, _WM_SYSCOMMAND, _SC_MINIMIZE, 0))
            except Exception:
                return False

        def _min() -> None:
            if self._form is not None:
                import System.Windows.Forms as WinForms

                self._form.WindowState = WinForms.FormWindowState.Minimized

        return self._invoke_ui(_min)

    def window_scale(self) -> float:
        hwnd = self._hwnd
        if os.name == "nt" and hwnd and _GetDpiForWindow is not None:
            try:
                if _IsWindow(hwnd):
                    dpi = int(_GetDpiForWindow(hwnd))
                    if dpi > 0:
                        return dpi / 96.0
            except OSError:
                pass
        return 1.0

    def physical_to_logical_size(self, width: int, height: int) -> Tuple[int, int]:
        """Convert pywebview resized dimensions to 96-DPI logical startup units."""
        scale = self.window_scale()
        if scale <= 1.0 or _pywebview_major_version() >= 6:
            return int(width), int(height)
        return int(round(width / scale)), int(round(height / scale))

    def is_maximized(self) -> bool:
        hwnd = self._hwnd
        if os.name == "nt" and hwnd:
            try:
                return bool(_IsWindow(hwnd) and _IsZoomed(hwnd))
            except Exception:
                pass
        return False

    def is_normal(self) -> bool:
        """Thread-safe check for Normal (neither maximized nor minimized) window state."""
        hwnd = self._hwnd
        if os.name == "nt" and hwnd:
            try:
                return bool(_IsWindow(hwnd) and not _IsZoomed(hwnd) and not _IsIconic(hwnd))
            except Exception:
                return False
        form = self._form
        if form is None:
            return True
        try:
            import System.Windows.Forms as WinForms

            return form.WindowState == WinForms.FormWindowState.Normal
        except Exception:
            return not self.is_maximized()

    def toggle_maximize(self) -> bool:
        target_max = not self.is_maximized()
        with self._lock:
            if self._closing:
                return not target_max
            hwnd = self._hwnd
        if os.name == "nt" and hwnd:
            try:
                if _IsWindow(hwnd):
                    cmd = _SC_MAXIMIZE if target_max else _SC_RESTORE
                    _PostMessageW(hwnd, _WM_SYSCOMMAND, cmd, 0)
            except Exception:
                pass
            return target_max

        def _toggle() -> None:
            if self._form is None:
                return
            import System.Windows.Forms as WinForms

            self._form.WindowState = (
                WinForms.FormWindowState.Maximized if target_max else WinForms.FormWindowState.Normal
            )

        self._invoke_ui(_toggle)
        return target_max

    def close(self, *, delay_s: float = 0.05) -> bool:
        """Post native WM_CLOSE slightly after returning so pywebview JS RPC settles cleanly."""
        with self._lock:
            if self._close_requested:
                return True
            hwnd = self._hwnd
            form = self._form
            if os.name == "nt" and hwnd:
                self._closing = True
                self._close_requested = True

                def _post_close() -> None:
                    try:
                        if _IsWindow(hwnd):
                            _PostMessageW(hwnd, _WM_CLOSE, 0, 0)
                    except Exception:
                        pass

                if delay_s > 0:
                    timer = threading.Timer(delay_s, _post_close)
                    timer.daemon = True
                    self._close_timer = timer
                    timer.start()
                else:
                    _post_close()
                return True

        if form is None:
            return False
        with self._lock:
            self._closing = True
            self._close_requested = True
        try:
            form.Close()
            return True
        except Exception:
            return False
