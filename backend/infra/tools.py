"""Resolve external tool executables (adb, hdc, aapt2, restool) with unified rules.

An explicit override (`*_EXECUTABLE` and friends) is authoritative: when invalid,
the tool is reported unavailable rather than silently replaced by another copy.
Also supports checking repository-local `vendor/metadata-tools/windows-x64/`
in source runs on Windows so local development gets offline metadata parsing too!
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Dict, Optional, Tuple


class ToolError(RuntimeError):
    """Tool configuration or execution failed, rather than an empty result."""


class AdbError(ToolError):
    pass


class HdcError(ToolError):
    pass


@dataclass(frozen=True)
class ToolResolution:
    path: str
    source: str  # "env" | "custom" | "system" | "bundled"


_CUSTOM_TOOL_PATHS_LOCK = threading.RLock()
_CUSTOM_TOOL_PATHS: Dict[str, str] = {"adb": "", "hdc": ""}


def set_custom_tool_paths(*, adb: Optional[str] = None, hdc: Optional[str] = None) -> None:
    """Update in-memory custom executable paths configured via application settings."""
    with _CUSTOM_TOOL_PATHS_LOCK:
        if adb is not None:
            _CUSTOM_TOOL_PATHS["adb"] = adb.strip()
        if hdc is not None:
            _CUSTOM_TOOL_PATHS["hdc"] = hdc.strip()


def get_custom_tool_paths() -> Dict[str, str]:
    with _CUSTOM_TOOL_PATHS_LOCK:
        return dict(_CUSTOM_TOOL_PATHS)


def clear_custom_tool_paths() -> None:
    with _CUSTOM_TOOL_PATHS_LOCK:
        _CUSTOM_TOOL_PATHS["adb"] = ""
        _CUSTOM_TOOL_PATHS["hdc"] = ""


def executable_name(stem: str) -> str:
    return f"{stem}.exe" if os.name == "nt" else stem


def is_executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def executable_or_none(path: Path) -> Optional[str]:
    return str(path.resolve()) if is_executable(path) else None


def configured_path(value: str) -> Path:
    """Environment values may be quoted and may contain %VARS% or ~."""
    return Path(os.path.expandvars(value.strip().strip('"'))).expanduser()


def _resolve_explicit_path(
    raw_value: str,
    exe_name: str,
    *,
    allow_dir: bool,
    error_cls: type[ToolError],
    error_label: str,
) -> str:
    path = configured_path(raw_value)
    if allow_dir and path.is_dir():
        path /= exe_name
    if not is_executable(path):
        raise error_cls(f"{error_label} 不存在或不可执行：{path}")
    return str(path.resolve())


def resolve_adb() -> ToolResolution:
    """ADB_EXECUTABLE -> custom setting -> PATH / Android SDK -> bundled fallback."""
    name = executable_name("adb")
    value = os.environ.get("ADB_EXECUTABLE", "").strip()
    if value:
        resolved = _resolve_explicit_path(
            value,
            name,
            allow_dir=False,
            error_cls=AdbError,
            error_label="ADB_EXECUTABLE 指定的 adb",
        )
        return ToolResolution(resolved, "env")

    custom = get_custom_tool_paths().get("adb", "")
    if custom:
        resolved = _resolve_explicit_path(
            custom,
            name,
            allow_dir=True,
            error_cls=AdbError,
            error_label="应用设置指定的 adb",
        )
        return ToolResolution(resolved, "custom")

    found = shutil.which(name)
    if found:
        return ToolResolution(str(Path(found).resolve()), "system")

    roots = [os.environ.get(variable, "").strip() for variable in ("ANDROID_SDK_ROOT", "ANDROID_HOME")]
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        roots.append(str(Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk"))
    for root in filter(None, roots):
        found = executable_or_none(configured_path(root) / "platform-tools" / name)
        if found:
            return ToolResolution(found, "system")

    bundled = _fallback_device_tool(name, AdbError)
    if bundled:
        return ToolResolution(bundled, "bundled")

    raise AdbError("未找到 adb；可在设置中指定自定义路径、设置 ADB_EXECUTABLE，或将 platform-tools 加入 PATH")


def resolve_adb_executable() -> str:
    """Return resolved adb executable path."""
    return resolve_adb().path


def resolve_hdc() -> ToolResolution:
    """HDC_EXECUTABLE/HDC_PATH -> custom setting -> DEVECO_SDK_HOME -> PATH / SDK -> bundled fallback."""
    name = executable_name("hdc")
    for variable in ("HDC_EXECUTABLE", "HDC_PATH"):
        value = os.environ.get(variable, "").strip()
        if value:
            resolved = _resolve_explicit_path(
                value,
                name,
                allow_dir=(variable == "HDC_PATH"),
                error_cls=HdcError,
                error_label=f"{variable} 指定的 HDC",
            )
            return ToolResolution(resolved, "env")

    custom = get_custom_tool_paths().get("hdc", "")
    if custom:
        resolved = _resolve_explicit_path(
            custom,
            name,
            allow_dir=True,
            error_cls=HdcError,
            error_label="应用设置指定的 HDC",
        )
        return ToolResolution(resolved, "custom")

    sdk = os.environ.get("DEVECO_SDK_HOME", "").strip()
    if sdk:
        root = configured_path(sdk)
        for relative in ("default/openharmony/toolchains", "openharmony/toolchains", "toolchains"):
            found = executable_or_none(root / relative / name)
            if found:
                return ToolResolution(found, "env")
        raise HdcError(f"DEVECO_SDK_HOME 中未找到可执行的 HDC：{root}")

    found = shutil.which(name)
    if found:
        return ToolResolution(str(Path(found).resolve()), "system")

    if os.name == "nt":
        for variable, relative in (
            ("LOCALAPPDATA", "Huawei/Sdk/default/openharmony/toolchains"),
            ("APPDATA", "Huawei/Sdk/default/openharmony/toolchains"),
            ("ProgramFiles", "Huawei/DevEco Studio/sdk/default/openharmony/toolchains"),
            ("ProgramFiles(x86)", "Huawei/DevEco Studio/sdk/default/openharmony/toolchains"),
        ):
            root = os.environ.get(variable)
            if root:
                found = executable_or_none(Path(root) / relative / name)
                if found:
                    return ToolResolution(found, "system")

    bundled = _fallback_device_tool(name, HdcError)
    if bundled:
        return ToolResolution(bundled, "bundled")

    raise HdcError("未找到 HDC；可在设置中指定自定义路径、设置 HDC_EXECUTABLE，或将 toolchains 加入 PATH")


def resolve_hdc_executable() -> str:
    """Return resolved hdc executable path."""
    return resolve_hdc().path


@dataclass(frozen=True)
class MetadataTools:
    aapt2: Optional[str] = None
    restool: Optional[str] = None


def _configured_tool(variable: str) -> Optional[str]:
    value = os.environ[variable].strip()
    return executable_or_none(configured_path(value)) if value.strip('"') else None


_BUNDLED_TOOLS_LOCK = threading.Lock()
_BUNDLED_DEVICE_TOOLS_LOCK = threading.Lock()


def _persistent_tools_cache_root(
    subdir: str = "package_tools",
    temp_dirname: str = "install_new_apk_hap_tools",
) -> Path:
    """Return a writable persistent directory for lazily extracted bundled tools."""
    if os.name == "nt":
        for var in ("LOCALAPPDATA", "APPDATA"):
            base = os.environ.get(var, "").strip()
            if base:
                candidate = Path(base) / "install_new_apk_hap" / subdir
                try:
                    candidate.mkdir(parents=True, exist_ok=True)
                    if os.access(candidate, os.W_OK):
                        return candidate
                except OSError:
                    pass
    fallback = Path(tempfile.gettempdir()) / temp_dirname
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _is_extracted_tools_dir_valid(target_dir: Path, manifest_bytes: bytes, manifest: dict) -> bool:
    manifest_file = target_dir / "manifest.json"
    try:
        if not manifest_file.is_file() or manifest_file.read_bytes() != manifest_bytes:
            return False
        for name, expected_hash in manifest.get("files", {}).items():
            item = target_dir / name
            if not item.is_file() or not isinstance(expected_hash, str):
                return False
            hasher = hashlib.sha256()
            with item.open("rb") as handle:
                while chunk := handle.read(65536):
                    hasher.update(chunk)
            if hasher.hexdigest() != expected_hash:
                return False
        return True
    except OSError:
        return False


def _extract_bundled_tools_zip(zip_path: Path, *, cache_root: Optional[Path] = None) -> Optional[Path]:
    """Lazily extract a bundled tools zip once into persistent cache and verify SHA-256."""
    with zipfile.ZipFile(zip_path, "r") as archive:
        manifest_bytes = archive.read("manifest.json")
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        files = manifest.get("files")
        if (
            manifest.get("schema_version") != 1
            or manifest.get("platform") != "windows-x64"
            or not isinstance(files, dict)
            or not files
        ):
            raise ValueError(f"Invalid bundled {zip_path.stem} manifest")

        allowed = set(files.keys()) | {"manifest.json"}
        for member in archive.namelist():
            if member not in allowed or "/" in member or "\\" in member or ".." in member:
                raise ValueError(f"Unexpected archive entry in {zip_path.name}: {member}")

        digest = hashlib.sha256(manifest_bytes).hexdigest()[:16]
        resolved_cache_root = cache_root if cache_root is not None else _persistent_tools_cache_root()
        target_dir = resolved_cache_root / digest

        if _is_extracted_tools_dir_valid(target_dir, manifest_bytes, manifest):
            return target_dir

        tmp_dir = Path(tempfile.mkdtemp(prefix=f".extract_{digest}_", dir=resolved_cache_root))
        try:
            for name, expected_hash in files.items():
                data = archive.read(name)
                if hashlib.sha256(data).hexdigest() != expected_hash:
                    raise ValueError(f"SHA-256 mismatch extracting bundled tool: {name}")
                dest = tmp_dir / name
                dest.write_bytes(data)
                if os.name != "nt":
                    dest.chmod(0o755)
            (tmp_dir / "manifest.json").write_bytes(manifest_bytes)

            if _is_extracted_tools_dir_valid(target_dir, manifest_bytes, manifest):
                return target_dir

            if target_dir.exists():
                stale_dir = Path(tempfile.mkdtemp(prefix=f".stale_{digest}_", dir=resolved_cache_root))
                shutil.rmtree(stale_dir, ignore_errors=True)
                try:
                    os.replace(target_dir, stale_dir)
                except OSError:
                    shutil.rmtree(target_dir, ignore_errors=True)
                else:
                    shutil.rmtree(stale_dir, ignore_errors=True)
            try:
                os.replace(tmp_dir, target_dir)
            except OSError:
                if _is_extracted_tools_dir_valid(target_dir, manifest_bytes, manifest):
                    return target_dir
                raise
            return target_dir
        finally:
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir, ignore_errors=True)


def bundled_tools_directory() -> Optional[Path]:
    """Return the frozen application's package_tools directory, lazily extracting archive if needed."""
    root = getattr(sys, "_MEIPASS", None) if getattr(sys, "frozen", False) else None
    if not root:
        return None
    root_path = Path(root)
    direct = root_path / "package_tools"
    if direct.is_dir():
        return direct
    archive = root_path / "package_tools.zip"
    if archive.is_file():
        with _BUNDLED_TOOLS_LOCK:
            if direct.is_dir():
                return direct
            return _extract_bundled_tools_zip(archive)
    return direct


