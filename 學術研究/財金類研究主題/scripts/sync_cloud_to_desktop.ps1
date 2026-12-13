<#
.SYNOPSIS
  Pulls latest monthly-synced Top-5 Finance research files from GitHub
  (williamslchang-blip/master-portal) and copies them into the Desktop folder.
#>
$ErrorActionPreference = "Stop"

$RepoDir = "C:\Users\User\master-portal"
$SrcDir = "$RepoDir\學術研究\財金類研究主題"
$DesktopDir = "C:\Users\User\Desktop\財金類研究主題"
$LogDir = "$env:LOCALAPPDATA\MasterPortal"
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Force -Path $LogDir | Out-Null }
$LogFile = "$LogDir\finance_desktop_sync.log"

function Write-SyncLog([string]$Msg) {
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $LogFile -Value "[$ts] $Msg" -Encoding UTF8
}

try {
    Write-SyncLog "Starting finance cloud-to-desktop sync..."
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $pullOut = & git -C $RepoDir pull --ff-only origin main 2>&1
    $exitCode = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    $pullStr = ($pullOut | ForEach-Object { $_.ToString() }) -join " | "
    if ($exitCode -ne 0) {
        Write-SyncLog "ERROR: git pull failed (exit=$exitCode): $pullStr"
        exit $exitCode
    }
    Write-SyncLog "git pull OK: $pullStr"

    if (-not (Test-Path $DesktopDir)) {
        New-Item -ItemType Directory -Force -Path $DesktopDir | Out-Null
    }

    Copy-Item "$SrcDir\index.html" "$DesktopDir\2025-2026_五大財金期刊研究概念分配結合圖譜.html" -Force
    Copy-Item "$SrcDir\五大財金期刊論文總表_最新.xlsx" "$DesktopDir\五大財金期刊論文總表_最新.xlsx" -Force
    Copy-Item "$SrcDir\圖1_2025-2026_五大財金期刊研究概念分配與跨領域結合網絡圖.png" "$DesktopDir\圖1_2025-2026_五大財金期刊研究概念分配與跨領域結合網絡圖.png" -Force
    Copy-Item "$SrcDir\圖2_2025-2026_財金主研究領域×前沿概念×實證方法結合熱力矩陣.png" "$DesktopDir\圖2_2025-2026_財金主研究領域×前沿概念×實證方法結合熱力矩陣.png" -Force

    Write-SyncLog "Desktop sync completed successfully -> $DesktopDir"
} catch {
    Write-SyncLog "EXCEPTION: $($_.Exception.Message)"
    exit 1
}
