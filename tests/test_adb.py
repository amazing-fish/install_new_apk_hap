"""adb resolution and 'adb missing is an error, not zero devices'."""
import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from infra import process, tools
from platforms import DeviceDetectionResult, DeviceInfo, detect_devices
from platforms.android import ANDROID
from platforms.harmony import HARMONY


@pytest.fixture
def isolated_adb(monkeypatch, tmp_path):
    for key in ('ADB_EXECUTABLE', 'ANDROID_SDK_ROOT', 'ANDROID_HOME', 'LOCALAPPDATA'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('PATH', str(tmp_path / 'empty-path'))
    tools.clear_custom_tool_paths()
    monkeypatch.setattr(tools, 'bundled_device_tools_directory', lambda: None)
    monkeypatch.setattr(tools, '_repo_vendor_device_tools_directory', lambda: None)


def adb_at(directory: Path) -> Path:
    path = directory / ('adb.exe' if os.name == 'nt' else 'adb')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    path.chmod(0o755)
    return path.resolve()


def test_resolution_order_explicit_then_path_then_sdk(isolated_adb, monkeypatch, tmp_path):
    explicit = adb_at(tmp_path / 'explicit dir')
    custom = adb_at(tmp_path / 'custom dir')
    on_path = adb_at(tmp_path / 'path')
    sdk = adb_at(tmp_path / 'sdk/platform-tools')
    bundled = adb_at(tmp_path / 'bundled')
    monkeypatch.setenv('ADB_EXECUTABLE', f'"{explicit}"')
    tools.set_custom_tool_paths(adb=str(custom))
    monkeypatch.setenv('PATH', str(on_path.parent))
    monkeypatch.setenv('ANDROID_HOME', str(tmp_path / 'sdk'))
    monkeypatch.setattr(tools, '_repo_vendor_device_tools_directory', lambda: bundled.parent)
    assert tools.resolve_adb() == tools.ToolResolution(str(explicit), 'env')
    monkeypatch.delenv('ADB_EXECUTABLE')
    assert tools.resolve_adb() == tools.ToolResolution(str(custom), 'custom')
    # Custom path also accepts directory containing adb executable.
    tools.set_custom_tool_paths(adb=str(custom.parent))
    assert tools.resolve_adb() == tools.ToolResolution(str(custom), 'custom')
    tools.clear_custom_tool_paths()
    assert tools.resolve_adb() == tools.ToolResolution(str(on_path), 'system')
    monkeypatch.setenv('PATH', str(tmp_path / 'empty-path'))
    assert tools.resolve_adb() == tools.ToolResolution(str(sdk), 'system')
    monkeypatch.delenv('ANDROID_HOME')
    assert tools.resolve_adb() == tools.ToolResolution(str(bundled), 'bundled')
    assert tools.resolve_adb_executable() == str(bundled)


def test_invalid_explicit_adb_does_not_fall_back(isolated_adb, monkeypatch, tmp_path):
    on_path = adb_at(tmp_path / 'path')
    monkeypatch.setenv('PATH', str(on_path.parent))
    monkeypatch.setenv('ADB_EXECUTABLE', str(tmp_path / 'missing' / 'adb.exe'))
    with pytest.raises(tools.AdbError, match='ADB_EXECUTABLE'):
        tools.resolve_adb_executable()


def test_invalid_custom_adb_does_not_fall_back(isolated_adb, monkeypatch, tmp_path):
    on_path = adb_at(tmp_path / 'path')
    bundled = adb_at(tmp_path / 'bundled')
    monkeypatch.setenv('PATH', str(on_path.parent))
    monkeypatch.setattr(tools, '_repo_vendor_device_tools_directory', lambda: bundled.parent)
    tools.set_custom_tool_paths(adb=str(tmp_path / 'missing' / 'adb.exe'))
    with pytest.raises(tools.AdbError, match='应用设置指定'):
        tools.resolve_adb_executable()


def test_diagnose_tools_reports_adb_source(isolated_adb, monkeypatch, tmp_path):
    assert tools.diagnose_tools()['adb']['source'] is None
    bundled = adb_at(tmp_path / 'bundled')
    monkeypatch.setattr(tools, '_repo_vendor_device_tools_directory', lambda: bundled.parent)
    assert tools.diagnose_tools()['adb'] == {
        'available': True, 'path': str(bundled), 'source': 'bundled', 'error': None,
    }
    on_path = adb_at(tmp_path / 'path')
    monkeypatch.setenv('PATH', str(on_path.parent))
    assert tools.diagnose_tools()['adb']['source'] == 'system'
    custom = adb_at(tmp_path / 'custom')
    tools.set_custom_tool_paths(adb=str(custom))
    assert tools.diagnose_tools()['adb']['source'] == 'custom'
    explicit = adb_at(tmp_path / 'env')
    monkeypatch.setenv('ADB_EXECUTABLE', str(explicit))
    assert tools.diagnose_tools()['adb']['source'] == 'env'


def test_unusable_sdk_root_is_skipped_not_fatal(isolated_adb, monkeypatch, tmp_path):
    monkeypatch.setenv('ANDROID_SDK_ROOT', str(tmp_path / 'not-an-sdk'))
    sdk = adb_at(tmp_path / 'real-sdk/platform-tools')
    monkeypatch.setenv('ANDROID_HOME', str(tmp_path / 'real-sdk'))
    assert tools.resolve_adb_executable() == str(sdk)


def test_missing_adb_is_reported_and_harmony_devices_are_kept(isolated_adb, monkeypatch):
    harmony = DeviceInfo('harmony-a', 'harmony', 'device')
    monkeypatch.setattr(HARMONY, 'detect', lambda cancel=None: [harmony])
    result = detect_devices()
    assert result.devices == [harmony]
    assert '未找到 adb' in result.android_error
    assert result.harmony_error is None


@pytest.mark.parametrize('outcome,expected', [
    ((1, '', 'cannot connect to daemon'), '返回码 1'),
    ((0, '', '', {'timed_out': True}), '超时'),
])
def test_failed_or_hung_adb_probe_is_an_error(adb_executable, monkeypatch, fake_process, outcome, expected):
    monkeypatch.setattr(HARMONY, 'detect', lambda cancel=None: [])
    fake_process.handler = lambda command, **kwargs: outcome
    result = detect_devices()
    assert expected in result.android_error
    assert fake_process.calls[0][1]['timeout'] == process.PROBE_TIMEOUT


@pytest.mark.parametrize('target_key,expected_remote,expected_prefix', [
    (
        'android_qiankun',
        '/sdcard/Android/data/com.yinwang.qiankunapp/files',
        'android_qiankun_logs_',
    ),
    (
        'android_motor',
        '/sdcard/Android/data/app.huawei.motor/files',
        'android_motor_logs_',
    ),
])
def test_android_app_logs_use_one_fixed_pull_and_archive_files(
    tmp_path, adb_executable, target_key, expected_remote, expected_prefix, fake_process,
):
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        assert 'find' not in command
        target = Path(command[-1])
        (target / 'nested').mkdir(parents=True, exist_ok=True)
        (target / 'app.log').write_text('payload', encoding='utf-8')
        (target / 'nested' / 'detail.log').write_text('nested', encoding='utf-8')
        return subprocess.CompletedProcess(command, 0, '2 files pulled', '')

    fake_process.handler = run
    result = ANDROID.collect_app_log('R5CW90ABCDE', tmp_path, target_key)

    assert len(commands) == 1
    assert commands[0] == [
        adb_executable,
        '-s',
        'R5CW90ABCDE',
        'pull',
        expected_remote,
        commands[0][-1],
    ]
    assert result.command == commands[0]
    assert result.file_count == 2
    assert result.zip_path is not None
    assert result.zip_path.name.startswith(expected_prefix)
    with zipfile.ZipFile(result.zip_path) as archive:
        assert archive.namelist() == [
            f'{target_key}/app.log',
            f'{target_key}/nested/detail.log',
        ]


@pytest.mark.parametrize('target_key', ['android_qiankun', 'android_motor'])
def test_android_app_log_pull_failure_retains_return_code(tmp_path, adb_executable, target_key, fake_process):
    fake_process.handler = lambda command, **kwargs: subprocess.CompletedProcess(
        command, 1, '', 'adb: error: failed to stat remote object: No such file or directory'
    )
    result = ANDROID.collect_app_log('android-1', tmp_path, target_key)
    assert result.process.returncode == 1
    assert 'No such file or directory' in result.process.stderr
    assert result.zip_path is None


def test_android_app_log_empty_success_is_reported_as_empty(tmp_path, adb_executable, fake_process):
    fake_process.handler = lambda command, **kwargs: subprocess.CompletedProcess(command, 0, '0 files pulled', '')
    result = ANDROID.collect_app_log('android-1', tmp_path, 'android_qiankun')
    assert result.process.returncode == 0
    assert '未发现文件' in result.process.stderr
    assert result.file_count == 0
    assert result.zip_path is None


def test_unknown_android_app_log_target_is_rejected(tmp_path):
    with pytest.raises(ValueError, match='unknown Android app log target'):
        ANDROID.collect_app_log('android-1', tmp_path, 'unknown')



