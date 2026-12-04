param([string]$FfmpegPath,[string]$FfprobePath,[string]$RuntimePython,[string]$WorkspacePath)
$ErrorActionPreference='Stop'
$studioRoot=[System.IO.Path]::GetFullPath($PSScriptRoot)
$studioConfig=Join-Path $studioRoot 'tools.local.json'
if (Test-Path -LiteralPath $studioConfig) {
    $studioExisting=Get-Content -LiteralPath $studioConfig -Raw | ConvertFrom-Json
    if (-not $FfmpegPath) { $FfmpegPath=$studioExisting.ffmpeg }
    if (-not $FfprobePath) { $FfprobePath=$studioExisting.ffprobe }
}
if (-not $FfmpegPath) { $studioFound=Get-Command ffmpeg -ErrorAction SilentlyContinue; if ($studioFound) { $FfmpegPath=$studioFound.Source } }
if (-not $FfprobePath) { $studioFound=Get-Command ffprobe -ErrorAction SilentlyContinue; if ($studioFound) { $FfprobePath=$studioFound.Source } }
if (-not $FfmpegPath -or -not $FfprobePath) {
    # Portable local build linked by ffmpeg.org; no PATH, registry or policy changes.
    $studioRuntime=Join-Path $studioRoot 'runtime'
    New-Item -ItemType Directory -Force -Path $studioRuntime | Out-Null
    $studioArchive=Join-Path $studioRuntime 'ffmpeg-9.0.2-essentials_build.zip'
    $studioUrl='https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.0.2-essentials_build.zip'
    $studioExpected=(Invoke-WebRequest -Uri ($studioUrl+'.sha256') -UseBasicParsing).Content
    if ($studioExpected -is [byte[]]) { $studioExpected=[System.Text.Encoding]::UTF8.GetString($studioExpected) }
    $studioChecksum=[regex]::Match([string]$studioExpected,'[a-fA-F0-9]{64}').Value
    if (-not $studioChecksum) { throw 'Не удалось прочитать SHA-256 portable FFmpeg' }
    if (-not (Test-Path -LiteralPath $studioArchive)) { Invoke-WebRequest -Uri $studioUrl -OutFile $studioArchive -UseBasicParsing }
    if ((Get-FileHash -LiteralPath $studioArchive -Algorithm SHA256).Hash -ne $studioChecksum) { throw 'SHA-256 архива FFmpeg не совпал; файл не запускается' }
    $studioExtract=Join-Path $studioRuntime 'ffmpeg-9.0.2'
    $studioResolved=[System.IO.Path]::GetFullPath($studioExtract)
    if (-not $studioResolved.StartsWith($studioRoot+[System.IO.Path]::DirectorySeparatorChar,[System.StringComparison]::OrdinalIgnoreCase)) { throw 'Некорректный путь runtime' }
    if (-not (Test-Path -LiteralPath $studioExtract)) { Expand-Archive -LiteralPath $studioArchive -DestinationPath $studioExtract }
    $FfmpegPath=(Get-ChildItem -LiteralPath $studioExtract -Recurse -Filter ffmpeg.exe | Select-Object -First 1).FullName
    $FfprobePath=(Get-ChildItem -LiteralPath $studioExtract -Recurse -Filter ffprobe.exe | Select-Object -First 1).FullName
}
foreach ($studioTool in @($FfmpegPath,$FfprobePath)) {
    if (-not (Test-Path -LiteralPath $studioTool)) { throw 'Не найден FFmpeg/FFprobe' }
    $studioVersionOutput=& $studioTool -version
    $studioToolExit=$LASTEXITCODE
    $studioVersionOutput | Select-Object -First 1
    if ($studioToolExit -ne 0) { throw 'Инструмент не запускается' }
}
if (-not $RuntimePython) {
    $studioVenv=Join-Path $studioRoot '.venv'
    if (-not (Test-Path -LiteralPath (Join-Path $studioVenv 'Scripts\python.exe'))) {
        & python -m venv $studioVenv
        if ($LASTEXITCODE -ne 0) { throw 'Нужен установленный Python 3.11+' }
    }
    $RuntimePython=Join-Path $studioVenv 'Scripts\python.exe'
}
$studioRequirements=Join-Path $studioRoot 'requirements-windows-tested.lock'
if (-not (Test-Path -LiteralPath $studioRequirements)) { $studioRequirements=Join-Path $studioRoot 'requirements.txt' }
& $RuntimePython -m pip install -r $studioRequirements
if ($LASTEXITCODE -ne 0) { throw 'Не удалось установить локальный ASR' }
if (-not $WorkspacePath) { $WorkspacePath=Join-Path $studioRoot 'workspace' }
@{ffmpeg=[System.IO.Path]::GetFullPath($FfmpegPath);ffprobe=[System.IO.Path]::GetFullPath($FfprobePath)} | ConvertTo-Json | Set-Content -LiteralPath $studioConfig -Encoding utf8
@{python=[System.IO.Path]::GetFullPath($RuntimePython);workspace=[System.IO.Path]::GetFullPath($WorkspacePath)} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $studioRoot 'runtime.local.json') -Encoding utf8
Write-Output 'Настройка завершена. Запуск: .\start.ps1 . Веса ASR скачиваются при первом распознавании.'
