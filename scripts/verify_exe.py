"""Verify a built Windows standalone EXE in a clean environment without SDKs on PATH."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "vendor" / "metadata-tools" / "windows-x64" / "manifest.json"
DEVICE_MANIFEST = ROOT / "vendor" / "device-tools" / "windows-x64" / "manifest.json"


class _VS_FIXEDFILEINFO(ctypes.Structure):
    _fields_ = [
        ("dwSignature", ctypes.c_uint32),
        ("dwStrucVersion", ctypes.c_uint32),
        ("dwFileVersionMS", ctypes.c_uint32),
        ("dwFileVersionLS", ctypes.c_uint32),
        ("dwProductVersionMS", ctypes.c_uint32),
        ("dwProductVersionLS", ctypes.c_uint32),
        ("dwFileFlagsMask", ctypes.c_uint32),
        ("dwFileFlags", ctypes.c_uint32),
        ("dwFileOS", ctypes.c_uint32),
        ("dwFileType", ctypes.c_uint32),
        ("dwFileSubtype", ctypes.c_uint32),
        ("dwFileDateMS", ctypes.c_uint32),
        ("dwFileDateLS", ctypes.c_uint32),
    ]


def read_pe_file_version(exe: Path) -> str | None:
    """Read Windows PE VS_FIXEDFILEINFO FileVersion (e.g. '1.2.1.0'); returns None on non-Windows."""
    if os.name != "nt":
        return None
    version_dll = ctypes.WinDLL("version", use_last_error=True)
    get_size = version_dll.GetFileVersionInfoSizeW
    get_size.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    get_size.restype = wintypes.DWORD

    get_info = version_dll.GetFileVersionInfoW
    get_info.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    get_info.restype = wintypes.BOOL

    query_value = version_dll.VerQueryValueW
    query_value.argtypes = [
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.UINT),
    ]
    query_value.restype = wintypes.BOOL

    handle = wintypes.DWORD(0)
    size = int(get_size(str(exe), ctypes.byref(handle)))
    if size <= 0:
        return None
    buf = ctypes.create_string_buffer(size)
    if not get_info(str(exe), 0, size, buf):
        return None
    ptr = ctypes.c_void_p()
    length = wintypes.UINT(0)
    if not query_value(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
        return None
    if not ptr.value or length.value < ctypes.sizeof(_VS_FIXEDFILEINFO):
        return None
    fixed = ctypes.cast(ptr, ctypes.POINTER(_VS_FIXEDFILEINFO)).contents
    if fixed.dwSignature != 0xFEEF04BD:
        return None
    major = (fixed.dwFileVersionMS >> 16) & 0xFFFF
    minor = fixed.dwFileVersionMS & 0xFFFF
    patch = (fixed.dwFileVersionLS >> 16) & 0xFFFF
    build = fixed.dwFileVersionLS & 0xFFFF
    return f"{major}.{minor}.{patch}.{build}"


def print_summary_json(summary: dict, stream=None) -> None:
    """Write summary JSON without failing on legacy Windows console encodings (e.g. cp1252)."""
    target = stream if stream is not None else sys.stdout
    try:
        target.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    except UnicodeEncodeError:
        target.write(json.dumps(summary, ensure_ascii=True, indent=2) + "\n")


def main() -> None:
    import hashlib

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    exe = args.exe.resolve()
    if not exe.is_file():
        raise SystemExit(f"EXE not found: {exe}")

    clean_env = {
        "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
        "PATH": os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"),
        "TEMP": tempfile.gettempdir(),
        "TMP": tempfile.gettempdir(),
    }

    with tempfile.TemporaryDirectory(prefix="verify_installer_exe_") as tmp:
        tmp_dir = Path(tmp)
        env_json = tmp_dir / "env.json"
        notices_dir = tmp_dir / "notices"
        subprocess.run([str(exe), "--env-check", str(env_json)], env=clean_env, check=True)
        subprocess.run([str(exe), "--tool-notices", str(notices_dir)], env=clean_env, check=True)

        env_report = json.loads(env_json.read_text(encoding="utf-8"))
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        device_manifest = json.loads(DEVICE_MANIFEST.read_text(encoding="utf-8"))
        for req in (
            "AAPT2-NOTICE.txt",
            "RESTOOL-NOTICE.txt",
            "manifest.json",
            "ADB-NOTICE.txt",
            "HDC-NOTICE.txt",
            "device-tools-manifest.json",
        ):
            if not (notices_dir / req).is_file():
                raise SystemExit(f"Missing exported notice file: {req}")

        assert env_report["tools"]["aapt2"]["available"], "Bundled aapt2 not detected in isolated EXE"
        assert env_report["tools"]["restool"]["available"], "Bundled restool not detected in isolated EXE"
        adb_info = env_report["tools"]["adb"]
        hdc_info = env_report["tools"]["hdc"]
        if not adb_info.get("available") or adb_info.get("source") != "bundled":
            raise SystemExit(f"Bundled adb fallback not active in isolated EXE: {adb_info}")
        if not hdc_info.get("available") or hdc_info.get("source") != "bundled":
            raise SystemExit(f"Bundled hdc fallback not active in isolated EXE: {hdc_info}")

        bundled_device_dir_str = env_report.get("bundled_device_directory")
        if not bundled_device_dir_str:
            raise SystemExit(f"Missing bundled_device_directory in --env-check output: {env_report}")
        bundled_device_dir = Path(bundled_device_dir_str)
        for name, expected_hash in device_manifest["files"].items():
            target_file = bundled_device_dir / name
            if not target_file.is_file():
                raise SystemExit(f"Missing extracted device tool file: {target_file}")
            actual_hash = hashlib.sha256(target_file.read_bytes()).hexdigest()
            if actual_hash != expected_hash:
                raise SystemExit(
                    f"Extracted device tool {name} hash mismatch: expected {expected_hash}, got {actual_hash}"
                )

        # Smoke-test extracted binaries without starting persistent servers.
        adb_ver = subprocess.run(
            [adb_info["path"], "version"],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if adb_ver.returncode != 0 or "Android Debug Bridge version" not in (adb_ver.stdout or ""):
            raise SystemExit(
                f"Bundled adb version smoke test failed (rc={adb_ver.returncode}): "
                f"stdout={adb_ver.stdout!r}, stderr={adb_ver.stderr!r}"
            )
        hdc_ver = subprocess.run(
            [hdc_info["path"], "-v"],
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        hdc_out = f"{hdc_ver.stdout or ''}\n{hdc_ver.stderr or ''}".strip()
        if hdc_ver.returncode != 0 or "Ver:" not in hdc_out:
            raise SystemExit(
                f"Bundled hdc -v smoke test failed (rc={hdc_ver.returncode}): "
                f"stdout={hdc_ver.stdout!r}, stderr={hdc_ver.stderr!r}"
            )

        expected_version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        if env_report.get("web_dist_ready") is not True:
            raise SystemExit(f"Bundled frontend web_dist/index.html missing in isolated EXE: {env_report}")
        if env_report.get("webview_available") is not True:
            raise SystemExit(f"PyWebView / clr_loader runtime unavailable in isolated EXE: {env_report}")
        if env_report.get("webview_js_ready") is not True:
            raise SystemExit(f"PyWebView JS bridge assets (api.js / polyfill.js) missing in isolated EXE: {env_report}")
        if env_report.get("version") != expected_version:
            raise SystemExit(
                f"Embedded VERSION mismatch in isolated EXE: expected {expected_version!r}, got {env_report.get('version')!r}"
            )

        pe_file_version = read_pe_file_version(exe)
        if os.name == "nt":
            ver_parts = [p for p in expected_version.lstrip("vV").split(".") if p]
            while len(ver_parts) < 4:
                ver_parts.append("0")
            expected_pe = ".".join(ver_parts[:4])
            if pe_file_version != expected_pe:
                raise SystemExit(
                    f"Windows PE FileVersion mismatch in isolated EXE: expected {expected_pe!r}, got {pe_file_version!r}"
                )

        # Exercise the bundled tools on real compiled fixtures, as v0.10 did.
        fixtures = ROOT / "tests" / "fixtures" / "package_labels"
        labels_json = tmp_dir / "labels.json"
        packages = [fixtures / "compiled.apk", fixtures / "compiled.hap", fixtures / "compiled-v2.hap"]
        subprocess.run([str(exe), "--package-label-report", str(labels_json), *map(str, packages)],
                       env=clean_env, check=True)
        labels = json.loads(labels_json.read_text(encoding="utf-8"))
        reported = labels.get("packages", [])
        expected_paths = [str(p.resolve()) for p in packages]
        actual_paths = [
            str(Path(row["path"]).resolve())
            for row in reported
            if isinstance(row, dict) and row.get("path")
        ]
        if (
            len(reported) != len(expected_paths)
            or len(set(actual_paths)) != len(expected_paths)
            or set(actual_paths) != set(expected_paths)
        ):
            raise SystemExit(
                f"Incomplete or mismatched package fixture results: expected {expected_paths}, got {reported}"
            )
        for row in reported:
            if row.get("status") != "resolved" or row.get("name") != "Demo 默认名称":
                raise SystemExit(f"Unexpected package label in isolated EXE: {row}")
        bundled_hashes = labels.get("bundled_sha256", {})
        for name in ("aapt2.exe", "restool.exe"):
            if bundled_hashes.get(name) != manifest["files"][name]:
                raise SystemExit(f"Embedded {name} hash does not match manifest")

        summary = {
            "exe": str(exe),
            "size_bytes": exe.stat().st_size,
            "version": env_report.get("version"),
            "pe_file_version": pe_file_version,
            "web_dist_ready": env_report.get("web_dist_ready"),
            "webview_available": env_report.get("webview_available"),
            "webview_js_ready": env_report.get("webview_js_ready"),
            "bundled_directory": env_report.get("bundled_directory"),
            "bundled_device_directory": bundled_device_dir_str,
            "manifest_files": sorted(manifest["files"].keys()),
            "device_manifest_files": sorted(device_manifest["files"].keys()),
            "device_tool_versions": {
                "adb": (adb_ver.stdout or "").strip(),
                "hdc": hdc_out,
            },
            "tools": env_report["tools"],
            "packages": labels["packages"],
        }
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print_summary_json(summary)


if __name__ == "__main__":
    main()
