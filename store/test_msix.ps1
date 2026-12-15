# Проверка пакета на одноразовой машине GitHub: ставим, запускаем внутри самопроверку и первый запуск, удаляем.
# Подписывает копию временным сертификатом и добавляет его в доверенные, поэтому на обычном компьютере не запускается.
$ErrorActionPreference = "Stop"
if ($env:GITHUB_ACTIONS -ne "true") { throw "только для GitHub Actions: скрипт меняет список доверенных сертификатов" }
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Out = Join-Path $Root "dist\store-test"
New-Item -ItemType Directory -Force $Out | Out-Null
$identity = Get-Content (Join-Path $Root "store\identity.json") -Raw -Encoding utf8 | ConvertFrom-Json
$signtool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.*\x64\signtool.exe" |
    Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1

Write-Host "== Временная подпись и установка" -ForegroundColor Cyan
$cert = New-SelfSignedCertificate -Type Custom -Subject $identity.Publisher -KeyUsage DigitalSignature `
    -FriendlyName "ft-test" -CertStoreLocation Cert:\CurrentUser\My `
    -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}")
$cer = Join-Path $env:RUNNER_TEMP "ft-test.cer"
Export-Certificate -Cert $cert -FilePath $cer | Out-Null
Import-Certificate -FilePath $cer -CertStoreLocation Cert:\LocalMachine\TrustedPeople | Out-Null
$signed = Join-Path $env:RUNNER_TEMP "ForeverTranslator-test.msix"
Copy-Item (Join-Path $Root "dist\ForeverTranslator.msix") $signed -Force
& $signtool.FullName sign /fd SHA256 /sha1 $cert.Thumbprint $signed | Out-Null
if ($LASTEXITCODE -ne 0) { throw "signtool: код $LASTEXITCODE" }
Add-AppxPackage -Path $signed
$package = Get-AppxPackage -Name $identity.Name
if (-not $package) { throw "пакет не установился" }
"   $($package.PackageFullName)"
$data = Join-Path $env:LOCALAPPDATA "Packages\$($package.PackageFamilyName)\LocalState"

Add-Type @"
using System; using System.Runtime.InteropServices; using System.Text;
[ComImport, Guid("2e941141-7f97-4756-ba1d-9decde894a3d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IActivation { int ActivateApplication([MarshalAs(UnmanagedType.LPWStr)] string id,
  [MarshalAs(UnmanagedType.LPWStr)] string args, int options, out uint pid); }
[ComImport, Guid("45BA127D-10A8-46EA-8AB7-56EA9078943C")] class ActivationManager { }
public static class Launcher {
  public static uint Start(string id, string args) { uint pid;
    int hr = ((IActivation)new ActivationManager()).ActivateApplication(id, args, 2, out pid);
    if (hr != 0) Marshal.ThrowExceptionForHR(hr); return pid; }
  delegate bool Callback(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(Callback c, IntPtr l);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  public static string Windows(uint pid) { var r = new StringBuilder();
    EnumWindows((h, l) => { uint p; GetWindowThreadProcessId(h, out p); if (p == pid) {
      var t = new StringBuilder(200); var c = new StringBuilder(200); GetWindowText(h, t, 200); GetClassName(h, c, 200);
      r.AppendLine((IsWindowVisible(h) ? "видно  " : "скрыто ") + c + " | " + t); } return true; }, IntPtr.Zero);
    return r.ToString(); } }
"@
$app = "$($package.PackageFamilyName)!App"
function Save-Screen($name) {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    $area = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $image = New-Object Drawing.Bitmap $area.Width, $area.Height
    [Drawing.Graphics]::FromImage($image).CopyFromScreen($area.Location, [Drawing.Point]::Empty, $area.Size)
    $image.Save((Join-Path $Out "$name.png"))
}
$problems = @()

Write-Host "== Самопроверка внутри пакета" -ForegroundColor Cyan
$id = [Launcher]::Start($app, "--selftest")
Wait-Process -Id $id -Timeout 240 -ErrorAction SilentlyContinue
$report = Join-Path $data "selftest.txt"
if (Test-Path $report) {
    $lines = Get-Content $report -Encoding utf8
    $lines | ForEach-Object { "   $_" }
    Copy-Item $report $Out
    if (-not ($lines -match "^пакет магазина: ")) { $problems += "программа не узнала, что запущена из пакета" }
    $problems += @($lines | Where-Object { $_ -match "^(разбор чата|сильное распознавание|автозапуск пакета|окна).*ОШИБКА" })
} else { $problems += "самопроверка не записала отчёт в $data" }

Write-Host "== Первый запуск: окно согласия" -ForegroundColor Cyan
$id = [Launcher]::Start($app, "")
Start-Sleep 12
$windows = [Launcher]::Windows($id); $windows
Save-Screen "first-run"
if ($windows -notmatch "видно .*Forever Translator") { $problems += "окно согласия не появилось" }
Stop-Process -Id $id -Force -ErrorAction SilentlyContinue
$config = Get-Content (Join-Path $data "config.json") -Raw -Encoding utf8 | ConvertFrom-Json
if ($config.store_consent) { $problems += "согласие записано без нажатия кнопки" }
if ($config.anonymous_stats) { $problems += "статистика включена без согласия" }

Write-Host "== Обычный запуск после согласия" -ForegroundColor Cyan
$config | Add-Member store_consent $true -Force
[IO.File]::WriteAllText((Join-Path $data "config.json"), ($config | ConvertTo-Json -Depth 9))
$id = [Launcher]::Start($app, "")
Start-Sleep 20
[Launcher]::Windows($id)
Save-Screen "running"
if (-not (Get-Process -Id $id -ErrorAction SilentlyContinue)) { $problems += "программа закрылась сама" }
Stop-Process -Id $id -Force -ErrorAction SilentlyContinue
$log = Join-Path $data "translator.log"
if (Test-Path $log) { "   журнал ошибок:"; Get-Content $log -Encoding utf8 | ForEach-Object { "   $_" }; Copy-Item $log $Out }

Write-Host "== Удаление" -ForegroundColor Cyan
Remove-AppxPackage $package.PackageFullName
Start-Sleep 3
if (Test-Path $data) { $problems += "после удаления остались данные: $data" } else { "   данные удалены вместе с программой" }

if ($problems) { $problems | ForEach-Object { Write-Host "   ✗ $_" -ForegroundColor Red }; throw "пакет не прошёл проверку" }
Write-Host "Пакет работает" -ForegroundColor Green
