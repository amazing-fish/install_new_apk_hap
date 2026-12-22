# 变更记录

## v1.2.2 - bugfix

加固 Windows 桌面端单实例隔离、关闭与跨线程事件推送生命周期，并补充启动分段诊断日志与 EXE PE 版本元信息（#114）。

### 修复与增强

- **Windows 单实例互斥与已有窗口唤起**：在 `backend/win_window.py` 新增 `SingleInstanceGuard`（命名 Mutex `Local\install_new_apk_hap_single_instance_v1`）与 `activate_existing_window`，重复启动时直接唤起已有窗口并退出，避免多实例争抢同一 WebView2 用户数据目录导致启动卡顿与子进程长期滞留（`INSTALLER_ALLOW_MULTIPLE=1` 时按 PID 隔离目录；CLI 诊断模式不受影响）。
- **消除关闭期与跨线程推送竞态**：自绘标题栏关闭按钮改为延迟 50 ms 投递纯 Win32 `WM_CLOSE`，`minimize` / `toggle_maximize` / `is_normal` 改为线程安全纯 Win32 实现；事件推送在 Windows 下改走非阻塞 `CoreWebView2.ExecuteScriptAsync` 并增加窗口就绪/关闭门控，关闭前退订 `SystemEvents.UserPreferenceChanged` 且在 `requirements.txt` 约束 `pywebview>=5.3,<7` 与 `pythonnet>=3.0.3,<3.2; sys_platform == "win32"`。
- **启动分段耗时自打点**：新增 `backend/startup_diag.py`，将各启动与退出阶段耗时以有界 JSONL 写入 `%LOCALAPPDATA%\install_new_apk_hap\startup.log`（写失败静默降级）。
- **EXE PE 版本元信息与校验**：`scripts/build_exe.py` 依据 `VERSION` 自动生成并嵌入 Windows `VSVersionInfo`，`scripts/verify_exe.py` 在 Windows 下校验产出 EXE 的 `VS_FIXEDFILEINFO` 文件版本号。

## v1.2.1 - bugfix

修复 Harmony HAP 安装失败但 `hdc` 返回退出码 `0` 时仍误报安装成功的问题（#111 / #112）。

### 修复

- **识别 `hdc` `[Info]... msg:` 行内失败标记**：在 `backend/platforms/base.py` 新增 `_HDC_INFO_MSG_PREFIX`（贪婪匹配绑定最后一个 `msg:`，防止路径片段伪造失败），当退出码为 `0` 且 `stdout` / `stderr` 中 `[Info]... msg:` 后的消息体命中 `INSTALL_FAILURE_MARKERS`（如 `error: failed to install bundle. code:9568423 ...` 或 `[Fail]...`）时判定为安装失败，并保留完整原始诊断行。
- **回归测试与文档同步**：在 `tests/test_install_result_logging.py` 补充匿名化路径的 `[Info]... msg:` 失败、诊断行保留以及路径包含标记但最终成功的防误报用例，同步更新 `docs/anchor.md`。

## v1.2.0 - perf / ui

合入经独立分支实机验收的启动速度优化、Win32 一体化无边框窗口与日志交互增强（#101 / #109），在保留 `v1.1.0` Android 双应用 APP 日志支持的基础上完成全面性能与桌面质感升级。

### 性能

- **单文件 EXE 懒解压与体积裁剪**：内置 `package_tools.zip` 按 manifest 摘要懒解压持久化到 `%LOCALAPPDATA%/install_new_apk_hap/package_tools/<hash>/`（缺失时回退临时目录），裁剪冗余依赖并保留 PyWebView JS 桥接脚本（`polyfill.js` / `api.js`）与 WebView2 加载器。
- **WebView2 启动与缓存优化**：启用持久化 WebView2 缓存目录（`private_mode=False`）与固定本地端口 `127.0.0.1:42001` 优先复用，并在后台线程预热 `diagnose_tools()`。
- **元数据缓存命中修复**：改用基于 manifest / 内容 SHA-256 的稳定 `tool_fingerprint`，解决单文件 EXE 每次重启临时解压路径变化导致 `metadata_cache.json` 失效的问题。

### 界面与交互

