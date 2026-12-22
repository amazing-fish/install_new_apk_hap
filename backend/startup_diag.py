"""Lightweight JSONL startup and shutdown timing logger for Windows desktop diagnostics."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Optional


DEFAULT_MAX_LOG_BYTES = 256 * 1024
DEFAULT_KEEP_LOG_BYTES = 64 * 1024


def default_startup_log_path() -> Path:
    """Resolve persistent per-user startup diagnostic log path."""
    if os.name == "nt":
        for var in ("LOCALAPPDATA", "APPDATA"):
            base = os.environ.get(var, "").strip()
            if base:
                return Path(base) / "install_new_apk_hap" / "startup.log"
    return Path(tempfile.gettempdir()) / "install_new_apk_hap_startup.log"


class StartupTracer:
    """Append monotonic startup phase timings to a bounded JSONL file (never raises)."""

    def __init__(
        self,
        *,
        log_path: Optional[Path] = None,
        start_perf: Optional[float] = None,
        max_bytes: int = DEFAULT_MAX_LOG_BYTES,
        keep_bytes: int = DEFAULT_KEEP_LOG_BYTES,
        pid: Optional[int] = None,
        version: str = "",
    ) -> None:
        self.log_path = log_path or default_startup_log_path()
        self._start_perf = time.perf_counter() if start_perf is None else start_perf
        self._max_bytes = max(4096, int(max_bytes))
        self._keep_bytes = max(1024, min(int(keep_bytes), self._max_bytes))
        self._pid = os.getpid() if pid is None else int(pid)
        self._version = version
        self._lock = threading.Lock()
        self._seen_once: set[str] = set()

    def set_version(self, version: str) -> None:
        with self._lock:
            self._version = version

    def mark(self, stage: str, **extra: Any) -> None:
        now_perf = time.perf_counter()
        dt_ms = round(max(0.0, (now_perf - self._start_perf) * 1000.0), 1)
        with self._lock:
            record: dict[str, Any] = {
                "ts": datetime.now().isoformat(timespec="milliseconds"),
                "pid": self._pid,
                "stage": stage,
                "dt_ms": dt_ms,
            }
            if self._version:
                record["ver"] = self._version
            for key, value in extra.items():
                if value is not None:
                    record[key] = value
            self._append_line_locked(json.dumps(record, ensure_ascii=False))

    def mark_once(self, stage: str, **extra: Any) -> bool:
        with self._lock:
            if stage in self._seen_once:
                return False
            self._seen_once.add(stage)
        self.mark(stage, **extra)
        return True

    def _trim_if_needed_locked(self) -> None:
        try:
            if not self.log_path.is_file():
                return
            size = self.log_path.stat().st_size
            if size <= self._max_bytes:
                return
            with self.log_path.open("rb") as handle:
                handle.seek(max(0, size - self._keep_bytes))
                tail = handle.read()
            newline_idx = tail.find(b"\n")
            if newline_idx != -1:
                tail = tail[newline_idx + 1 :]
            tmp_path = self.log_path.with_name(f"{self.log_path.stem}.{self._pid}.tmp")
            tmp_path.write_bytes(tail)
            os.replace(tmp_path, self.log_path)
        except OSError:
            pass

    def _append_line_locked(self, line: str) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._trim_if_needed_locked()
            with self.log_path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(line + "\n")
        except OSError:
            pass
