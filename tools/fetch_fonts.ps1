# Скачивает шрифты интерфейса (Onest, Unbounded, IBM Plex Sans Condensed) в gui\web\fonts, чтобы HOVA
# выглядела одинаково без интернета. Запускается один раз перед сборкой, нужен доступ к fonts.googleapis.com.
# powershell -ExecutionPolicy Bypass -File tools\fetch_fonts.ps1
$ErrorActionPreference = 'Stop'
$dir = Join-Path $PSScriptRoot '..\gui\web\fonts'
New-Item -ItemType Directory -Force $dir | Out-Null
# Современный User-Agent нужен, чтобы Google отдал woff2
$headers = @{ 'User-Agent' = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36' }
$url = 'https://fonts.googleapis.com/css2?family=Onest:wght@400;500;600;700&family=Unbounded:wght@500;600;700&family=IBM+Plex+Sans+Condensed:wght@500;700&display=swap'
$css = (Invoke-WebRequest -Uri $url -Headers $headers -UseBasicParsing).Content
$script:n = 0
$eval = [System.Text.RegularExpressions.MatchEvaluator] {
    param($m)
    $script:n++
    $name = 'font{0:D2}.woff2' -f $script:n
    Invoke-WebRequest -Uri $m.Groups[1].Value -OutFile (Join-Path $dir $name) -UseBasicParsing
    "url(/fonts/$name)"
}
$out = [regex]::Replace($css, 'url\((https://[^)]+\.woff2)\)', $eval)
Set-Content -Path (Join-Path $dir 'fonts.css') -Value $out -Encoding UTF8
Write-Host "Готово: $script:n файлов шрифтов в $dir"
