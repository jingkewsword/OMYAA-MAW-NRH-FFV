# MAW 手动全量巡检

在 Actions 里打开 `test-matrix.yml`，点 **Run workflow**。在 **Use workflow from** 选择 `ci/maw-v2-inspection`，在 `ref` 输入要测的本仓库分支或提交。留空检查 `2.0dev`。默认分支和 CI 分支使用同名工作流，控制脚本取自所选工作流分支，待测源码的 SHA 见 `resolve` 的摘要。

- `scope` 默认为 `full`，跑完整检查。若 1.x 的 macOS 任务未取得机器，使用同一个待测提交，选择 `legacy-macos-arm64` 或 `legacy-macos-intel` 可仅补跑这三项。旧版测试只认 Apple Silicon 的 Homebrew 路径，指定 Intel 时该项可能跳过。任一项跳过仍会报告失败，单独补验不代表全量通过。2.0 不接受这两个补验选项。
- `scope=python` 只在 Windows 和 Ubuntu 上完整发现并执行 Python，按 ID 核对两端，没有浏览器或 macOS。旧版未登记的平台跳过仍报错。
- `scope=compare` 要求所选提交只改一个已有的 `tests/e2e/*.spec.mjs` 文件。每个平台在同一台机器上轮流运行父提交和候选的这份文件，使用单 worker、零重试，核对名称和实际结果。任一轮失败、漏跑或跳过即不能声明收益。比较仅适用于单文件、依赖完全相同的情形。其他改动请用全量。两种模式都不代表全量通过。
- 仅手动触发。不会推送代码、创建 PR、打包发布或更改日常 PR 的准入要求。
- Windows 和 Ubuntu 分别运行 Python 自动发现、根目录 Node 测试和八片 Chromium。每片用完整报告核对本片发现。汇总再核对同一系统的八片是否互斥且覆盖完整清单。每个浏览器用例只执行一次，禁用重试。
- 2.0 的私人示例单独登记。Python 严格检查只认代码中已明确登记的平台例外。两端的 ID 集合必须相同，且不能在两端同时跳过。检查 1.x 时沿用旧版的发现能力，仍按严格规则报告私人输入、旧便携版和平台跳过，结果可能与 1.x 的日常准入不同。
- 仅 1.x 增加一个 macOS 任务，检查 FFprobe 优先级、MobileAsset 字体目录和目录 ACL。全量巡检遇到依赖固定 Homebrew 路径的旧测试时使用 Apple Silicon，必要时安装 FFmpeg。已改用独立候选目录的版本默认使用 Intel，不再安装 FFmpeg。它独立报告，不抵销 Windows 和 Ubuntu 上的严格检查。若运行镜像没有相应字体目录，报告保留跳过并标记该任务未通过。2.0 不运行此任务。
- 检查范围不包括实际语音识别服务、人工体验和发行验收。只有配置了官网消费者的分片构建官网预览。
- Windows 和 Ubuntu 分片上传 `inspection-<平台>-<层>`，保留 7 天。先看 `inspection/receipt.json` 的提交和退出码。Python 读 `python.json`，Node 读 `node.xml`，浏览器读 `list.json` 和 `actual.json`。完整发现 `full.json` 在各平台第一片。安装失败或超时造成报告缺失时检查任务日志，不计为通过。1.x 补验的 `inspection-macos-legacy` 压缩包根目录含 `python.json`，三项全通过后另写 `head.txt` 供汇总核对提交。