def bundled_device_tools_directory() -> Optional[Path]:
    """Return the frozen application's device_tools directory, lazily extracting archive if present."""
    root = getattr(sys, "_MEIPASS", None) if getattr(sys, "frozen", False) else None
    if not root:
        return None
    root_path = Path(root)
    direct = root_path / "device_tools"
    if direct.is_dir():
        return direct
    archive = root_path / "device_tools.zip"
    if archive.is_file():
        with _BUNDLED_DEVICE_TOOLS_LOCK:
            if direct.is_dir():
                return direct
            cache_root = _persistent_tools_cache_root(
                "device_tools",
                "install_new_apk_hap_device_tools",
            )
            return _extract_bundled_tools_zip(archive, cache_root=cache_root)
    return None


def _repo_vendor_tools_directory() -> Optional[Path]:
    """In Windows source runs, allow using checked-in vendor metadata tools as fallback."""
    if os.name != "nt":
        return None
    candidate = Path(__file__).resolve().parents[2] / "vendor" / "metadata-tools" / "windows-x64"
    return candidate if candidate.is_dir() else None


def _repo_vendor_device_tools_directory() -> Optional[Path]:
    """In Windows source runs, allow using checked-in vendor device tools as fallback."""
    if os.name != "nt":
        return None
    candidate = Path(__file__).resolve().parents[2] / "vendor" / "device-tools" / "windows-x64"
    return candidate if candidate.is_dir() else None


