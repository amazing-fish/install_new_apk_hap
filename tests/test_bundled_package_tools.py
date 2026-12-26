import sys

import pytest

from infra import tools
from infra.tools import MetadataTools


def executable_fixture(path):
    path.touch()
    path.chmod(0o755)
    return path


@pytest.fixture
def bundled_tools(monkeypatch, tmp_path):
    root = tmp_path / 'onefile extraction'
    folder = root / 'package_tools'
    folder.mkdir(parents=True)
    for name in ('aapt2.exe', 'restool.exe'):
        executable_fixture(folder / name)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(root), raising=False)
    for name in ('AAPT2_EXECUTABLE', 'RESTOOL_EXECUTABLE'):
        monkeypatch.delenv(name, raising=False)
    return folder


@pytest.mark.parametrize('host_sdk', [False, True])
def test_onefile_uses_its_tools_without_requiring_or_selecting_host_sdk(
    monkeypatch, bundled_tools, tmp_path, host_sdk,
):
    old_tool = executable_fixture(tmp_path / 'old-sdk.exe')
    monkeypatch.setattr(tools.shutil, 'which', lambda name: str(old_tool) if host_sdk else None)
    monkeypatch.setattr(tools, 'resolve_hdc_executable', lambda: str(old_tool))
    monkeypatch.setenv('ANDROID_SDK_ROOT', str(tmp_path / 'absent-sdk'))
    monkeypatch.delenv('ANDROID_HOME', raising=False)
    assert tools.resolve_metadata_tools() == MetadataTools(
        str(bundled_tools / 'aapt2.exe'), str(bundled_tools / 'restool.exe'),
    )


def test_explicit_override_is_respected_and_invalid_override_does_not_fall_back(
    monkeypatch, bundled_tools, tmp_path,
):
    override = executable_fixture(tmp_path / 'explicit-aapt2.exe')
    monkeypatch.setenv('AAPT2_EXECUTABLE', str(override))
    monkeypatch.setenv('RESTOOL_EXECUTABLE', str(tmp_path / 'absent.exe'))
    assert tools.resolve_metadata_tools() == MetadataTools(str(override), None)


def test_missing_onefile_tool_does_not_hide_packaging_failure_with_host_sdk(
    monkeypatch, bundled_tools, tmp_path,
):
    (bundled_tools / 'restool.exe').unlink()
    old_tool = executable_fixture(tmp_path / 'restool.exe')
    monkeypatch.setattr(tools.shutil, 'which', lambda name: str(old_tool))
    monkeypatch.setattr(tools, 'resolve_hdc_executable', lambda: str(old_tool))
    assert tools.resolve_metadata_tools() == MetadataTools(str(bundled_tools / 'aapt2.exe'), None)


def _write_tools_zip(zip_path, *, corrupt_hash: bool = False):
    import hashlib
    import json
    import zipfile

    files_data = {
        'aapt2.exe': b'fake-aapt2-binary-payload',
        'restool.exe': b'fake-restool-binary-payload',
        'AAPT2-NOTICE.txt': b'aapt2 notice',
        'RESTOOL-NOTICE.txt': b'restool notice',
    }
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files_data.items()}
    if corrupt_hash:
        hashes['aapt2.exe'] = '0' * 64
    manifest = json.dumps({'schema_version': 1, 'platform': 'windows-x64', 'files': hashes}).encode('utf-8')
    with zipfile.ZipFile(zip_path, 'w') as archive:
        for name, data in files_data.items():
            archive.writestr(name, data)
        archive.writestr('manifest.json', manifest)
    return files_data


