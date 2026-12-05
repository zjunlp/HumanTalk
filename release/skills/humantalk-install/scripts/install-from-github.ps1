param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[a-fA-F0-9]{40}$')]
    [string]$Ref,
    [ValidateSet('codex', 'claude', 'both')]
    [string]$Framework = 'claude',
    [string]$BaseModel = '',
    [string]$Adapter = '',
    [string]$Target = '',
    [switch]$ReplaceSkill,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
if (($BaseModel -and -not $Adapter) -or ($Adapter -and -not $BaseModel)) {
    throw '本地校验模式必须同时提供 BaseModel 和 Adapter。'
}
$HumanTalkStage = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $HumanTalkStage | Out-Null
$HumanTalkGhAuthenticated = $false
if (Get-Command gh -ErrorAction SilentlyContinue) {
    & gh auth status *> $null
    $HumanTalkGhAuthenticated = ($LASTEXITCODE -eq 0)
}

function Get-HumanTalkFile([string]$Name, [string]$Destination) {
    if ($HumanTalkGhAuthenticated) {
        $EncodedContent = & gh api "repos/zjunlp/HumanTalk/contents/release/dist/${Name}?ref=$Ref" --jq '.content'
        if ($LASTEXITCODE -ne 0) { throw "GitHub 文件获取失败：$Name。请检查仓库读取权限。" }
        [IO.File]::WriteAllBytes($Destination, [Convert]::FromBase64String(($EncodedContent -join '')))
    } else {
        Invoke-WebRequest -UseBasicParsing -TimeoutSec 120 -Uri "https://raw.githubusercontent.com/zjunlp/HumanTalk/$Ref/release/dist/$Name" -OutFile $Destination
    }
}

try {
    $ManifestPath = Join-Path $HumanTalkStage 'manifest.json'
    Get-HumanTalkFile 'humantalk-install.json' $ManifestPath
    $Manifest = [IO.File]::ReadAllText($ManifestPath) | ConvertFrom-Json
    $HumanTalkHash = [string]$Manifest.package_sha256
    if ($HumanTalkHash -notmatch '^[a-f0-9]{64}$' -or $Manifest.archive_file -ne 'humantalk-install.zip') {
        throw '安装程序清单无效，安装已停止。'
    }
    $ArchivePath = Join-Path $HumanTalkStage 'package.zip'
    Get-HumanTalkFile 'humantalk-install.zip' $ArchivePath
    if ((Get-FileHash $ArchivePath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $HumanTalkHash) {
        throw '安装程序 SHA-256 校验失败，安装已停止。'
    }
    $HumanTalkPackages = Join-Path $env:USERPROFILE '.humantalk-bootstrap\packages'
    $HumanTalkPackage = Join-Path $HumanTalkPackages $HumanTalkHash
    if (-not (Test-Path $HumanTalkPackage)) {
        Expand-Archive $ArchivePath (Join-Path $HumanTalkStage 'source')
        New-Item -ItemType Directory -Path $HumanTalkPackages -Force | Out-Null
        Move-Item (Join-Path $HumanTalkStage 'source') $HumanTalkPackage
    }
    $InstallerArguments = @('--framework', $Framework)
    if ($BaseModel -and $Adapter) {
        $InstallerArguments += @('--verify-local-model', '--base-model', $BaseModel, '--adapter', $Adapter)
    }
    if ($Target) { $InstallerArguments += @('--target', $Target) }
    if ($ReplaceSkill) { $InstallerArguments += '--replace-skill' }
    if ($DryRun) { $InstallerArguments += '--dry-run' }
    Write-Output 'GitHub 安装程序下载与校验通过。'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $HumanTalkPackage 'bootstrap-windows.ps1') @InstallerArguments
    if ($LASTEXITCODE -ne 0) { throw "HumanTalk 安装失败，退出码 $LASTEXITCODE" }
} finally {
    Remove-Item -LiteralPath $HumanTalkStage -Recurse -Force
}
