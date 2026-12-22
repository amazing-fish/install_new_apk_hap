"""Platform driver contract so callers never branch on platform names."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import subprocess
import tempfile
import threading
from typing import Callable, Dict, List, Optional
import zipfile

from infra import process
from infra.process import OutputCallback
from infra.tools import ToolError


@dataclass
class DeviceInfo:
    device_id: str
    platform: str
    status: str
    model: str = ""
    product: str = ""


# Some hdc versions and older adb exit 0 after printing an explicit failure.
# Markers only ever turn an apparent success into a failure; output text never
# turns a non-zero exit into success.
INSTALL_FAILURE_MARKERS = (
    re.compile(r"^\[Fail\]"),                        # hdc: [Fail][E001000] ... / [Fail]Error ...
    re.compile(r"^error: failed to install", re.I),  # hdc: error: failed to install bundle.
    re.compile(r"^Failure \["),                      # adb: Failure [INSTALL_FAILED_...]
    re.compile(r"^adb: failed to install"),          # adb: failed to install app.apk: ...
)
# hdc wraps bm output into `[Info]App install path:<path> msg:<result>`.
# Greedy `.*` binds to the last `msg:` so a path segment cannot forge a failure.
_HDC_INFO_MSG_PREFIX = re.compile(r"^\[Info\](?:.*\s)?msg:\s*", re.I)


@dataclass
class InstallResult:
    command: List[str]
    process: subprocess.CompletedProcess
    duration_seconds: float

    @property
    def failure_reason(self) -> Optional[str]:
        """None when the install succeeded; otherwise why it counts as failed."""
        if self.process.returncode != 0:
            return f"返回码 {self.process.returncode}"
        for stream in (self.process.stdout, self.process.stderr):
            for line in (stream or "").splitlines():
                stripped = line.strip()
                candidates = [stripped]
                info_msg = _HDC_INFO_MSG_PREFIX.match(stripped)
                if info_msg:
                    candidates.append(stripped[info_msg.end():])
                if any(marker.match(text) for text in candidates for marker in INSTALL_FAILURE_MARKERS):
                    return f"输出包含失败标记：{stripped}"
        return None


@dataclass
class CollectResult:
    """A log collection. Success lands in exactly one of zip_path / appended_to."""
    command: List[str]
    process: subprocess.CompletedProcess
    zip_path: Optional[Path] = None
    file_count: int = 0
    appended_to: Optional[Path] = None


@dataclass(frozen=True)
class AppLogTarget:
    display_name: str
    remote_path: str
    archive_prefix: str


class PlatformDriver:
    key: str = ""
    label: str = ""
    package_kind: str = ""          # "APK" / "HAP"
    supports_udid: bool = False
    app_log_targets: Dict[str, AppLogTarget] = {}
    crash_log_description: str = "崩溃日志"
    tool_error: type = ToolError

    def detect(self, cancel: Optional[threading.Event] = None) -> List[DeviceInfo]:
        raise NotImplementedError

    def install_command(
        self,
        device_id: str,
        package: Path,
        *,
        allow_test: bool = False,
        executable: Optional[str] = None,
    ) -> List[str]:
        raise NotImplementedError

    def install(
        self,
        command: List[str],
        stop_event: Optional[threading.Event] = None,
        on_output: Optional[OutputCallback] = None,
    ) -> InstallResult:
        """Run a command from install_command, optionally streaming live lines."""
        return run_install(command, stop_event, on_output=on_output)

    def crash_log_destination(self, output_dir: Path) -> Path:
        return output_dir

    def collect_crash_log(
        self,
        device_id: str,
        output_dir: Path,
        cancel: Optional[threading.Event] = None,
    ) -> CollectResult:
        raise NotImplementedError

    def udid(self, device_id: str, cancel: Optional[threading.Event] = None) -> Optional[str]:
        raise NotImplementedError(f"{self.label} 不支持获取 UDID")

    def collect_app_log(
        self,
        device_id: str,
        output_dir: Path,
        target_key: str,
        cancel: Optional[threading.Event] = None,
    ) -> CollectResult:
        raise NotImplementedError(f"{self.label} 不支持获取 APP 日志")


def launch_failure(command: List[str], error: OSError) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(command, 1, "", f"命令执行失败: {command[0]} ({error})")


def run_install(
    command: List[str],
    stop_event: Optional[threading.Event],
    *,
    on_output: Optional[OutputCallback] = None,
) -> InstallResult:
    """Installs can take minutes: no timeout, live streaming, cancellable at any moment."""
    try:
        kwargs = {"cancel": stop_event}
        if on_output is not None:
            kwargs["on_output"] = on_output
        result = process.run(command, **kwargs)
    except process.ToolLaunchError as error:
        return InstallResult(command, launch_failure(command, error), 0.0)
    return InstallResult(command=command, process=result.completed(), duration_seconds=result.duration_seconds)


def run_transfer(command: List[str], cancel: Optional[threading.Event] = None) -> subprocess.CompletedProcess:
    """Log collection: bounded by TRANSFER_TIMEOUT; any interruption is a failure."""
    try:
        result = process.run(command, timeout=process.TRANSFER_TIMEOUT, cancel=cancel)
    except process.ToolLaunchError as error:
        return launch_failure(command, error)
    interruption = process.describe_interruption(result, process.TRANSFER_TIMEOUT)
    if interruption:
        stderr = "\n".join(part for part in (result.stderr.strip(), interruption) if part)
        return subprocess.CompletedProcess(command, result.returncode or -1, result.stdout, stderr)
    return result.completed()


def run_probe(
    command: List[str],
    error_type: type,
    tool_name: str,
    *,
    fail_marker: Optional[str] = None,
    cancel: Optional[threading.Event] = None,
) -> str:
    """A probe that cannot run, times out, is cancelled or fails is an error, never 'no devices'."""
    try:
        result = process.run(command, timeout=process.PROBE_TIMEOUT, cancel=cancel)
    except process.ToolLaunchError as error:
        raise error_type(f"{tool_name} 无法执行：{error}") from error
    command_text = subprocess.list2cmdline(command)
    interruption = process.describe_interruption(result, process.PROBE_TIMEOUT)
    if interruption:
        raise error_type(f"{tool_name} {interruption}：{command_text}")
    failed_output = fail_marker is not None and any(
        line.lstrip().startswith(fail_marker) for line in (result.stdout + "\n" + result.stderr).splitlines()
    )
    if result.returncode != 0 or failed_output:
        detail = "\n".join(part for part in (result.stdout.strip(), result.stderr.strip()) if part)
        raise error_type(
            f"{tool_name} 命令失败（返回码 {result.returncode}）：{command_text}"
            + (f"\n{detail}" if detail else "")
        )
    return result.stdout.strip()


def safe_filename_part(value: str) -> str:
    safe = "".join(
        char if char.isalnum() or char in ("-", "_", ".") else "_"
        for char in value.strip()
    )
    return safe or "device"


def parse_device_lines(output: str, *, skip=lambda line: False) -> List[str]:
    """Non-empty lines that are not '* daemon ...' / '[Info] ...' style diagnostics."""
    return [
        line
        for line in (raw.strip() for raw in output.splitlines())
        if line and not line.startswith(("*", "[")) and not skip(line)
    ]


def zip_files(files: List[Path], base: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, path.relative_to(base).as_posix())


def collect_app_log_dir(
    *,
    device_id: str,
    output_dir: Path,
    target_key: str,
    target: AppLogTarget,
    build_command: Callable[[Path], List[str]],
    cancel: Optional[threading.Event] = None,
) -> CollectResult:
    """Pull/receive one fixed app log directory into a temp dir and archive it locally."""
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_device_id = safe_filename_part(device_id)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    with tempfile.TemporaryDirectory(prefix=f"{target.archive_prefix}_{safe_device_id}_", dir=output_dir) as temp_dir:
        temp_base = Path(temp_dir)
        command = build_command(temp_base / target_key)
        transferred = run_transfer(command, cancel)
        if transferred.returncode != 0:
            return CollectResult(command=command, process=transferred)
        files = sorted(path for path in temp_base.rglob("*") if path.is_file())
        if not files:
            return CollectResult(
                command,
                subprocess.CompletedProcess(
                    command, 0, transferred.stdout, transferred.stderr or f"{target.display_name}拉取成功但未发现文件"
                ),
            )
        zip_path = output_dir / f"{target.archive_prefix}_{safe_device_id}_{timestamp}.zip"
        zip_files(files, temp_base, zip_path)
    return CollectResult(command=command, process=transferred, zip_path=zip_path, file_count=len(files))

