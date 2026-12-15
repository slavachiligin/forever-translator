# Сборка Forever Translator из исходников: тесты → папка программы → самопроверка → архив → установщик.
#   ./build.ps1        — локально (строгая самопроверка, как перед публикацией)
#   ./build.ps1 -CI    — на GitHub Actions: без встроенного OCR Windows и онлайн-переводчиков
# Публикация обновлений — только у автора (ключ подписи и доступ к серверу в репозиторий не входят).
param([switch]$CI)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Src = Join-Path $Root "translator"
$Dist = Join-Path $Root "dist"
$AppDir = Join-Path $Dist "ForeverTranslator"
$AppExe = Join-Path $AppDir "ForeverTranslator.exe"
$Version = [regex]::Match([IO.File]::ReadAllText((Join-Path $Src "translator.py")), '(?m)^APP_VERSION = "([^"]+)"').Groups[1].Value
if (-not $Version) { throw "не найдена APP_VERSION в translator.py" }
Write-Host "== Forever Translator $Version" -ForegroundColor Cyan

Push-Location $Src
try {
    Write-Host "== Тесты" -ForegroundColor Cyan
    python -m unittest test_core test_gemini
    if ($LASTEXITCODE -ne 0) { throw "тесты не прошли" }
    Write-Host "== Сборка папки программы" -ForegroundColor Cyan
    python -m PyInstaller --noconfirm --log-level WARN --distpath $Dist ForeverTranslator-dir.spec
    if ($LASTEXITCODE -ne 0) { throw "сборка не удалась" }
    python (Join-Path $Root "tools\normalize_zip.py") (Join-Path $AppDir "_internal\base_library.zip")
    if ($LASTEXITCODE -ne 0) { throw "не получилось выровнять base_library.zip" }
} finally {
    Pop-Location
}

Write-Host "== Самопроверка собранной программы" -ForegroundColor Cyan
$report = Join-Path $AppDir "selftest.txt"
Remove-Item -Force -ErrorAction SilentlyContinue $report
Start-Process -FilePath $AppExe -ArgumentList "--selftest" -WorkingDirectory $AppDir -Wait
$selftest = Get-Content $report -Encoding utf8
$selftest | ForEach-Object { "   $_" }
Remove-Item -Force $report
if ($CI) {
    # на сервере сборки нет русского OCR Windows и бывают сбои сети — проверяем то, что зависит от сборки
    $bad = $selftest | Where-Object { $_ -match "^(разбор чата|цвет ника|сильное распознавание).*ОШИБКА" }
} else {
    $bad = $selftest | Where-Object { $_ -cmatch "ОШИБКА|: НЕТ|НЕ НАЙДЕН" }
}
if ($bad) { throw "самопроверка не прошла: $bad" }
if (-not ($selftest -match "версия: $([regex]::Escape($Version))")) { throw "в собранной программе не та версия" }

Write-Host "== Архив" -ForegroundColor Cyan
$zip = Join-Path $Dist "ForeverTranslator.zip"
python (Join-Path $Root "tools\make_zip.py") $AppDir (Join-Path $Root "docs\Инструкция.txt") $zip
if ($LASTEXITCODE -ne 0) { throw "архив не собрался" }

Write-Host "== Установщик" -ForegroundColor Cyan
python (Join-Path $Root "installer\build_setup.py") $Version
if ($LASTEXITCODE -ne 0) { throw "установщик не собрался" }
Get-Item (Join-Path $Dist "ForeverTranslatorSetup.exe"), $zip | ForEach-Object {
    "   {0}  {1:N1} МБ  sha256 {2}" -f $_.Name, ($_.Length / 1MB), (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower()
}
Write-Host "Готово: сборка $Version в $Dist" -ForegroundColor Green