- **一体化无边框窗口**：新增 `backend/win_window.py`（Win32 `WM_NCCALCSIZE`、DWM 深浅色标题栏同步与系统圆角、自定义多尺寸应用图标 `backend/assets/app_icon.ico`），集成最小化 / 最大化还原 / 关闭、双击最大化、拖拽及边缘缩放。
- **默认尺寸与布局紧凑化**：默认窗口尺寸调整为 `860 × 860`（按主屏工作区钳位，最小 `700 × 660`）并记忆正常态宽高；安装包双卡并排与紧凑间距确保运行日志默认可见至少 4 行。
- **交互与工程增强**：收敛前端 RPC 暴露面为 23 方法 `JsApiFacade`；日志区支持向上翻阅自动暂停滚底、单条复制及内联「打开位置」按钮；`--env-check` 与 `verify_exe.py` 新增 `webview_js_ready` 校验。

## v1.1.0 - feature

基于 `v1.0.0` 稳定桌面运行时基线，为「APP 日志」新增 Android 双应用固定目录直拉打包支持，并接入 Gemini PR Review 自动代码审查工作流。

### 新增与改进

- Android APP 日志直拉打包（#105 / #107）：
  - 乾崑日志：`/sdcard/Android/data/com.yinwang.qiankunapp/files`（ZIP 前缀 `android_qiankun_logs_`）
  - 鸿蒙智行日志：`/sdcard/Android/data/app.huawei.motor/files`（ZIP 前缀 `android_motor_logs_`）
- `InstallerBridge.fetch_app_log` 按目标所属平台动态校验设备与提示语；前端「APP 日志」菜单按当前选中目标设备平台自动过滤展示对应目标（Android / Harmony）。
- 在 `backend/platforms/base.py` 提取公共 `collect_app_log_dir` / `zip_files` 逻辑，Android 与 Harmony 驱动复用同一临时目录拉取、空目录保护（不生成空 ZIP）与失败诊断保留行为。

### 工程与稳定性

- 接入标准 `Gemini PR Review` 自动代码审查工作流与仓库提示词（#104 / #106）。
- 回退此前导致单文件 EXE 桥接异常的 PR #102（#103），确保主干保持 `v1.0.0` 稳定桌面运行时，并将相关启动优化与无边框窗口改动迁至独立分支 `perf/101-startup-frameless-layout` 继续推进（#101）。

## v1.0.0 - refactor / performance

界面栈由 Tkinter / sv-ttk 迁移为 PyWebView（Windows Edge WebView2）+ React / TypeScript / Tailwind CSS；Python 后端不再依赖 Tk。安装语义、`-t` 规则、工具解析、元数据安全边界与日志流程保持不变（#96 / #97）。

### 性能

- ADB 与 HDC 设备探测并行执行；`adb devices -l` 额外解析 `model` / `product`。
- 多设备并行安装（默认 4 路，可配 1–8，可切回顺序），逐台回传 等待 / 安装中 / 成功 / 失败 / 跳过 / 中止 状态。
- 安装命令输出实时流式写入日志（`infra.process.run(on_output=...)`），仍保持超时、取消、输出上限与无控制台窗口。
- 安装包目录单趟 `os.scandir` 后台扫描；元数据优先解析当前选中包，其余并发增量回传，并按文件 + 工具指纹持久化到 `metadata_cache.json`。

### 交互