def _fallback_device_tool(name: str, error_cls: type[ToolError]) -> Optional[str]:
    if getattr(sys, "frozen", False):
        try:
            directory = bundled_device_tools_directory()
        except (OSError, ValueError, zipfile.BadZipFile) as err:
            raise error_cls(f"内置工具包损坏或无法解压：{err}") from err
        return executable_or_none(directory / name) if directory else None
    directory = _repo_vendor_device_tools_directory()
    return executable_or_none(directory / name) if directory else None


def _bundled_tool(name: str) -> Optional[str]:
    directory = bundled_tools_directory()
    return executable_or_none(directory / name) if directory else None


def _vendor_tool(name: str) -> Optional[str]:
    directory = _repo_vendor_tools_directory()
    return executable_or_none(directory / name) if directory else None


def resolve_metadata_tools_with_sources() -> Tuple[MetadataTools, Dict[str, Optional[str]]]:
    """Explicit overrides -> bundled EXE tools -> PATH / SDK -> Windows repo vendor fallback."""
    suffix = ".exe" if os.name == "nt" else ""
    aapt_source: Optional[str] = None
    if os.environ.get("AAPT2_EXECUTABLE", "").strip():
        aapt = _configured_tool("AAPT2_EXECUTABLE")
        aapt_source = "env" if aapt else None
    elif getattr(sys, "frozen", False):
        aapt = _bundled_tool("aapt2.exe")
        aapt_source = "bundled" if aapt else None
    else:
        aapt = shutil.which("aapt2" + suffix)
        if aapt:
            aapt_source = "system"
        for variable in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
            if aapt:
                break
            root = os.environ.get(variable, "").strip()
            if root:
                directory = Path(os.path.expandvars(root.strip('"'))).expanduser() / "build-tools"
                versions = [p for p in directory.glob("*") if re.fullmatch(r"\d+(\.\d+)+", p.name)]
                for version in sorted(versions, key=lambda p: tuple(map(int, p.name.split("."))), reverse=True):
                    aapt = executable_or_none(version / ("aapt2" + suffix))
                    if aapt:
                        aapt_source = "system"
                        break
        if not aapt:
            aapt = _vendor_tool("aapt2.exe")
            aapt_source = "bundled" if aapt else None

    restool_source: Optional[str] = None
    if os.environ.get("RESTOOL_EXECUTABLE", "").strip():
        restool = _configured_tool("RESTOOL_EXECUTABLE")
        restool_source = "env" if restool else None
    elif getattr(sys, "frozen", False):
        restool = _bundled_tool("restool.exe")
        restool_source = "bundled" if restool else None
    else:
        restool = shutil.which("restool" + suffix)
        if restool:
            restool_source = "system"
        if not restool:
            try:
                hdc_res = resolve_hdc()
                restool = executable_or_none(Path(hdc_res.path).with_name("restool" + suffix))
                if restool:
                    restool_source = "bundled" if hdc_res.source == "bundled" else "system"
            except (HdcError, OSError):
                pass
        if not restool:
            restool = _vendor_tool("restool.exe")
            restool_source = "bundled" if restool else None
    return MetadataTools(aapt, restool), {"aapt2": aapt_source, "restool": restool_source}


