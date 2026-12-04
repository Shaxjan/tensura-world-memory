param([Parameter(Mandatory=$true)][string]$OutputDirectory)
$ErrorActionPreference='Stop'
$studioOut=[System.IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force -Path $studioOut | Out-Null
$studioVoice=New-Object -ComObject SAPI.SpVoice
$studioEnglish=$studioVoice.GetVoices() | Where-Object { $_.GetAttribute('Language') -match '409' } | Select-Object -First 1
if (-not $studioEnglish) { throw 'An English Windows SAPI voice is required only for this synthetic test fixture' }
$studioVoice.Voice=$studioEnglish
$studioPhrases=@('Welcome to our small studio.','Today we are testing clear subtitles.','The original sound must stay unchanged.')
for ($studioIndex=0;$studioIndex -lt $studioPhrases.Length;$studioIndex++) {
    $studioStream=New-Object -ComObject SAPI.SpFileStream
    $studioStream.Open((Join-Path $studioOut "phrase-$studioIndex.wav"),3,$false)
    $studioVoice.AudioOutputStream=$studioStream
    $studioVoice.Speak($studioPhrases[$studioIndex]) | Out-Null
    $studioStream.Close()
}
$studioPhrases | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $studioOut 'ground-truth-phrases.json') -Encoding utf8
Write-Output "Synthetic speech fixture created with $($studioEnglish.GetDescription())"
