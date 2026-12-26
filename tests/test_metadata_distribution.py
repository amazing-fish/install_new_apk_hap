import hashlib
import io
import json
import sys
import zipfile

import pytest

from scripts.build_exe import (
    DEVICE_TOOLS,
    REQUIRED_DEVICE_FILES,
    REQUIRED_FILES,
    TOOLS,
    create_package_tools_archive,
    generate_pyinstaller_spec,
    generate_windows_version_file,
    parse_version_tuple,
    verify_bundle,
    verify_device_bundle,
)
from scripts.verify_exe import print_summary_json, read_pe_file_version
import cli


def test_checked_in_bundle_has_all_pinned_tools_and_notices():
    assert {path.name for path in verify_bundle(TOOLS)} == REQUIRED_FILES | {'manifest.json'}


def test_checked_in_device_bundle_has_all_pinned_tools_and_notices():
    assert {path.name for path in verify_device_bundle(DEVICE_TOOLS)} == REQUIRED_DEVICE_FILES | {'manifest.json'}


@pytest.mark.parametrize('fault', ['missing_tool', 'changed_bytes', 'omitted_notice'])
def test_incomplete_or_modified_tool_bundle_cannot_be_built(tmp_path, fault):
    hashes = {}
    for name in REQUIRED_FILES:
        content = name.encode()
        (tmp_path / name).write_bytes(content)
        hashes[name] = hashlib.sha256(content).hexdigest()
    if fault == 'missing_tool':
        (tmp_path / 'restool.exe').unlink()
    elif fault == 'changed_bytes':
        (tmp_path / 'aapt2.exe').write_bytes(b'wrong executable')
    else:
        del hashes['RESTOOL-NOTICE.txt']
    (tmp_path / 'manifest.json').write_text(json.dumps({
        'schema_version': 1, 'platform': 'windows-x64', 'files': hashes,
    }))
    with pytest.raises(ValueError):
        verify_bundle(tmp_path)


def test_diagnostic_reports_actual_success_and_failure_without_starting_gui(tmp_path):
    good = tmp_path / 'literal.hap'
    with zipfile.ZipFile(good, 'w') as archive:
        archive.writestr('module.json', json.dumps({'app': {'label': '诊断样例'}}))
    bad = tmp_path / 'broken.apk'
    bad.write_bytes(b'not a ZIP')
    output = tmp_path / 'report.json'
    assert cli.run_cli(['--package-label-report', str(output), str(good)]) == 0
    assert cli.run_cli(['--package-label-report', str(output), str(good), str(bad)]) == 1
    report = json.loads(output.read_text(encoding='utf8'))
    assert report['packages'][0]['name'] == '诊断样例'
    assert report['packages'][1]['status'] == 'invalid'
    assert report['packages'][1]['name'] is None


def test_diagnostic_cannot_overwrite_input_package(tmp_path):
    package = tmp_path / 'original.apk'
    package.write_bytes(b'original bytes')
    with pytest.raises(SystemExit) as error:
        cli.run_cli(['--package-label-report', str(package), str(package)])
    assert error.value.code == 2
    assert package.read_bytes() == b'original bytes'


def test_embedded_notices_are_available_without_an_sdk(monkeypatch, tmp_path):
    root = tmp_path / 'frozen'
    directory = root / 'package_tools'
    directory.mkdir(parents=True)
    names = ('AAPT2-NOTICE.txt', 'RESTOOL-NOTICE.txt', 'manifest.json')
    for name in names:
        (directory / name).write_bytes(name.encode())
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(root), raising=False)
    destination = tmp_path / 'exported notices'
    assert cli.run_cli(['--tool-notices', str(destination)]) == 0
    assert {p.name: p.read_bytes() for p in destination.iterdir()} == {
        name: name.encode() for name in names
    }


def test_verify_exe_print_summary_json_handles_cp1252_stdout():
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252")
    print_summary_json({"packages": [{"name": "Demo 默认名称"}]}, stream=stream)
    stream.flush()
    parsed = json.loads(raw.getvalue().decode("cp1252"))
    assert parsed["packages"][0]["name"] == "Demo 默认名称"