def test_onefile_zip_lazily_extracts_to_persistent_cache_and_reuses_fast_path(monkeypatch, tmp_path):
    meipass = tmp_path / 'mei_run1'
    meipass.mkdir()
    _write_tools_zip(meipass / 'package_tools.zip')
    cache_base = tmp_path / 'persistent_cache'
    cache_base.mkdir()

    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(meipass), raising=False)
    monkeypatch.setattr(tools, '_persistent_tools_cache_root', lambda: cache_base)
    for name in ('AAPT2_EXECUTABLE', 'RESTOOL_EXECUTABLE'):
        monkeypatch.delenv(name, raising=False)

    first = tools.bundled_tools_directory()
    assert first is not None and first.is_dir()
    assert first.parent == cache_base
    assert (first / 'aapt2.exe').is_file()
    assert (first / 'restool.exe').is_file()
    assert (first / 'manifest.json').is_file()

    # Second launch from a brand new _MEIPASS extracts zero files if cached directory matches.
    meipass2 = tmp_path / 'mei_run2'
    meipass2.mkdir()
    _write_tools_zip(meipass2 / 'package_tools.zip')
    monkeypatch.setattr(sys, '_MEIPASS', str(meipass2), raising=False)
    aapt_inode_before = (first / 'aapt2.exe').stat().st_ino
    second = tools.bundled_tools_directory()
    assert second == first
    assert (second / 'aapt2.exe').stat().st_ino == aapt_inode_before

    resolved = tools.resolve_metadata_tools()
    assert resolved == MetadataTools(str(first / 'aapt2.exe'), str(first / 'restool.exe'))

    # Corrupting a cached binary without touching manifest.json must trigger repair.
    (first / 'aapt2.exe').write_bytes(b'corrupted-nonempty-payload')
    repaired = tools.bundled_tools_directory()
    assert repaired == first
    assert (repaired / 'aapt2.exe').read_bytes() == b'fake-aapt2-binary-payload'


def test_persistent_tools_cache_root_uses_localappdata_on_windows(monkeypatch, tmp_path):
    import types

    real_os = tools.os
    os_proxy = types.SimpleNamespace(
        name='nt',
        environ=real_os.environ,
        access=real_os.access,
        W_OK=real_os.W_OK,
    )
    monkeypatch.setattr(tools, 'os', os_proxy)
    local_dir = tmp_path / 'localappdata'
    monkeypatch.setenv('LOCALAPPDATA', str(local_dir))
    monkeypatch.delenv('APPDATA', raising=False)

    root = tools._persistent_tools_cache_root()
    assert root == local_dir / 'install_new_apk_hap' / 'package_tools'
    assert root.is_dir()


def test_onefile_zip_falls_back_to_temp_when_localappdata_missing(monkeypatch, tmp_path):
    meipass = tmp_path / 'mei_clean_env'
    meipass.mkdir()
    _write_tools_zip(meipass / 'package_tools.zip')
    temp_root = tmp_path / 'clean_temp'
    temp_root.mkdir()

    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(meipass), raising=False)
    monkeypatch.delenv('LOCALAPPDATA', raising=False)
    monkeypatch.delenv('APPDATA', raising=False)
    monkeypatch.setattr(tools.tempfile, 'gettempdir', lambda: str(temp_root))

    extracted = tools.bundled_tools_directory()
    assert extracted is not None and extracted.is_dir()
    assert str(temp_root) in str(extracted)
    assert (extracted / 'aapt2.exe').is_file()


def test_onefile_zip_rejects_tampered_binary_hash(monkeypatch, tmp_path):
    meipass = tmp_path / 'mei_bad'
    meipass.mkdir()
    _write_tools_zip(meipass / 'package_tools.zip', corrupt_hash=True)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(meipass), raising=False)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'local'))

    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        tools.bundled_tools_directory()


def _write_device_tools_zip(zip_path, *, corrupt_hash: bool = False):
    import hashlib
    import json
    import zipfile

    files_data = {
        'adb.exe': b'fake-adb-binary-payload',
        'AdbWinApi.dll': b'fake-adb-win-api',
        'AdbWinUsbApi.dll': b'fake-adb-win-usb-api',
        'ADB-NOTICE.txt': b'adb notice',
        'hdc.exe': b'fake-hdc-binary-payload',
        'libusb_shared.dll': b'fake-libusb',
        'HDC-NOTICE.txt': b'hdc notice',
    }
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files_data.items()}
    if corrupt_hash:
        hashes['hdc.exe'] = 'f' * 64
    manifest = json.dumps({'schema_version': 1, 'platform': 'windows-x64', 'files': hashes}).encode('utf-8')
    with zipfile.ZipFile(zip_path, 'w') as archive:
        for name, data in files_data.items():
            archive.writestr(name, data)
        archive.writestr('manifest.json', manifest)
    return files_data


