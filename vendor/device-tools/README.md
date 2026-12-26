# Embedded device tools (zero-environment fallback)

The Windows x64 onefile application includes pinned standalone `adb` and `hdc`
runtime binaries in `windows-x64/` strictly as a **last-resort fallback** for
zero-SDK Windows machines.

Unlike the metadata tools (`vendor/metadata-tools/`), device tools use a
**custom / env → host auto-detect → bundled fallback** strategy so developer
machines with Android Studio or DevEco Studio installed reuse their host SDK
version and avoid daemon/server version conflicts. When no host tool is found,
the frozen application lazily extracts `device_tools.zip` once to
`%LOCALAPPDATA%\install_new_apk_hap\device_tools\<digest>\` (falling back to the
system temp directory if `LOCALAPPDATA` / `APPDATA` is unavailable).

| Component | Version | Files | Provenance |
| --- | --- | --- | --- |
| ADB | Platform Tools `37.0.3` | `adb.exe`, `AdbWinApi.dll`, `AdbWinUsbApi.dll`, `ADB-NOTICE.txt` | Official Google [Android Platform Tools for Windows](https://dl.google.com/android/repository/platform-tools-latest-windows.zip) (`platform-tools/source.properties` `Pkg.Revision=37.0.3`) |
| HDC | Toolchains `6.1.0.31` (`Ver: 3.0.0b`, API 23 Release) | `hdc.exe`, `libusb_shared.dll`, `HDC-NOTICE.txt` | Official OpenHarmony 6.1-Release Public SDK (`ohos-sdk-windows_linux-public.tar.gz` → `windows/toolchains-windows-x64-6.1.0.31-Release.zip`) from [Huawei Cloud OpenHarmony mirror](https://repo.huaweicloud.com/openharmony/os/6.1-Release/ohos-sdk-windows_linux-public.tar.gz) |

## PE dependencies & licensing

- **ADB (`adb.exe`, `AdbWinApi.dll`, `AdbWinUsbApi.dll`)**: x64 PE binaries
  importing only Windows system libraries/UCRT and each other. Full upstream
  `NOTICE.txt` is retained byte-for-byte as `ADB-NOTICE.txt`.
- **HDC (`hdc.exe`, `libusb_shared.dll`)**: x64 PE binaries. `hdc.exe` imports
  only Windows system libraries/UCRT and `libusb_shared.dll`; `libusb_shared.dll`
  imports only `KERNEL32.dll` and UCRT.
  - `HDC-NOTICE.txt` retains the full `toolchains/NOTICE.txt` byte-for-byte.
  - `/toolchains/hdc.exe` is listed under **Apache License 2.0** (upstream
    source: [openharmony/developtools_hdc](https://github.com/openharmony/developtools_hdc)).
  - `/toolchains/libusb_shared.dll` (libusb 1.0.28) is listed under
    **GNU Lesser General Public License v2.1 (LGPL-2.1)** and is kept
    unmodified as a dynamically linked DLL alongside `hdc.exe`.

> Note: Bundling `adb`/`hdc` eliminates missing-CLI errors on zero-SDK PCs,
> but users still need appropriate Windows USB drivers (WinUSB / Huawei HDC
> driver) for attached devices.

## Integrity & notice export

`windows-x64/manifest.json` records the exact source, version, and SHA-256 of
every file in `windows-x64/`. `scripts/build_exe.py` verifies all hashes before
packing `device_tools.zip`, and `scripts/verify_exe.py` verifies the extracted
files and runs `adb version` and `hdc -v` in an isolated environment with only
`System32` on `PATH`.

Users can export readable notice copies (including `ADB-NOTICE.txt`,
`HDC-NOTICE.txt`, and `device-tools-manifest.json`) without launching the GUI:

```powershell
.\install_new_apk_hap.exe --tool-notices new-notices-directory
```
