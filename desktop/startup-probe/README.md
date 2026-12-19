# MAW 1.x 单 EXE 启动诊断

目标是让 Windows 预览包只交付一个用户入口 `MAW.exe`。Rust 诊断静态链接到 PyInstaller 的图形启动器；用户打开 `MAW.exe` 时，Rust 以独立进程启动**同一份文件**，原有 PyInstaller 启动器读取原有归档并加载 Python。本设计保留既有打包内容、业务接口和解释器路径，不寻找另一个 MAW.exe，也不启动单独的 Python.exe。

## 启动与报错

- 无参数启动才启用 Rust 监控。带参数的 CLI（含 `--server`）及已有的 `--serve`、`--serve-alignment`、`--transcribe-*` 子命令直接进入既有 PyInstaller 入口。
- Rust 用当前可执行文件的实际路径启动工作进程，兼容 `MAW.exe` 以及独立版本的入口名称；传递一次性的本机标记目录。Python GUI 入口消费标记环境变量，后续 worker 和更新重启不会继承诊断旁路。标记目录不可用时，原进程直接继续原有启动器，不额外开进程。
- 阶段依次为 `python-entry`、`webview-starting`、`launcher-page-loaded`；主界面通过真实 Python 桥读取配置并初始化，才报告 `launcher-ready`。前端明确失败写入 `launcher-init-error`。页面加载仅代表到达该阶段，不等同于桥就绪。阶段信息描述观察到的位置，不据此认定 WebView2 有缺陷。
- 观察期内非零退出按最后阶段报原始退出码；已退出才可重试一次。Python 已接管错误提示时写入 `python-error-reported`，Rust 结束观察，避免再叠一个弹窗。Python 原有日志、提示与异常详情保持不变。
- 30 秒仍未就绪且工作进程仍运行时，在该次临时目录保留 `observation.txt`，记录未确认阶段和工作进程 PID，然后退出监控，保留工作进程。记录在系统临时目录 `maw-startup-probe-*` 下；不弹阻塞窗口、不自动杀进程或重开。30 秒仅是观察上限，晚于此时的错误由工作进程和原运行时报告。
- 前端初始化失败沿用现有状态栏错误和 Launcher 显示；用户关闭窗口的正常退出保持原语义。
- 原生 Windows 错误弹窗无需 Python、WebView2 或 GPUI。Windows 直接拦截外层 EXE 时仍由系统报告。

## 更新与版本边界

本草案以 `2.0dev` 的构建、资源、应用身份和版本读取为准，更新检查与打开下载页沿用原实现。1.x 的自动安装器与 2.0 独立安装身份分别适配，启动诊断不改变更新通道、不引入另一条安装事务。

`launcher-ready` 只允许 Rust 结束启动观察。应用仍由 Python 工作进程运行；安装替换必须等待真正的应用工作进程退出，不能等待最初的 Rust PID。慢启动结束观察同样不表示应用退出。监控不常驻、不留阻塞慢启动弹窗，避免锁住仍需更新的入口文件。

以后若窄化 `js_api`，需在受信任 Launcher 的暴露端点中保留 `report_startup_probe`。该端点只接受已知阶段，并继续执行现有页面来源检查。

## 评审构建

`pyinstaller-winmain.patch` 是 [PyInstaller 6.16.0 Windows 启动器](https://github.com/pyinstaller/pyinstaller/blob/v6.16.0/bootloader/src/main.c)的接入补丁。在隔离 Windows 预览环境构建 Rust 静态库，将补丁应用到 PyInstaller 源码，并使用补丁提供的两个环境变量构建 windowed bootloader：

```powershell
# From desktop/startup-probe, build and print the native MSVC linker libraries.
cargo rustc --release --locked --target x86_64-pc-windows-msvc -- --print native-static-libs
$env:MAW_NATIVE_STARTUP_LIB = (Resolve-Path "target/x86_64-pc-windows-msvc/release/maw_startup_probe.lib").Path
# Set MAW_NATIVE_STARTUP_LINK to the space-separated native-static-libs value printed above.
# In the patched PyInstaller source checkout's bootloader directory:
python waf configure build_releasew install_releasew --msvc_targets=x64
```

在预览用虚拟环境安装这份 PyInstaller 源码，并用原 MAW spec 打包。未设置静态库时沿用标准启动器；未接入正式 CI 或发版。最终只有原有 MAW 应用可执行文件；运行时资源仍由原打包方案管理。

## 验收

`cargo test --locked` 验证阶段判断；在 Linux 跑 `sh smoke-same-exe.sh`，用同时链接 Rust 监控和系统 CPython 的单个测试程序执行真实 Python 标记入口，测试正常就绪、改名入口、诊断目录不可用时的原启动器回退、Python 入口前退出和 CLI/worker 绕过。该夹具不代表 Windows PyInstaller 构建或实际 Launcher 已通过。Windows 预览需验证同一镜像的真实 Launcher 就绪、移走临时测试包的 Python DLL 时出现原生提示、`--server` 浏览器编辑器可保存重开、以及一条内部转写或编辑器服务命令不递归。

### MAW 1.x preview
Use scripts/build-windows.ps1 -NativeStartupProbe in an isolated Windows x64
build, then use smoke-windows.ps1 on dist/MAW/MAW.exe. Release CI does not select
this option. Keep the entire version folder; both roles use the same MAW.exe.
Slow startup leaves no blocking supervisor dialog. A future updater must wait
for the Python worker, not the supervisor, before replacing resources. This
does not enable the updater draft. If combined with #587, expose the trusted
readiness endpoint in its restricted bridge and validate that combination.
