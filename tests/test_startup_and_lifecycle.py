from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time
import types

import pytest

from bridge import InstallerBridge
import main as main_mod
from startup_diag import StartupTracer
from win_window import (
    WINDOW_TITLE,
    NativeWindowController,
    SingleInstanceGuard,
    _ERROR_ACCESS_DENIED,
    _ERROR_ALREADY_EXISTS,
)


def test_startup_tracer_marks_once_and_rotates_bounded_jsonl(tmp_path: Path):
    log_path = tmp_path / "startup.log"
    tracer = StartupTracer(
        log_path=log_path,
        start_perf=time.perf_counter() - 0.05,
        max_bytes=4096,
        keep_bytes=1024,
        pid=12345,
        version="1.2.1",
    )
    tracer.mark("process_entry", frozen=True)
    assert tracer.mark_once("dom_loaded") is True
    assert tracer.mark_once("dom_loaded") is False

    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [row["stage"] for row in lines] == ["process_entry", "dom_loaded"]
    assert all(row["pid"] == 12345 and row["ver"] == "1.2.1" and row["dt_ms"] >= 0 for row in lines)
    assert lines[0]["frozen"] is True

    # Trigger bounded rotation with many entries and verify valid JSONL remains.
    for idx in range(80):
        tracer.mark("tick", seq=idx, detail="x" * 64)

    assert log_path.stat().st_size <= 4096 + 512
    tail_rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert tail_rows[-1]["stage"] == "tick"
    assert tail_rows[-1]["seq"] == 79