def _clear_device_env(monkeypatch, tmp_path):
    for key in (
        'ADB_EXECUTABLE', 'ANDROID_SDK_ROOT', 'ANDROID_HOME',
        'HDC_EXECUTABLE', 'HDC_PATH', 'DEVECO_SDK_HOME',
        'LOCALAPPDATA', 'APPDATA', 'ProgramFiles', 'ProgramFiles(x86)',
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('PATH', str(tmp_path / 'empty-path'))


def test_device_tools_zip_lazily_extracts_repairs_and_rejects_tamper(monkeypatch, tmp_path):
    meipass = tmp_path / 'mei_dev'
    meipass.mkdir()
    _write_device_tools_zip(meipass / 'device_tools.zip')
    cache_root = tmp_path / 'dev_cache'
    cache_root.mkdir()
    _clear_device_env(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(meipass), raising=False)
    monkeypatch.setattr(tools, '_persistent_tools_cache_root', lambda subdir='package_tools', temp_dirname='t': cache_root)

    first = tools.bundled_device_tools_directory()
    assert first is not None and first.parent == cache_root
    assert (first / 'adb.exe').is_file()
    assert (first / 'hdc.exe').is_file()

    (first / 'hdc.exe').write_bytes(b'corrupted')
    repaired = tools.bundled_device_tools_directory()
    assert repaired == first
    assert (repaired / 'hdc.exe').read_bytes() == b'fake-hdc-binary-payload'

    bad_mei = tmp_path / 'mei_bad_dev'
    bad_mei.mkdir()
    _write_device_tools_zip(bad_mei / 'device_tools.zip', corrupt_hash=True)
    monkeypatch.setattr(sys, '_MEIPASS', str(bad_mei), raising=False)
    with pytest.raises(tools.HdcError, match='SHA-256 mismatch'):
        tools._fallback_device_tool('hdc.exe', tools.HdcError)


def test_frozen_prefers_host_tools_without_extracting_device_tools_zip(monkeypatch, tmp_path):
    import os

    meipass = tmp_path / 'mei_host'
    meipass.mkdir()
    _write_device_tools_zip(meipass / 'device_tools.zip')
    host_dir = tmp_path / 'host_bin'
    host_dir.mkdir()
    host_adb = executable_fixture(host_dir / ('adb.exe' if os.name == 'nt' else 'adb'))
    host_hdc = executable_fixture(host_dir / ('hdc.exe' if os.name == 'nt' else 'hdc'))

    _clear_device_env(monkeypatch, tmp_path)
    monkeypatch.setenv('PATH', str(host_dir))
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(meipass), raising=False)
    extracted = []
    monkeypatch.setattr(tools, 'bundled_device_tools_directory', lambda: extracted.append(True) or None)

    assert tools.resolve_adb() == tools.ToolResolution(str(host_adb.resolve()), 'system')
    assert tools.resolve_hdc() == tools.ToolResolution(str(host_hdc.resolve()), 'system')
    assert extracted == []


def test_frozen_falls_back_to_bundled_device_tools_in_zero_env(monkeypatch, tmp_path):
    import os

    meipass = tmp_path / 'mei_zero'
    meipass.mkdir()
    _write_device_tools_zip(meipass / 'device_tools.zip')
    cache_root = tmp_path / 'zero_cache'
    cache_root.mkdir()
    _clear_device_env(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(meipass), raising=False)
    monkeypatch.setattr(tools, '_persistent_tools_cache_root', lambda subdir='package_tools', temp_dirname='t': cache_root)
    if os.name != 'nt':
        # Test source/resolution using matching executable names on POSIX.
        monkeypatch.setattr(tools, 'executable_name', lambda stem: f'{stem}.exe')

    adb_res = tools.resolve_adb()
    hdc_res = tools.resolve_hdc()
    assert adb_res.source == 'bundled' and adb_res.path.endswith('adb.exe')
    assert hdc_res.source == 'bundled' and hdc_res.path.endswith('hdc.exe')