def test_env_check_reports_version_web_dist_and_webview_flags(monkeypatch, tmp_path):
    (tmp_path / "VERSION").write_text("v1.0.0\n", encoding="utf-8")
    web_dist = tmp_path / "web_dist"
    web_dist.mkdir()
    (web_dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    out = tmp_path / "env.json"
    assert cli.run_cli(["--env-check", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["version"] == "v1.0.0"
    assert data["web_dist_ready"] is True
    assert isinstance(data["webview_available"], bool)


def test_create_package_tools_archive_and_spec_filtering(tmp_path):
    files = verify_bundle(TOOLS)
    archive_path = create_package_tools_archive(files, tmp_path / "package_tools.zip")
    with zipfile.ZipFile(archive_path, "r") as zf:
        assert set(zf.namelist()) == REQUIRED_FILES | {"manifest.json"}

    spec_path = generate_pyinstaller_spec(
        spec_path=tmp_path / "app.spec",
        tools_archive=archive_path,
        icon_path=tmp_path / "missing.ico",
    )
    spec_text = spec_path.read_text(encoding="utf-8")
    assert "package_tools.zip" in spec_text
    assert "'tkinter'" in spec_text
    assert "webbrowserinterop.x64.dll" in spec_text
    assert "polyfill.js" not in spec_text
    assert "webviewloader.dll" not in spec_text.lower()


def test_windows_version_file_and_spec_wiring(tmp_path):
    assert parse_version_tuple("v1.2.1") == (1, 2, 1, 0)
    assert parse_version_tuple("2.3.4.5") == (2, 3, 4, 5)
    with pytest.raises(ValueError):
        parse_version_tuple("invalid")

    ver_path = generate_windows_version_file("v1.2.1", tmp_path / "version_info.txt")
    content = ver_path.read_text(encoding="utf-8")

    # Evaluate the generated PyInstaller VSVersionInfo payload with stub constructors.
    env = {
        "VSVersionInfo": lambda **kw: kw,
        "FixedFileInfo": lambda **kw: kw,
        "StringFileInfo": lambda kids: kids,
        "StringTable": lambda lang, structs: {"lang": lang, "structs": dict(structs)},
        "StringStruct": lambda k, v: (k, v),
        "VarFileInfo": lambda kids: kids,
        "VarStruct": lambda k, v: (k, v),
    }
    parsed = eval(content, {"__builtins__": {}}, env)
    assert parsed["ffi"]["filevers"] == (1, 2, 1, 0)
    assert parsed["ffi"]["prodvers"] == (1, 2, 1, 0)
    table = parsed["kids"][0][0]
    assert table["lang"] == "040904B0"
    assert table["structs"]["FileVersion"] == "1.2.1.0"
    assert table["structs"]["ProductVersion"] == "v1.2.1"
    assert table["structs"]["OriginalFilename"] == "install_new_apk_hap.exe"

    files = verify_bundle(TOOLS)
    archive_path = create_package_tools_archive(files, tmp_path / "package_tools.zip")
    spec_path = generate_pyinstaller_spec(
        spec_path=tmp_path / "app_ver.spec",
        tools_archive=archive_path,
        icon_path=tmp_path / "missing.ico",
        version_file=ver_path,
    )
    assert repr(str(ver_path)) in spec_path.read_text(encoding="utf-8")
    if sys.platform != "win32":
        assert read_pe_file_version(ver_path) is None


@pytest.mark.parametrize('fault', ['missing_dll', 'changed_bytes', 'omitted_notice'])
def test_incomplete_or_modified_device_bundle_cannot_be_built(tmp_path, fault):
    hashes = {}
    for name in REQUIRED_DEVICE_FILES:
        content = name.encode()
        (tmp_path / name).write_bytes(content)
        hashes[name] = hashlib.sha256(content).hexdigest()
    if fault == 'missing_dll':
        (tmp_path / 'libusb_shared.dll').unlink()
    elif fault == 'changed_bytes':
        (tmp_path / 'adb.exe').write_bytes(b'wrong executable')
    else:
        del hashes['HDC-NOTICE.txt']
    (tmp_path / 'manifest.json').write_text(json.dumps({
        'schema_version': 1, 'platform': 'windows-x64', 'files': hashes,
    }))
    with pytest.raises(ValueError):
        verify_device_bundle(tmp_path)


def test_spec_includes_device_tools_archive_and_notices_export_both(monkeypatch, tmp_path):
    files = verify_bundle(TOOLS)
    device_files = verify_device_bundle(DEVICE_TOOLS)
    archive_path = create_package_tools_archive(files, tmp_path / "package_tools.zip")
    device_archive_path = create_package_tools_archive(device_files, tmp_path / "device_tools.zip")
    with zipfile.ZipFile(device_archive_path, "r") as zf:
        assert set(zf.namelist()) == REQUIRED_DEVICE_FILES | {"manifest.json"}

    spec_path = generate_pyinstaller_spec(
        spec_path=tmp_path / "app_dev.spec",
        tools_archive=archive_path,
        device_tools_archive=device_archive_path,
        icon_path=tmp_path / "missing.ico",
    )
    spec_text = spec_path.read_text(encoding="utf-8")
    assert "package_tools.zip" in spec_text
    assert "device_tools.zip" in spec_text

    # Dual notice export via --tool-notices
    root = tmp_path / "frozen_dual"
    meta_dir = root / "package_tools"
    dev_dir = root / "device_tools"
    meta_dir.mkdir(parents=True)
    dev_dir.mkdir(parents=True)
    for name in ("AAPT2-NOTICE.txt", "RESTOOL-NOTICE.txt", "manifest.json"):
        (meta_dir / name).write_bytes(f"meta-{name}".encode())
    for name in ("ADB-NOTICE.txt", "HDC-NOTICE.txt", "manifest.json"):
        (dev_dir / name).write_bytes(f"dev-{name}".encode())

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(root), raising=False)
    out = tmp_path / "dual_notices"
    assert cli.run_cli(["--tool-notices", str(out)]) == 0
    assert {p.name: p.read_bytes() for p in out.iterdir()} == {
        "AAPT2-NOTICE.txt": b"meta-AAPT2-NOTICE.txt",
        "RESTOOL-NOTICE.txt": b"meta-RESTOOL-NOTICE.txt",
        "manifest.json": b"meta-manifest.json",
        "ADB-NOTICE.txt": b"dev-ADB-NOTICE.txt",
        "HDC-NOTICE.txt": b"dev-HDC-NOTICE.txt",
        "device-tools-manifest.json": b"dev-manifest.json",
    }