def test_startup_tracer_ignores_unwritable_path(tmp_path: Path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("file", encoding="utf-8")
    tracer = StartupTracer(log_path=blocker / "startup.log")
    tracer.mark("process_entry")  # must never raise


def test_single_instance_guard_acquire_duplicate_and_release():
    closed: list[int] = []
    activated: list[str] = []

    primary = SingleInstanceGuard(
        mutex_name="Local\\test_mutex",
        create_mutex=lambda _name: (101, 0),
        close_handle=closed.append,
        activate_window=lambda title: activated.append(title) or True,
    )
    assert primary.acquire() is True
    assert primary.acquired is True
    assert primary.already_running is False
    primary.release()
    primary.release()  # idempotent
    assert closed == [101]

    duplicate = SingleInstanceGuard(
        mutex_name="Local\\test_mutex",
        create_mutex=lambda _name: (202, _ERROR_ALREADY_EXISTS),
        close_handle=closed.append,
        activate_window=lambda title: activated.append(title) or True,
    )
    assert duplicate.acquire() is False
    assert duplicate.acquired is False
    assert duplicate.already_running is True
    assert closed == [101, 202]
    assert duplicate.activate_existing() is True
    assert activated == [WINDOW_TITLE]


def test_single_instance_guard_access_denied_and_fail_open():
    closed: list[int] = []

    denied = SingleInstanceGuard(
        create_mutex=lambda _name: (0, _ERROR_ACCESS_DENIED),
        close_handle=closed.append,
    )
    assert denied.acquire() is False
    assert denied.already_running is True
    assert closed == []

    fail_open = SingleInstanceGuard(
        create_mutex=lambda _name: (_ for _ in ()).throw(OSError("unexpected")),
        close_handle=closed.append,
    )
    assert fail_open.acquire() is True
    assert fail_open.already_running is False
    fail_open.release()
    assert closed == []


def test_launch_desktop_exits_early_and_activates_on_duplicate_instance(tmp_path: Path):
    activated: list[str] = []
    log_path = tmp_path / "startup.log"
    tracer = StartupTracer(log_path=log_path, pid=4242)
    dup_guard = SingleInstanceGuard(
        create_mutex=lambda _name: (77, _ERROR_ALREADY_EXISTS),
        close_handle=lambda _h: None,
        activate_window=lambda title: activated.append(title) or True,
    )

    rc = main_mod.launch_desktop(
        dev_url="http://127.0.0.1:5173",
        startup_tracer=tracer,
        instance_guard=dup_guard,
    )
    assert rc == 0
    assert activated == [WINDOW_TITLE]

    rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [row["stage"] for row in rows] == ["process_entry", "single_instance_duplicate"]
    assert rows[-1]["activated"] is True


def test_webview_storage_dir_isolates_when_allow_multiple(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    primary = main_mod._webview_storage_dir(allow_multiple=False)
    isolated = main_mod._webview_storage_dir(allow_multiple=True)
    assert primary != isolated
    assert str(os.getpid()) in Path(isolated).name
    assert Path(isolated).is_dir()


def test_bridge_emit_gated_until_ready_and_stops_on_window_close(tmp_path: Path):
    eval_calls: list[str] = []
    async_calls: list[str] = []
    async_mode = {"result": True}
    closed_called: list[bool] = []
    first_state_hits: list[int] = []

    class FakeWindow:
        def evaluate_js(self, script: str):
            eval_calls.append(script)

    class FakeController:
        def is_maximized(self) -> bool:
            return False

        def execute_js_async(self, script: str):
            async_calls.append(script)
            return async_mode["result"]

        def close(self) -> bool:
            closed_called.append(True)
            return True

    bridge = InstallerBridge(
        config_path=tmp_path / "cfg.json",
        auto_start=False,
        on_first_initial_state=lambda: first_state_hits.append(1),
    )
    try:
        bridge.attach_window(FakeWindow())
        bridge.attach_window_controller(FakeController())

        # Before window is marked ready, background emits must NOT touch WebView2 or evaluate_js.
        bridge._append_log("early startup log", "info")
        assert eval_calls == []
        assert async_calls == []

        # First get_initial_state marks window ready and fires startup hook exactly once.
        bridge.get_initial_state()
        bridge.get_initial_state()
        assert first_state_hits == [1]

        # After ready, Windows-style async controller handles event push without calling evaluate_js.
        bridge._append_log("live log via async", "info")
        assert len(async_calls) == 1
        assert eval_calls == []

        # When async controller returns False (closing/disposed), _emit MUST NOT fall back to blocking evaluate_js.
        async_mode["result"] = False
        bridge._append_log("suppressed log", "info")
        assert len(async_calls) == 2
        assert eval_calls == []

        # When async controller returns None (non-Windows), _emit falls back to evaluate_js.
        async_mode["result"] = None
        bridge._append_log("fallback log", "info")
        assert len(eval_calls) == 1

        # Clicking in-app close immediately halts future emissions and cancels active tasks.
        task = bridge.tasks.start("install", "安装", verb="")
        assert task is not None
        pre_close_eval = len(eval_calls)
        pre_close_async = len(async_calls)
        assert bridge.window_close() == {"ok": True}
        assert closed_called == [True]
        assert task.cancelled is True

        bridge._append_log("post close log", "info")
        assert len(eval_calls) == pre_close_eval
        assert len(async_calls) == pre_close_async
    finally:
        bridge.close()


def test_bridge_window_close_preserves_state_when_controller_declines(tmp_path: Path):
    eval_calls: list[str] = []

    class FakeWindow:
        def evaluate_js(self, script: str):
            eval_calls.append(script)

    class DecliningController:
        def is_maximized(self) -> bool:
            return False

        def close(self) -> bool:
            return False

    bridge = InstallerBridge(config_path=tmp_path / "cfg.json", auto_start=False)
    try:
        bridge.attach_window(FakeWindow())
        bridge.attach_window_controller(DecliningController())
        bridge.mark_window_ready()

        assert bridge.window_close() == {"ok": False}
        bridge._append_log("still alive", "info")
        assert len(eval_calls) == 1
    finally:
        bridge.close()


def test_native_window_controller_begin_closing_and_close_idempotency():
    ctrl = NativeWindowController()
    assert ctrl.execute_js_async("1+1") is None

    closed_count = 0

    class FakeForm:
        IsDisposed = False
        InvokeRequired = False

        def Close(self):
            nonlocal closed_count
            closed_count += 1

    ctrl._form = FakeForm()
    assert ctrl.close() is True
    assert ctrl.close() is True  # idempotent
    assert closed_count == 1
    # Once closing, execute_js_async must return False (suppress), never None (fallback).
    assert ctrl.execute_js_async("1+1") is False

    # begin_closing cancels any pending close timer cleanly.
    ctrl2 = NativeWindowController()
    fired = threading.Event()
    timer = threading.Timer(5.0, fired.set)
    timer.daemon = True
    timer.start()
    ctrl2._close_timer = timer
    ctrl2.begin_closing()
    assert ctrl2.execute_js_async("1+1") is False
    assert ctrl2._close_timer is None
    assert not fired.is_set()
