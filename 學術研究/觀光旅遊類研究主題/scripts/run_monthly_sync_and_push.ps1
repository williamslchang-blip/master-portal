<#
.SYNOPSIS
  Monthly 7-Journal Tourism & Hospitality Sync & Master Portal Push Script
  Runs monthly_update.py, syncs updated outputs to Desktop folder, commits and pushes to GitHub.
#>
param(
    [int]$LookbackDays = 90,
    [switch]$CheckMonthEnd
)

$ErrorActionPreference = "Stop"
$RepoDir = "C:\Users\User\master-portal"
$ScriptPath = "$RepoDir\學術研究\觀光旅遊類研究主題\scripts\monthly_update.py"
$DesktopDir = "C:\Users\User\Desktop\觀光旅遊類研究主題"

$pyArgs = @($ScriptPath, "--lookback-days", "$LookbackDays", "--mode", "local-scheduled")
if ($CheckMonthEnd) { $pyArgs += "--check-month-end" }

python @pyArgs
if ($LASTEXITCODE -ne 0) { throw "monthly_update.py failed with exit code $LASTEXITCODE" }

# Sync updated deliverables to Desktop folder if it exists
if (Test-Path $DesktopDir) {
    Copy-Item "$RepoDir\學術研究\觀光旅遊類研究主題\index.html" "$DesktopDir\2025-2026_觀光餐旅研究概念分配結合圖譜.html" -Force
    Copy-Item "$RepoDir\學術研究\觀光旅遊類研究主題\七大觀光餐旅期刊論文總表_最新.xlsx" "$DesktopDir\" -Force
    Copy-Item "$RepoDir\學術研究\觀光旅遊類研究主題\圖1_2025-2026_觀光餐旅研究概念分配與跨領域結合網絡圖.png" "$DesktopDir\" -Force
    Copy-Item "$RepoDir\學術研究\觀光旅遊類研究主題\圖2_2025-2026_主研究領域×前沿概念×實證方法結合熱力矩陣.png" "$DesktopDir\" -Force
}

Set-Location $RepoDir
git add "index.html" "學術研究/觀光旅遊類研究主題/"
$pending = git diff --cached --name-only
if ($pending) {
    $dateStr = Get-Date -Format "yyyy-MM-dd"
    git commit -m "chore(research): monthly 7-journal sync ($dateStr)"
    git push origin main
    Write-Host "Successfully pushed monthly update to GitHub!" -ForegroundColor Green
} else {
    Write-Host "No repository changes to push." -ForegroundColor Yellow
}
