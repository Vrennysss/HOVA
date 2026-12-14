# Сборка HOVA: тесты -> PyInstaller (папка) -> tape_diag -> установщик Inno Setup -> SHA-256.
# Запуск: powershell -ExecutionPolicy Bypass -File build.ps1 [-SkipTests] [-SkipInstaller]
param([switch]$SkipTests, [switch]$SkipInstaller)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$ver = (Select-String -Path 'tapebk\version.py' -Pattern 'VERSION = "([^"]+)"').Matches[0].Groups[1].Value
Write-Host "HOVA $ver"

if (-not $SkipTests) {
    python -W ignore -m unittest discover -s tests
    if ($LASTEXITCODE -ne 0) { throw 'Тесты не прошли: сборка остановлена' }
}

# Шрифты для работы без интернета (один раз): tools\fetch_fonts.ps1
if (-not (Test-Path 'gui\web\fonts\fonts.css')) {
    Write-Warning 'Нет gui\web\fonts: интерфейс будет брать шрифты из интернета. Выполните tools\fetch_fonts.ps1'
}

Remove-Item -Recurse -Force dist\app, build -ErrorAction SilentlyContinue
python -m PyInstaller --noconfirm --onedir --console --uac-admin --name HOVA --paths . --hidden-import serial.tools.list_ports_windows --hidden-import webview.platforms.edgechromium --hidden-import webview.platforms.winforms --collect-all webview --collect-all clr_loader --collect-all pythonnet --icon "$PSScriptRoot\assets\hova.ico" `
    --add-data "$PSScriptRoot\gui\web;gui\web" --distpath dist\app --workpath build\work --specpath build tapecli.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller (HOVA) завершился с ошибкой' }
# то же приложение под прежним именем для скриптов и CLI
Copy-Item dist\app\HOVA\HOVA.exe dist\app\HOVA\tapebk.exe

python -m PyInstaller --noconfirm --onefile --console --uac-admin --name tape_diag --icon "$PSScriptRoot\assets\hova.ico" --distpath dist `
    --workpath build\work_diag --specpath build tape_diag.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller (tape_diag) завершился с ошибкой' }

if (-not $SkipInstaller) {
    $iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
    if (-not $iscc) {
        foreach ($p in @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe")) {
            if (Test-Path $p) { $iscc = $p; break }
        }
    }
    if (-not $iscc) { throw 'Не найден Inno Setup 6 (ISCC.exe). Установите его с jrsoftware.org или запустите с -SkipInstaller' }
    & $iscc "/DAppVersion=$ver" installer\hova.iss
    if ($LASTEXITCODE -ne 0) { throw 'Inno Setup завершился с ошибкой' }

    $setup = "dist\installer\HOVA-Setup-$ver.exe"
    $hash = (Get-FileHash $setup -Algorithm SHA256).Hash
    "$hash  HOVA-Setup-$ver.exe" | Set-Content "dist\installer\HOVA-Setup-$ver.sha256" -Encoding ASCII
    Write-Host "Готово: $setup`nSHA-256: $hash"
} else {
    Write-Host 'Готово: dist\app\HOVA\HOVA.exe (установщик пропущен)'
}
