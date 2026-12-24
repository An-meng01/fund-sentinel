# 注册 Windows 每日定时任务：每天 21:20 运行 scripts\daily.bat
# 用法：powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1
# 可选参数：-At "21:20"  -Name "FundSentinel"  -Remove

param(
    [string]$At = "21:20",
    [string]$Name = "FundSentinel",
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$bat = Join-Path $root "scripts\daily.bat"

if ($Remove) {
    schtasks /Delete /TN $Name /F
    Write-Host "已删除任务 $Name"
    exit 0
}

if (-not (Test-Path $bat)) {
    throw "找不到 $bat"
}

# 用 cmd /c 调 bat；/F 覆盖同名任务
schtasks /Create /F /SC DAILY /ST $At /TN $Name /TR "cmd /c `"$bat`""
if ($LASTEXITCODE -ne 0) {
    throw "注册任务失败，可尝试以管理员身份运行 PowerShell 后重试"
}
Write-Host "已注册任务 $Name：每天 $At 运行 $bat"
Write-Host "查看：schtasks /Query /TN $Name /V /FO LIST"
Write-Host "立即测试：schtasks /Run /TN $Name"