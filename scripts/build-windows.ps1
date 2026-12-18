param(
    [switch]$SkipTests,
    [switch]$NativeStartupProbe
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$SpecPath = Join-Path $RepoRoot 'scripts/packaging/MAW.spec'
$EntryPoint = Join-Path $RepoRoot 'maw_gui.py'
$ExePath = Join-Path $RepoRoot 'dist\MAW\MAW.exe'
$FaqSource = Join-Path $RepoRoot 'docs/user/FAQ-常见问题.txt'
$FaqBundlePath = Join-Path $RepoRoot 'dist\MAW\FAQ-常见问题.txt'

if (-not (Test-Path -LiteralPath $EntryPoint -PathType Leaf)) {
    throw "Missing GUI entry point: $EntryPoint. Add maw_gui.py before building MAW.exe."
}

Push-Location -LiteralPath $RepoRoot
try {
    uv sync --group build --frozen

    # bundle 是构建产物（不入库）：打包前显式构建；MAW.spec 会在缺失时 fail fast。
    if (-not (Get-Command pnpm -ErrorAction SilentlyContinue)) {
        throw "pnpm is required to build web bundles. Install Node.js (22.23.4+, 24.22.1+ or 26.12.1+) and pnpm, then re-run."
    }
    pnpm install --frozen-lockfile --ignore-scripts
    if ($LASTEXITCODE -ne 0) { throw "pnpm install failed (exit $LASTEXITCODE)." }
    pnpm run build
    if ($LASTEXITCODE -ne 0) { throw "Web bundle build failed (exit $LASTEXITCODE)." }
    # 生成托管 Runtime 的 frozen requirements txt（MAW.spec datas 条件追加打包）；
    # 主清单（local/ocr dependency-group 走 uv export，moss 走 uv pip compile）与 CPU 变体
    # （从声明源剥离 GPU 参数后原生冻结）统一由 freezer 模块执行，与
    # build-appimage.sh / release.yml / 源码模式自动补齐完全同源。
    New-Item -ItemType Directory -Path 'build' -Force | Out-Null
    uv run python -m maw.runtimes.freezer freeze --force

    if (-not $SkipTests) {
        uv run python -m unittest tests.test_packaging_contract
    }

    $originalBootloader = $null
    try {
        if ($NativeStartupProbe) {
            $probeDir = Join-Path $RepoRoot 'build/native-startup-probe'
            & (Join-Path $RepoRoot 'desktop/startup-probe/build-bootloader.ps1') -OutputDirectory $probeDir
            $pinnedBootloader = uv run --no-sync python -c "import pathlib, PyInstaller; assert PyInstaller.__version__ == '6.16.0'; print(pathlib.Path(PyInstaller.__file__).parent / 'bootloader' / 'Windows-64bit-intel' / 'runw.exe')"
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $pinnedBootloader -PathType Leaf)) {
                throw 'Locked Windows x64 PyInstaller bootloader not found.'
            }
            $backup = "$pinnedBootloader.maw-original"
            Move-Item -LiteralPath $pinnedBootloader -Destination $backup -ErrorAction Stop
            $originalBootloader = $backup
            $custom = Join-Path $probeDir 'runw.exe'
            Copy-Item -LiteralPath $custom -Destination $pinnedBootloader
            $expected = (Get-FileHash -LiteralPath $custom).Hash
            if ($expected -eq (Get-FileHash -LiteralPath $backup).Hash -or
                $expected -ne (Get-FileHash -LiteralPath $pinnedBootloader).Hash) {
                throw 'Did not install a distinct patched bootloader.'
            }
            uv run --no-sync --group build pyinstaller --noconfirm --clean $SpecPath
        } else {
            uv run --group build pyinstaller --noconfirm --clean $SpecPath
        }
        if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)." }
        if ($NativeStartupProbe) {
            $receipt = Join-Path $probeDir 'bootloader.json'
            $record = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json -AsHashtable
            $record['mawExeSha256'] = (Get-FileHash -LiteralPath $ExePath).Hash
            $record | ConvertTo-Json | Set-Content -LiteralPath $receipt
        }
    }
    finally {
        if ($originalBootloader) {
            if (Test-Path -LiteralPath $pinnedBootloader) { Remove-Item -LiteralPath $pinnedBootloader }
            Move-Item -LiteralPath $originalBootloader -Destination $pinnedBootloader
        }
    }

    if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) {
        throw "PyInstaller completed but did not create dist\MAW\MAW.exe."
    }

    # PyInstaller 6 places datas under _internal in an onedir bundle. Keep the
    # user-facing FAQ beside MAW.exe as well, so it is easy to find in the ZIP.
    Copy-Item -LiteralPath $FaqSource -Destination $FaqBundlePath -Force
    if (-not (Test-Path -LiteralPath $FaqBundlePath -PathType Leaf)) {
        throw "Build completed but did not copy FAQ-常见问题.txt beside MAW.exe."
    }

    $BootstrapDirectory = Join-Path (Split-Path -Parent $ExePath) 'bootstrap'
    New-Item -ItemType Directory -Path $BootstrapDirectory -Force | Out-Null
    $EmbedZip = Join-Path $RepoRoot 'build' 'python-3.11.9-embed-amd64.zip'
    $GetPip = Join-Path $RepoRoot 'build' 'get-pip.py'
    foreach ($Asset in @($EmbedZip, $GetPip)) {
        if (-not (Test-Path -LiteralPath $Asset -PathType Leaf)) {
            throw "Missing bootstrap asset: $Asset"
        }
        Copy-Item -LiteralPath $Asset -Destination (Join-Path $BootstrapDirectory (Split-Path -Leaf $Asset)) -Force
    }

    Write-Host "Built $ExePath"
}
finally {
    Pop-Location
}
