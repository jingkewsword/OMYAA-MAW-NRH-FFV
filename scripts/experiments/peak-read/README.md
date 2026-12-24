# 波形缓存离线实验

这是在 MAW #512 之后做的独立 PyO3 原型。仅用于研究，MAW 不加载此模块，项目依赖和发行包不变。#576 已包含波峰转换和响度批量读取，后续值得比较的是频谱解包和同一次请求内复用层索引。

实验使用 CPython 3.11、PyO3 0.29.2 和本分支的 MAW 源码。合成的 QPK1 参考文件在临时目录创建。波峰、频谱、响度和标准波形结果都与 Python 参考实现比较。此版本没有真实输入入口。

## Windows 复现

在仓库根目录激活装有 MAW 依赖的 Python 3.11 环境。以下示例指定本目录下的构建目标，先用短合成样本。保持 Python 断言开启。

```powershell
$root = (Get-Location).Path
Push-Location scripts/experiments/peak-read
try {
    $env:PYO3_PYTHON = (Get-Command python).Source
    cargo build --release --locked -j 1 --target-dir target
    if ($LASTEXITCODE) { throw "Rust build failed" }
    Copy-Item -LiteralPath target/release/peak_read_lab.dll -Destination peak_read_lab.pyd
    python bench.py $root 30 2
    python checked.py $root 30 2
} finally {
    Pop-Location
}
```

`bench.py` 的两个可选数字分别为合成秒数和轮次。依次报告标准波形、频谱、高精度波峰、响度、总耗时的毫秒中位数。两项原生计算为波峰和响度，三项另含频谱。路径复用模式只适合不可变样本。

`checked.py` 对照按路径复用与按文件身份复用，包含同大小和修改时间的原子替换、截断、恢复、换源与删除。每次请求只留一个读取对象。当前实现不能保证跨层读取期间整个文件未被原地改写，不能直接并入生产。未在本次整理时重新编译或计时。
