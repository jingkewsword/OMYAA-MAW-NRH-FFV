# MAW 2.0 单 EXE 启动诊断

目标是让 Windows 预览包只交付一个用户入口 `MAW.exe`。Rust 诊断静态链接到 PyInstaller 的图形启动器；用户打开 `MAW.exe` 时，Rust 以独立进程启动**同一份文件**，原有 PyInstaller 启动器读取原有归档并加载 Python。本设计保留既有打包内容、业务接口和解释器路径，不寻找另一个 MAW.exe，也不启动单独的 Python.exe。

## 启动与报错

- 无参数启动才启用 Rust 监控。带参数的 CLI（含 `--server`）及已有的 `--serve`、`--serve-alignment`、`--transcribe-*` 子命令直接进入既有 PyInstaller 入口。
- Rust 给同一 EXE 的工作进程传递一次性的本机标记目录。工作进程直接进入原有启动器；Python GUI 入口消费标记环境变量，写入 `python-entry`。
- 主界面通过真实 Python 桥读取配置并初始化，才报告 `launcher-ready`。前端明确失败写入 `launcher-init-error`。不把窗口存在或演示页当成成功。
- 非零退出按最后阶段报原始退出码；已退出才可重试一次。启动慢可以继续等或结束观察，Rust 不杀工作进程。原生 Windows 弹窗无需 Python、WebView2 或 GPUI。Windows 直接拦截外层 EXE 时仍由系统报告。

## 评审构建

`pyinstaller-winmain.patch` 是 [PyInstaller 6.16.0 Windows 启动器](https://github.com/pyinstaller/pyinstaller/blob/v6.16.0/bootloader/src/main.c)的接入补丁。在隔离 Windows 预览环境构建 Rust 静态库，将补丁应用到 PyInstaller 源码，并使用补丁提供的两个环境变量构建 windowed bootloader：

```powershell
# From desktop/startup-probe, build and print the native MSVC linker libraries.
cargo rustc --release --locked --target x86_64-pc-windows-msvc -- --print native-static-libs
$env:MAW_NATIVE_STARTUP_LIB = (Resolve-Path "target/x86_64-pc-windows-msvc/release/maw_startup_probe.lib").Path
# Set MAW_NATIVE_STARTUP_LINK to the space-separated native-static-libs value printed above.
# In the patched PyInstaller source checkout's bootloader directory:
python waf all --msvc_targets=amd64
```

在预览用虚拟环境安装这份 PyInstaller 源码，并用原 MAW spec 打包。未设置静态库时沿用标准启动器；未接入正式 CI 或发版。最终只有原有 MAW 应用可执行文件；运行时资源仍由原打包方案管理。

## 验收

`cargo test --locked` 验证阶段判断；在 Linux 跑 `sh smoke-same-exe.sh`，用同时链接 Rust 监控和系统 CPython 的单个测试程序执行真实 Python 标记入口，测试正常就绪、Python 入口前退出和 CLI/worker 绕过。该夹具不代表 Windows PyInstaller 构建或实际 Launcher 已通过。Windows 预览需验证同一镜像的真实 Launcher 就绪、移走临时测试包的 Python DLL 时出现原生提示、`--server` 浏览器编辑器可保存重开、以及一条内部转写或编辑器服务命令不递归。
