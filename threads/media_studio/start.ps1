param([int]$Port=8770)
$ErrorActionPreference='Stop'
$studioRoot=$PSScriptRoot
try {
    $studioHealth=Invoke-RestMethod "http://127.0.0.1:$Port/api/health" -TimeoutSec 2
    if ($studioHealth.application -eq 'mir-pottera-media-studio') { Write-Output "Студия уже работает: http://127.0.0.1:$Port/"; exit 0 }
} catch { }
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { throw 'Порт занят другим сервисом; он не изменён' }
$studioRuntime=Join-Path $studioRoot 'runtime.local.json'
if (-not (Test-Path -LiteralPath $studioRuntime)) { throw 'Сначала выполните setup.ps1 — один раз, без изменения политик Windows' }
$studioSettings=Get-Content -LiteralPath $studioRuntime -Raw | ConvertFrom-Json
Start-Process -FilePath $studioSettings.python -WindowStyle Hidden -WorkingDirectory $studioRoot -ArgumentList @('-X','utf8','studio.py','--workspace',('"'+$studioSettings.workspace+'"'),'serve','--port',"$Port")
foreach ($studioAttempt in 1..12) {
    try { $studioHealth=Invoke-RestMethod "http://127.0.0.1:$Port/api/health" -TimeoutSec 2; if ($studioHealth.application -eq 'mir-pottera-media-studio') { Write-Output "Студия запущена: http://127.0.0.1:$Port/"; exit 0 } } catch { Start-Sleep -Milliseconds 500 }
}
throw 'Студия не ответила после запуска'
