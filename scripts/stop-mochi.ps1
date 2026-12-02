# 動いている Mochi を止めるスクリプト（Windows 用）。stop-mochi.cmd から呼ばれます。
# Ctrl+C が使えないときや、どのウィンドウで動いているかわからないとき用。

$venv = Join-Path (Split-Path -Parent $PSScriptRoot) ".venv"
$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match '-m mochi' -and $_.ExecutablePath -like "$venv*" }

if (-not $procs) {
    Write-Host "動いている Mochi はありませんでした。"
} else {
    foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    Write-Host "Mochi を止めました。"
}
Start-Sleep -Seconds 2