def resolve_metadata_tools() -> MetadataTools:
    """Explicit overrides -> bundled EXE tools -> PATH / SDK -> Windows repo vendor fallback."""
    tools, _sources = resolve_metadata_tools_with_sources()
    return tools


def diagnose_tools() -> Dict[str, Dict[str, Optional[str] | bool]]:
    """Return structured availability, resolved path, and source for all external tools."""
    report: Dict[str, Dict[str, Optional[str] | bool]] = {}
    try:
        adb_res = resolve_adb()
        report["adb"] = {"available": True, "path": adb_res.path, "source": adb_res.source, "error": None}
    except AdbError as err:
        report["adb"] = {"available": False, "path": None, "source": None, "error": str(err)}

    try:
        hdc_res = resolve_hdc()
        report["hdc"] = {"available": True, "path": hdc_res.path, "source": hdc_res.source, "error": None}
    except HdcError as err:
        report["hdc"] = {"available": False, "path": None, "source": None, "error": str(err)}

    meta, sources = resolve_metadata_tools_with_sources()
    report["aapt2"] = {
        "available": bool(meta.aapt2),
        "path": meta.aapt2,
        "source": sources["aapt2"],
        "error": None if meta.aapt2 else "未找到 aapt2（APK 应用名/版本解析不可用，仍可正常安装）",
    }
    report["restool"] = {
        "available": bool(meta.restool),
        "path": meta.restool,
        "source": sources["restool"],
        "error": None if meta.restool else "未找到 restool（HAP 资源型名称解析不可用，仍可正常安装）",
    }
    return report
