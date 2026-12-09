"""Android devices through adb."""
from __future__ import annotations

from pathlib import Path
import threading
from typing import Dict, List, Optional

from infra.tools import AdbError, resolve_adb_executable
from platforms.base import (
    AppLogTarget,
    CollectResult,
    DeviceInfo,
    PlatformDriver,
    collect_app_log_dir,
    parse_device_lines,
    run_probe,
    run_transfer,
)


# Fixed app external files directories are pulled directly via `adb pull`.
APP_LOG_TARGETS = {
    "android_qiankun": AppLogTarget(
        display_name="乾崑日志",
        remote_path="/sdcard/Android/data/com.yinwang.qiankunapp/files",
        archive_prefix="android_qiankun_logs",
    ),
    "android_motor": AppLogTarget(
        display_name="鸿蒙智行日志",
        remote_path="/sdcard/Android/data/app.huawei.motor/files",
        archive_prefix="android_motor_logs",
    ),
}


def _parse_adb_kv(tokens: List[str]) -> Dict[str, str]:
    metadata: Dict[str, str] = {}
    for token in tokens:
        if ":" in token:
            key, value = token.split(":", 1)
            if key and value:
                metadata[key] = value
    return metadata


class AndroidDriver(PlatformDriver):
    key = "android"
    label = "Android"
    package_kind = "APK"
    app_log_targets = APP_LOG_TARGETS
    crash_log_description = "Android 崩溃日志"
    tool_error = AdbError

    def detect(self, cancel: Optional[threading.Event] = None) -> List[DeviceInfo]:
        output = run_probe([resolve_adb_executable(), "devices", "-l"], AdbError, "adb", cancel=cancel)
        devices: List[DeviceInfo] = []
        for line in parse_device_lines(output, skip=lambda ln: ln.startswith("List of devices")):
            parts = line.split()
            if len(parts) < 2 or parts[0].startswith("emulator-"):
                continue
            kv = _parse_adb_kv(parts[2:])
            model = kv.get("model", "").replace("_", " ").strip()
            product = kv.get("product", "").strip()
            devices.append(
                DeviceInfo(
                    device_id=parts[0],
                    platform=self.key,
                    status=parts[1],
                    model=model,
                    product=product,
                )
            )
        return devices

    def install_command(
        self,
        device_id: str,
        package: Path,
        *,
        allow_test: bool = False,
        executable: Optional[str] = None,
    ) -> List[str]:
        command = [executable or resolve_adb_executable(), "-s", device_id, "install"]
        if allow_test:
            command.append("-t")
        command.append(str(package))
        return command

    def crash_log_destination(self, output_dir: Path) -> Path:
        return output_dir / "crash.log"

    def collect_crash_log(
        self,
        device_id: str,
        output_dir: Path,
        cancel: Optional[threading.Event] = None,
    ) -> CollectResult:
        """Append `dumpsys dropbox --print` to crash.log; nothing is written on failure."""
        log_path = self.crash_log_destination(output_dir)
        command = [resolve_adb_executable(), "-s", device_id, "shell", "dumpsys", "dropbox", "--print"]
        completed = run_transfer(command, cancel)
        if completed.returncode != 0 or not completed.stdout:
            return CollectResult(command=command, process=completed)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8", newline="\n") as log_file:
            log_file.write(completed.stdout)
            if not completed.stdout.endswith("\n"):
                log_file.write("\n")
        return CollectResult(command=command, process=completed, appended_to=log_path)

    def collect_app_log(
        self,
        device_id: str,
        output_dir: Path,
        target_key: str,
        cancel: Optional[threading.Event] = None,
    ) -> CollectResult:
        """Pull one known app files directory directly and archive it locally."""
        try:
            target = APP_LOG_TARGETS[target_key]
        except KeyError as error:
            raise ValueError(f"unknown Android app log target: {target_key}") from error
        adb = resolve_adb_executable()
        return collect_app_log_dir(
            device_id=device_id,
            output_dir=output_dir,
            target_key=target_key,
            target=target,
            build_command=lambda local_dest: [adb, "-s", device_id, "pull", target.remote_path, str(local_dest)],
            cancel=cancel,
        )


ANDROID = AndroidDriver()
