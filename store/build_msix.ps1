# Пакет MSIX для Microsoft Store из уже собранной папки dist\ForeverTranslator (сначала ./build.ps1).
#   ./store/build_msix.ps1        → dist\ForeverTranslator.msix, без подписи: пакет подписывает сам магазин
# Нужен Windows SDK (makeappx, makepri) — на GitHub Actions он уже есть.
$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $Here
$App = Join-Path $Root "dist\ForeverTranslator"
$Layout = Join-Path $Root "build\msix"
$Out = Join-Path $Root "dist\ForeverTranslator.msix"
if (-not (Test-Path (Join-Path $App "ForeverTranslator.exe"))) { throw "сначала собери программу: ./build.ps1" }

$bin = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.*\x64\makeappx.exe" |
    Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1
if (-not $bin) { throw "не найден Windows SDK (makeappx.exe)" }
$bin = $bin.DirectoryName

$source = [IO.File]::ReadAllText((Join-Path $Root "translator\translator.py"))
$version = [regex]::Match($source, '(?m)^APP_VERSION = "(\d+\.\d+\.\d+)"').Groups[1].Value
if (-not $version) { throw "не найдена APP_VERSION в translator.py" }
$values = @{ Version = "$version.0" }  # последнее число магазин требует оставить нулём
$identity = Get-Content (Join-Path $Here "identity.json") -Raw -Encoding utf8 | ConvertFrom-Json
foreach ($name in "Name", "Publisher", "PublisherDisplayName", "DisplayName") {
    $values[$name] = [Security.SecurityElement]::Escape($identity.$name)
}

if (Test-Path $Layout) { Remove-Item -Recurse -Force $Layout }
New-Item -ItemType Directory -Force $Layout | Out-Null
Copy-Item -Recurse (Join-Path $App "*") $Layout
# настройки и журналы локального запуска в пакет попасть не должны
foreach ($name in "config.json", "install_choices.json", "translator.log", "activity.log", "activity.log.old",
                  "last_capture.png", "last_ocr.txt", "selftest.txt", ".update") {
    $path = Join-Path $Layout $name
    if (Test-Path $path) { Remove-Item -Recurse -Force $path }
}
Copy-Item -Recurse (Join-Path $Here "Assets") $Layout
$manifest = [IO.File]::ReadAllText((Join-Path $Here "AppxManifest.template.xml"))
foreach ($name in $values.Keys) { $manifest = $manifest.Replace("{{$name}}", $values[$name]) }
$manifest = $manifest -replace '(?s)<!--.*?-->\r?\n?', ''
if ($manifest.Contains("{{")) { throw "в манифесте остались незаполненные поля" }
[IO.File]::WriteAllText((Join-Path $Layout "AppxManifest.xml"), $manifest, (New-Object Text.UTF8Encoding $false))

$pri = Join-Path $Root "build\priconfig.xml"
& "$bin\makepri.exe" createconfig /cf $pri /dq ru-RU /pv 10.0.0 /o | Out-Null
if ($LASTEXITCODE -ne 0) { throw "makepri createconfig: код $LASTEXITCODE" }
& "$bin\makepri.exe" new /pr $Layout /cf $pri /mn (Join-Path $Layout "AppxManifest.xml") /of (Join-Path $Layout "resources.pri") /o | Out-Null
if ($LASTEXITCODE -ne 0) { throw "makepri new: код $LASTEXITCODE" }
& "$bin\makeappx.exe" pack /d $Layout /p $Out /o /h SHA256 | Select-Object -Last 2
if ($LASTEXITCODE -ne 0) { throw "makeappx: код $LASTEXITCODE" }
"   {0}  {1:N1} МБ  версия {2}" -f (Split-Path -Leaf $Out), ((Get-Item $Out).Length / 1MB), $values.Version
