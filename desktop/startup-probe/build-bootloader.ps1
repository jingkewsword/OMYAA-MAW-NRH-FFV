# Build only the bootloader used by the opt-in Windows preview.
param([Parameter(Mandatory)][string]$OutputDirectory)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$probe = $PSScriptRoot
$version = '6.16.0'
$sourceSha = '53559fe1e041a234f2b4dcc3288ea8bdd57f7cad8a6644e422c27bb407f3edef'
$work = New-Item -ItemType Directory -Force -Path $OutputDirectory
$scratch = New-Item -ItemType Directory -Path (Join-Path $work.FullName ([guid]::NewGuid().ToString('N')))
$archive = Join-Path $scratch.FullName "pyinstaller-$version.tar.gz"
curl.exe --fail --silent --show-error --location --retry 3 -o $archive 'https://files.pythonhosted.org/packages/94/94/1f62e95e4a28b64cfbb5b922ef3046f968b47170d37a1e1a029f56ac9cb4/pyinstaller-6.16.0.tar.gz'
if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $archive).Hash -ne $sourceSha) {
    throw 'PyInstaller source download or locked SHA256 verification failed.'
}
tar.exe -xf $archive -C $scratch.FullName
if ($LASTEXITCODE -ne 0) { throw 'Cannot unpack pinned PyInstaller source.' }
$source = Join-Path $scratch.FullName "pyinstaller-$version"
$patch = Join-Path $probe 'pyinstaller-winmain.patch'
git -C $source init --quiet
if ($LASTEXITCODE -ne 0) { throw 'Cannot isolate bootloader source for patching.' }
git -C $source apply --check -- $patch
if ($LASTEXITCODE -ne 0) { throw 'Bootloader patch does not match locked PyInstaller source.' }
git -C $source apply -- $patch
if ($LASTEXITCODE -ne 0) { throw 'Cannot apply bootloader patch.' }
$target = 'x86_64-pc-windows-msvc'
$targetDir = Join-Path $scratch.FullName 'rust-target'
# PyInstaller's MSVC bootloader uses the static C runtime (/MT).
$log = cargo +stable rustc --manifest-path (Join-Path $probe 'Cargo.toml') --release --locked --target $target --target-dir $targetDir -- -C target-feature=+crt-static --print native-static-libs 2>&1
$rustExit = $LASTEXITCODE
$log | ForEach-Object { Write-Host $_ }
$libs = [regex]::Match(($log -join "`n"), 'native-static-libs:\s*([^\r\n]+)')
if ($rustExit -ne 0 -or -not $libs.Success) { throw 'Rust static library or native linker inputs unavailable.' }
$lib = Join-Path $targetDir "$target/release/maw_startup_probe.lib"
$env:MAW_NATIVE_STARTUP_LIB = (Resolve-Path -LiteralPath $lib).Path
$env:MAW_NATIVE_STARTUP_LINK = $libs.Groups[1].Value.Trim()
Push-Location (Join-Path $source 'bootloader')
try {
    # Waf's platform key is x64; amd64 is its internal compiler CPU name.
    python waf configure build_releasew install_releasew --msvc_targets=x64
    if ($LASTEXITCODE -ne 0) { throw 'Patched PyInstaller bootloader build failed.' }
}
finally {
    Pop-Location
    Remove-Item Env:MAW_NATIVE_STARTUP_LIB, Env:MAW_NATIVE_STARTUP_LINK -ErrorAction SilentlyContinue
}
$built = Join-Path $source 'PyInstaller/bootloader/Windows-64bit-intel/runw.exe'
if (-not (Test-Path -LiteralPath $built -PathType Leaf)) { throw 'Patched runw.exe not built.' }
$dest = Join-Path $work.FullName 'runw.exe'
Copy-Item -LiteralPath $built -Destination $dest -Force
[ordered]@{
    pyinstaller = $version
    sourceSha256 = $sourceSha
    patchSha256 = (Get-FileHash -LiteralPath $patch).Hash
    staticlibSha256 = (Get-FileHash -LiteralPath $lib).Hash
    bootloaderSha256 = (Get-FileHash -LiteralPath $dest).Hash
} | ConvertTo-Json | Set-Content (Join-Path $work.FullName 'bootloader.json')
Remove-Item -LiteralPath $scratch.FullName -Recurse -Force
