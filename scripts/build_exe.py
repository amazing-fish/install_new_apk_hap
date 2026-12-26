"""Build a standalone Windows x64 EXE: compiles React frontend, verifies pinned metadata tools, bundles with PyInstaller."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
WEB_DIST = ROOT / "backend" / "web_dist"
APP_ICON = ROOT / "backend" / "assets" / "app_icon.ico"
TOOLS = ROOT / "vendor" / "metadata-tools" / "windows-x64"
REQUIRED_FILES = {"aapt2.exe", "restool.exe", "AAPT2-NOTICE.txt", "RESTOOL-NOTICE.txt"}
DEVICE_TOOLS = ROOT / "vendor" / "device-tools" / "windows-x64"
REQUIRED_DEVICE_FILES = {
    "adb.exe",
    "AdbWinApi.dll",
    "AdbWinUsbApi.dll",
    "ADB-NOTICE.txt",
    "hdc.exe",
    "libusb_shared.dll",
    "HDC-NOTICE.txt",
}

EXCLUDED_MODULES = [
    "tkinter",
    "_tkinter",
    "unittest",
    "pydoc",
    "doctest",
    "test",
    "xmlrpc",
    "pdb",
    "bdb",
    "turtle",
    "turtledemo",
    "ensurepip",
    "venv",
    "pip",
    "setuptools",
    "pkg_resources",
    "distutils",
    "sqlite3",
    "_sqlite3",
    "cryptography",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "qtpy",
    "gi",
    "wx",
    "cefpython3",
    "webview.platforms.qt",
    "webview.platforms.gtk",
    "webview.platforms.cocoa",
    "webview.platforms.android",
    "webview.platforms.cef",
]


def _verify_tools_bundle(directory: Path, required_files: set[str], label: str) -> list[Path]:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if (
        manifest.get("schema_version") != 1
        or manifest.get("platform") != "windows-x64"
        or set(manifest.get("files", {})) != required_files
    ):
        raise ValueError(f"Incomplete or unsupported {label} manifest")
    for name, expected in manifest["files"].items():
        path = directory / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"{label} file missing or SHA-256 mismatch: {name}")
    return [directory / name for name in sorted(required_files | {"manifest.json"})]


def verify_bundle(directory: Path) -> list[Path]:
    return _verify_tools_bundle(directory, REQUIRED_FILES, "Metadata tool")


def verify_device_bundle(directory: Path = DEVICE_TOOLS) -> list[Path]:
    return _verify_tools_bundle(directory, REQUIRED_DEVICE_FILES, "Device tool")


def create_package_tools_archive(files: list[Path], output_zip: Path) -> Path:
    """Pack verified metadata tools into a compressed archive for lazy first-run extraction."""
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(files, key=lambda p: p.name):
            info = zipfile.ZipInfo(path.name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
    return output_zip


def parse_version_tuple(version_str: str) -> tuple[int, int, int, int]:
    """Parse repository VERSION (e.g. 'v1.2.1') into a 4-part Windows PE version tuple."""
    raw = version_str.strip().lstrip("vV")
    parts: list[int] = []
    for token in raw.split("."):
        digits = ""
        for ch in token:
            if ch.isdigit():
                digits += ch
            else:
                break
        if not digits:
            raise ValueError(f"Unsupported VERSION format for Windows PE metadata: {version_str!r}")
        value = int(digits)
        if value > 0xFFFF:
            raise ValueError(f"Version component exceeds 16-bit Windows PE limit: {version_str!r}")
        parts.append(value)
    if not parts or len(parts) > 4:
        raise ValueError(f"Unsupported VERSION format for Windows PE metadata: {version_str!r}")
    while len(parts) < 4:
        parts.append(0)
    return (parts[0], parts[1], parts[2], parts[3])


def generate_windows_version_file(version_str: str, output_path: Path) -> Path:
    """Generate a PyInstaller UTF-8 VSVersionInfo text file so Windows shows real EXE version metadata."""
    version_tuple = parse_version_tuple(version_str)
    dotted = ".".join(str(part) for part in version_tuple)
    product_ver = version_str.strip() or dotted
    output_path.parent.mkdir(parents=True, exist_ok=True)
    text = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={version_tuple!r},
    prodvers={version_tuple!r},
    mask=0x3F,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0),
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040904B0',
          [
            StringStruct('CompanyName', 'amazing-fish'),
            StringStruct('FileDescription', 'APK / HAP 安装工具'),
            StringStruct('FileVersion', {dotted!r}),
            StringStruct('InternalName', 'install_new_apk_hap'),
            StringStruct('OriginalFilename', 'install_new_apk_hap.exe'),
            StringStruct('ProductName', 'APK / HAP 安装工具'),
            StringStruct('ProductVersion', {product_ver!r}),
          ],
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [1033, 1200])]),
  ],
)
"""
    output_path.write_text(text, encoding="utf-8")
    return output_path


