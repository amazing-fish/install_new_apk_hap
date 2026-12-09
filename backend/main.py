"""Desktop entry point: launches PyWebView (Edge WebView2) + native drag-and-drop, or runs CLI diagnostics."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import sys
import tempfile
from typing import Optional

# Ensure `backend/` is importable when invoked as `python backend/main.py`.
BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from bridge import InstallerBridge, JsApiFacade
from win_window import (
    NativeWindowController,
    compute_initial_window_size,
    enable_dpi_awareness,
    theme_background_color,
)


def _web_dist_index() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", BACKEND_DIR))
        return base / "web_dist" / "index.html"
    return BACKEND_DIR / "web_dist" / "index.html"


def _app_icon_path() -> Optional[Path]:
    candidates = [
        Path(getattr(sys, "_MEIPASS", "")) / "assets" / "app_icon.ico" if getattr(sys, "frozen", False) else None,
        BACKEND_DIR / "assets" / "app_icon.ico",
    ]
    for path in candidates:
        if path and path.is_file():
            return path
    return None


def _webview_storage_dir() -> str:
    """Persistent WebView2 profile directory to reuse browser engine & V8 bytecode cache."""
    if os.name == "nt":
        for var in ("LOCALAPPDATA", "APPDATA"):
            base = os.environ.get(var, "").strip()
            if base:
                path = Path(base) / "install_new_apk_hap" / "webview2"
                try:
                    path.mkdir(parents=True, exist_ok=True)
                    if os.access(path, os.W_OK):
                        return str(path)
                except OSError:
                    pass
    path = Path(tempfile.gettempdir()) / "install_new_apk_hap_webview2"
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def _select_http_port(preferred: int = 42001) -> int:
    """Reuse preferred origin port when idle for WebView2 cache hits; otherwise pick ephemeral port."""
    for target_port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", target_port))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    return 0


def _bind_native_drop(window, bridge: InstallerBridge) -> None:
    """Attach PyWebView DOM drop listener to extract native OS file paths."""
    try:
        from webview.dom import DOMEventHandler

        def on_drop(event):
            try:
                files = event.get("dataTransfer", {}).get("files", [])
                paths = [f.get("pywebviewFullPath") for f in files if isinstance(f, dict) and f.get("pywebviewFullPath")]
                if paths:
                    bridge.handle_dropped_paths(paths)
            except Exception:
                pass

        window.dom.document.events.drop += DOMEventHandler(on_drop, prevent_default=True, stop_propagation=False)
    except Exception:
        pass


def launch_desktop(dev_url: Optional[str] = None, debug: bool = False) -> int:
    import webview

    enable_dpi_awareness()
    bridge = InstallerBridge()
    cfg = bridge.config_manager.data
    theme = str(cfg.get("theme", "system"))
    init_width, init_height, min_size = compute_initial_window_size(
        cfg.get("window_width"),
        cfg.get("window_height"),
    )

    if dev_url:
        target_url = dev_url
        use_http_server = False
    else:
        index_path = _web_dist_index()
        if not index_path.is_file():
            raise FileNotFoundError(
                f"未找到前端构建产物：{index_path}\n"
                "请先执行 `cd frontend && npm install && npm run build`，或通过 `--dev-url http://localhost:5173` 启动开发模式。"
            )
        target_url = str(index_path)
        use_http_server = True

    window_controller = NativeWindowController()
    icon_path = _app_icon_path()
    last_normal_size: list[Optional[tuple[int, int]]] = [None]

    window = webview.create_window(
        title="APK / HAP 安装工具",
        url=target_url,
        js_api=JsApiFacade(bridge),
        width=init_width,
        height=init_height,
        min_size=min_size,
        background_color=theme_background_color(theme),
        text_select=True,
    )
    bridge.attach_window(window)
    bridge.attach_window_controller(window_controller)

    def _on_before_show():
        window_controller.attach(window, icon_path, theme)

    def _on_loaded():
        _bind_native_drop(window, bridge)
        bridge.notify_window_state(window_controller.is_maximized())

    def _on_resized(width, height):
        if window_controller.is_normal() and isinstance(width, int) and isinstance(height, int):
            logical_w, logical_h = window_controller.physical_to_logical_size(width, height)
            if logical_w >= min_size[0] and logical_h >= min_size[1]:
                last_normal_size[0] = (logical_w, logical_h)

    def _on_maximized():
        bridge.notify_window_state(True)

    def _on_restored():
        bridge.notify_window_state(False)

    def _on_closing():
        if last_normal_size[0] is not None:
            try:
                bridge.config_manager.set_window_size(*last_normal_size[0])
            except Exception:
                pass
        bridge.close()

    def _on_closed():
        bridge.close()

    window.events.before_show += _on_before_show
    window.events.loaded += _on_loaded
    window.events.resized += _on_resized
    window.events.maximized += _on_maximized
    window.events.restored += _on_restored
    window.events.closing += _on_closing
    window.events.closed += _on_closed

    gui_backend = "edgechromium" if os.name == "nt" else None
    http_port = _select_http_port() if use_http_server else None
    webview.start(
        gui=gui_backend,
        http_server=use_http_server,
        http_port=http_port,
        private_mode=False,
        storage_path=_webview_storage_dir(),
        debug=debug,
    )
    return 0


def main(argv: list[str]) -> int:
    if len(argv) > 1 and argv[1] in ("--package-label-report", "--tool-notices", "--env-check"):
        from cli import run_cli

        return run_cli(argv[1:])

    dev_url = os.environ.get("INSTALLER_DEV_URL", "").strip() or None
    debug = os.environ.get("INSTALLER_DEBUG", "") == "1"
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg == "--dev-url" and i + 1 < len(argv):
            dev_url = argv[i + 1]
            i += 2
            continue
        if arg == "--debug":
            debug = True
            i += 1
            continue
        i += 1

    return launch_desktop(dev_url=dev_url, debug=debug)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
