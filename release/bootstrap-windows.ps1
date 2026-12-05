$ErrorActionPreference = "Stop"
$ReleaseDir = $PSScriptRoot
$BootstrapDir = Join-Path $env:USERPROFILE ".humantalk-bootstrap"
$UvPath = Join-Path $BootstrapDir "uv.exe"
$Version = "0.13.12"

$NativeArchitecture = $env:PROCESSOR_ARCHITEW6432
if (-not $NativeArchitecture) {
    $NativeArchitecture = $env:PROCESSOR_ARCHITECTURE
}
if ($NativeArchitecture -ne "AMD64") {
    Write-Host "当前 PyTorch 2.11.0 安装方案支持 Windows x64，Windows ARM 和 32 位系统待适配。" -ForegroundColor Red
    exit 2
}
$Target = "x86_64-pc-windows-msvc"
$Expected = "12c4aa5774d2924cbc8b9b7a6b351951f9dfc5d7f11995742ed558434114bd1d"

try {
    if (-not (Test-Path $UvPath)) {
        $TempDir = Join-Path ([System.IO.Path]::GetTempPath()) ([System.Guid]::NewGuid().ToString())
        New-Item -ItemType Directory -Path $TempDir | Out-Null
        try {
            $Archive = Join-Path $TempDir "uv.zip"
            $Url = "https://github.com/astral-sh/uv/releases/download/$Version/uv-$Target.zip"
            Invoke-WebRequest -Uri $Url -OutFile $Archive -UseBasicParsing
            $Actual = (Get-FileHash -Path $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($Actual -ne $Expected) {
                throw "安装组件校验失败。"
            }
            Expand-Archive -Path $Archive -DestinationPath (Join-Path $TempDir "expanded")
            $Executable = Get-ChildItem -Path (Join-Path $TempDir "expanded") -Filter "uv.exe" -Recurse | Select-Object -First 1
            if (-not $Executable) {
                throw "安装组件中缺少 uv.exe。"
            }
            New-Item -ItemType Directory -Path $BootstrapDir -Force | Out-Null
            Copy-Item -Path $Executable.FullName -Destination $UvPath
        } finally {
            Remove-Item -Path $TempDir -Recurse -Force
        }
    }
    & $UvPath run --no-project --python 3.12 python (Join-Path $ReleaseDir "install.py") --uv $UvPath @args
    exit $LASTEXITCODE
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 2
}