- 浅色 / 深色 / 跟随系统主题；全窗口拖放 APK / HAP 文件（定位并选中）或目录（扫描）。
- 设备平台筛选、全选、型号显示、新接入标记、双击内联重命名、复制设备码。
- APK / HAP 双卡片：应用名、版本、可复制包名、大小、修改时间、`-t` 策略；候选包可搜索切换；最近目录。
- 模态弹窗改为非阻塞 Toast，日志导出后可直接“打开位置”，UDID 可一键复制。
- 日志面板分级着色（CMD / OK / WARN / ERR / INFO）、级别过滤、关键词搜索、自动滚动开关。
- 设置面板：日志输出目录（默认仍为 Windows `D:\`，不存在时回退 `~/install_new_apk_hap_logs`）、并行安装与并发数、ADB / HDC / AAPT2 / RestoolV2 诊断。
- 快捷键：`F5` 刷新、`Ctrl+Enter` 安装、`Esc` 中止。

### 工程

- 源码目录 `src/` → `backend/`（Python）+ `frontend/`（Web）；Tk 专属测试移除，其余上游测试迁移保留并补充并发 / 流式 / 缓存 / 拖放测试。
- CI 新增前端构建作业；EXE 构建先编译前端，`verify_exe.py` 改用 `--env-check` 与 `--package-label-report` 验证内置工具。
- 诊断参数 `--theme-report` 移除（不再使用 ttk 主题），新增 `--env-check`。
- 修复 `scripts/verify_exe.py` 在 Windows 非 UTF-8 控制台（`cp1252`）输出中文 JSON 崩溃问题，并补充冻结 EXE 对 `VERSION`、`web_dist` 与 `pywebview` 运行时的校验（#98）。

## v0.10.0 - feature / refactor

分层重构（#71）：平台差异收敛到 Android / Harmony 驱动，外部命令只有一个执行入口，后台任务只有一种调度与回写方式。

### 新增与行为变化

- 界面改用 sv-ttk Sun Valley 浅色主题：安装按钮为强调色主按钮，日志区细边框，选中行浅蓝；缺少 sv-ttk 时回退原生主题（#80）。
- Windows 高 DPI 下按系统缩放清晰渲染（此前被位图拉伸发虚），初始窗口与字号随缩放放大（#80）。
- 安装、UDID、崩溃日志、APP 日志同一时刻只运行一个，均可由底部主按钮中止；中止后只记日志，不弹错误框（#82）。
- 设备检测 / UDID 15 秒、日志拉取 120 秒超时；安装不设超时但可中止（#74）。
- UDID / 崩溃日志 / APP 日志与复制设备码、保存名称统一单设备规则：只连一台且未选择时直接作用于该设备；按钮可用性同一规则（#82）。
- adb 支持 `ADB_EXECUTABLE` 与 SDK `platform-tools` 解析；adb 缺失或失败时明确报告 Android 探测失败，不再显示“未检测到设备”（#74）。
- 安装退出码为 0 但输出以明确失败标记开头（hdc `[Fail]`、adb `Failure [` 等）时判定为安装失败（#73）。
- 目录输入框回车（含小键盘回车）直接扫描输入的目录，有效目录记为最近目录；无效目录提示且不覆盖原记录（#85）。

### 修复

- 配置保存改为原子写入；配置损坏时备份为 `.bak` 并以默认配置启动，不再“双击无反应”（#72）。
- 拖动改变窗口尺寸时严重卡顿：sv-ttk 贴图加宽中段以减少平铺绘制次数（外观像素不变），并在顶层窗口尺寸变化时一次性完成布局；单步重绘约 0.5 秒降到约 0.09 秒（#84）。
- 启动时主线程忙超过约 1 秒（例如上次目录在网络盘或文件很多），设备刷新结果会丢失，按钮一直显示“刷新中…”。后台结果改为经线程安全队列回到主线程，worker 线程不再调用 Tk（#88）。
- 安装计划在安装前校验后于主线程冻结，安装期间刷新设备不会把目标误判为“设备信息未找到”（#82）。
- Android 崩溃日志命令成功但没有输出时提示“无输出”，不再提示“已写入”（#78）。

### 内部结构

- 所有外部命令统一经 `infra/process.run` 执行；adb / hdc / aapt2 / restool 路径解析集中在 `infra/tools.py`（#74、#87）。
- 平台差异收敛到 `src/platforms/` 的 Android / Harmony 驱动（#78）。
- 包元数据代码拆到 `src/metadata/`，读取边界（`guard`）与 APK / HAP 格式规则分开，解析行为不变（#87）。
- APK / HAP 包状态统一为 `PackageSlot`，下拉框按索引选择，元数据回写只改显示文本、不改选择（#89）。
- 删除死代码；README 补充配置恢复、安装失败判定与目标设备规则（#92）。

## v0.9.0 - bugfix

- 安装成功时不再把 stderr 误标为“错误输出”：退出码为 0 时 stderr 使用中性标签，非零退出码保留错误标签，原始诊断输出完整保留（#67）。
- 安装包下拉框关闭状态不再响应滚轮误切换；页面内容完整显示时保持顶部对齐、仅真实溢出才滚动；窗口拉伸时新增高度全部分配给日志区（#69）。

## v0.8.5 - docs / maintenance

- README 与当前主线同步，覆盖 APK/HAP 名称与版本解析、自动 `testOnly/-t` 策略、3 行设备区、按需滚动条和当前日志能力。
- Android 安装不再保留手工 `-t` 复选框或按文件名记忆：只有明确解析到 `testOnly=false` 时省略 `-t`，其余状态默认使用 `-t`，解析失败不会阻塞安装。
- Harmony APP 日志改为固定路径直接 `hdc file recv`：
  - 乾崑：`/data/app/el2/100/base/com.yinwang.qiankunapp.hm/haps/phone/files/qklog/`
  - Demo：`/data/app/el2/100/base/adsmobilesdk.all.huawei/haps/entry/files`
- “获取APP日志”菜单统一承载乾崑/Demo 日志；不再对 `/data/app` 执行全局 `find`。拉取后分别生成 `qiankun_logs_*.zip` / `demo_logs_*.zip`，失败保留 HDC 返回码和输出。
- APK/HAP 下拉框直接显示应用名、版本号与真实文件名，不再重复第二排摘要。
- 设备列表默认至少 3 行；页面、设备表和日志滚动条仅在真实溢出时显示。
- 文档职责收敛：README 面向使用者，`docs/anchor.md` 记录当前架构约束，`docs/ui_refactor_tracking.md` 仅保留历史归档。
- Windows EXE 构建示例改为直接读取 `VERSION`，避免文档中的版本号与仓库实际版本漂移。

对应主线改动包括 PR #58、#60、#62、#64。

## v0.8.2 - bugfix

- Windows x64 单文件 exe 内置固定版本的 AAPT2 与 RestoolV2，直接下载即可读取支持格式的 APK/HAP 名称，不依赖开发机 SDK 或启动脚本。
- 显式工具路径覆盖保持优先；默认使用 onefile 自身解包目录，不被 PATH 中旧版工具抢先。
- 构建时校验内置工具与 NOTICE 的 SHA-256，并在无 SDK 配置环境中验证最终 exe、包解析、工具哈希和许可导出。
- 增加无 GUI 的包名称诊断报告与第三方许可导出命令。
- 修复 Conda 环境下 PyInstaller 打包时 Tcl/Tk DLL 搜索问题。

## v0.8.1 - bugfix

- 正常 APK 即使包含超过 10,000 个文件，也改为按 1 MiB ZIP 目录字节预算判断，不再被固定条目数误拦。
- SDK 拒绝解析与元数据读取失败分开显示，并在后续刷新重试。
- 补充 RestoolV2 与旧版 restool 的兼容边界和回归覆盖。

## v0.8.0 - feature

- APK/HAP 下拉框开始展示真实应用名称与文件名。
- APK 使用 AAPT2，HAP 支持明确 label 字段和 restool 默认字符串资源。
- 元数据读取放入单 worker，合并重复请求、忽略过期目录结果并使用文件/工具指纹缓存。
- 保留真实文件路径作为安装身份，不因显示名称重名而混淆安装目标。

## v0.7.0 - feature

- 统一 Harmony HDC 路径解析，支持 `HDC_EXECUTABLE`、`HDC_PATH`、`DEVECO_SDK_HOME`、PATH 和 Windows 常见 DevEco SDK 目录。
- 显式配置无效时直接报错，不静默切换其他 HDC。
- HDC 探测失败与“无设备”分离；失败时保留已检测到的 Android 设备。
- Harmony 安装、UDID 与日志动作共享同一套 HDC 解析规则。

## v0.6.0 - feature

- 完成设备、安装包、日志三区的紧凑原生 UI 重构。
- 固定底部安装/中止入口，支持窄窗口、长内容滚动和键盘访问。
- 设备/包摘要、设备命名、选择状态和日志去重逻辑统一。
- 安装失败、安装异常、跳过目标和用户中止分别保留独立状态语义。

## v0.4.x - feature / bugfix（汇总）

- 增加 Android/Harmony 崩溃日志采集、Harmony UDID、设备新增高亮等能力。
- 安装线程改为使用主线程冻结的设备/包/参数快照，避免 Tk 跨线程读取和安装期间选择变化导致任务漂移。
- 安装前增加设备重新校验；刷新设备与扫描包入口联动。
- Windows EXE 构建流程逐步版本化。

## v0.3.x - feature / bugfix（汇总）

- 增加 Harmony UDID 获取和后台执行，避免慢 HDC 响应阻塞 UI。
- 增加命令返回码与输出有效性校验。

## v0.2.x - feature / bugfix（汇总）

- APK/HAP 默认选中最新候选并支持下拉选择。
- 安装支持中止；后台轮询降低空转 CPU。
- Android 设备检测过滤 `emulator-*`。

## v0.1.x - feature / bugfix（汇总）

- 完成首版 APK/HAP 安装 GUI：设备检测、包扫描、安装、设备命名和日志。
- 关键耗时操作后台线程化。
- 配置写入 Windows AppData。
- 建立 Windows EXE 自动化构建与 Release 资产流程。

> 更细的历史 PR/Issue 过程保留在 GitHub 提交、Issue 和 PR 中；本文件只维护版本级用户可见变化，不再重复记录实施流水账。