def generate_pyinstaller_spec(
    *,
    spec_path: Path,
    tools_archive: Path,
    icon_path: Path,
    version_file: Path | None = None,
    device_tools_archive: Path | None = None,
) -> Path:
    """Write a trimmed PyInstaller onefile spec keeping WebView2 runtime loaders and JS bridge intact."""
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    datas = [
        (str(WEB_DIST), "web_dist"),
        (str(ROOT / "VERSION"), "."),
        (str(tools_archive), "."),
    ]
    if device_tools_archive is not None:
        datas.append((str(device_tools_archive), "."))
    if icon_path.is_file():
        datas.append((str(icon_path), "assets"))

    icon_repr = repr(str(icon_path)) if icon_path.is_file() else "None"
    version_repr = repr(str(version_file)) if (version_file is not None and version_file.is_file()) else "None"
    spec_text = f"""# -*- mode: python ; coding: utf-8 -*-
a = Analysis(
    [{repr(str(ROOT / 'backend' / 'main.py'))}],
    pathex=[{repr(str(ROOT / 'backend'))}],
    binaries=[],
    datas={repr(datas)},
    hiddenimports=[],
    hookspath=[],
    hooksconfig={{}},
    runtime_hooks=[],
    excludes={repr(EXCLUDED_MODULES)},
    noarchive=False,
)

def _keep_entry(entry):
    dest = entry[0].replace('\\\\', '/').lower()
    if dest.endswith('webbrowserinterop.x86.dll') or dest.endswith('webbrowserinterop.x64.dll'):
        return False
    if dest.endswith('pywebview-android.jar'):
        return False
    return True

a.datas = [e for e in a.datas if _keep_entry(e)]
a.binaries = [e for e in a.binaries if _keep_entry(e)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='install_new_apk_hap',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon={icon_repr},
    version={version_repr},
)
"""
    spec_path.write_text(spec_text, encoding="utf-8")
    return spec_path


def build_frontend() -> None:
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise SystemExit("npm not found on PATH; cannot build frontend")
    if not (FRONTEND / "node_modules").is_dir():
        subprocess.run([npm, "ci"], cwd=FRONTEND, check=True)
    subprocess.run([npm, "run", "build"], cwd=FRONTEND, check=True)
    if not (WEB_DIST / "index.html").is_file():
        raise SystemExit(f"Frontend build did not produce {WEB_DIST / 'index.html'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--skip-frontend", action="store_true", help="Reuse existing backend/web_dist")
    args = parser.parse_args()

    files = verify_bundle(TOOLS)
    device_files = verify_device_bundle(DEVICE_TOOLS)
    if os.name != "nt" or struct.calcsize("P") != 8:
        raise SystemExit("Build with 64-bit Python on Windows")

    if not args.skip_frontend:
        build_frontend()
    elif not (WEB_DIST / "index.html").is_file():
        raise SystemExit(f"--skip-frontend specified but {WEB_DIST / 'index.html'} is missing")

    tools_archive = create_package_tools_archive(files, ROOT / "build" / "package_tools.zip")
    device_tools_archive = create_package_tools_archive(device_files, ROOT / "build" / "device_tools.zip")
    version_str = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    version_file = generate_windows_version_file(
        version_str,
        ROOT / "build" / "version_info.txt",
    )
    spec_path = generate_pyinstaller_spec(
        spec_path=ROOT / "build" / "install_new_apk_hap.spec",
        tools_archive=tools_archive,
        device_tools_archive=device_tools_archive,
        icon_path=APP_ICON,
        version_file=version_file,
    )
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--workpath",
        str(ROOT / "build" / "pyinstaller"),
        "--distpath",
        str(args.dist_dir.resolve()),
        str(spec_path),
    ]
    subprocess.run(command, cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
