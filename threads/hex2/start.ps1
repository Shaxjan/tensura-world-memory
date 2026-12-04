$ErrorActionPreference = 'Stop'
$hexDirectory = $PSScriptRoot
try {
    $hexState = Invoke-RestMethod 'http://127.0.0.1:8765/status' -TimeoutSec 3
    if ($hexState.live_database -and $hexState.source_sha256 -eq '699924f13f812b1229930aaa20315ee37b2ff894c876e70fd4837cfe26f6efbb') {
        Write-Output 'HEX уже работает: http://127.0.0.1:8765/'
        exit 0
    }
    throw 'На порту 8765 работает другой сервис. Он не был изменён.'
} catch {
    if (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue) { throw }
}
$hexPython = (Get-Command python -ErrorAction Stop).Source
$hexDatabase = Join-Path $hexDirectory 'memory.sqlite'
if (-not (Test-Path -LiteralPath $hexDatabase)) {
    & $hexPython (Join-Path $hexDirectory 'sync.py') --restore (Join-Path $hexDirectory 'data')
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось восстановить текущую базу HEX' }
}
Start-Process -FilePath $hexPython -WindowStyle Hidden -WorkingDirectory $hexDirectory -ArgumentList @('-X','utf8','memory.py','serve','--port','8765')
foreach ($attempt in 1..10) {
    try {
        $hexState = Invoke-RestMethod 'http://127.0.0.1:8765/status' -TimeoutSec 2
        if ($hexState.live_database) { Write-Output 'HEX запущен: http://127.0.0.1:8765/'; exit 0 }
    } catch { Start-Sleep -Milliseconds 500 }
}
throw 'HEX не ответил после запуска'
