# Windows App Certification Kit — та же автоматическая проверка, что у магазина. Отчёт → dist\store-test\wack.xml
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$kit = "${env:ProgramFiles(x86)}\Windows Kits\10\App Certification Kit\appcert.exe"
if (-not (Test-Path $kit)) { throw "нет Windows App Certification Kit" }
$package = Join-Path $env:RUNNER_TEMP "ForeverTranslator-test.msix"
$report = Join-Path $Root "dist\store-test\wack.xml"
& $kit reset | Out-Null
& $kit test -appxpackagepath $package -reportoutputpath $report | Select-Object -Last 3
if (-not (Test-Path $report)) { throw "отчёта нет" }
[xml]$xml = Get-Content $report -Encoding utf8
"   итог: $($xml.REPORT.OVERALL_RESULT)"
foreach ($test in $xml.SelectNodes("//TEST")) {
    $result = $test.RESULT.InnerText.Trim()
    if ($result -eq "PASS") { continue }
    "   $result  $($test.NAME)$(if ($test.OPTIONAL -eq 'TRUE') { ' (необязательная)' })"
    foreach ($m in @($test.SelectNodes(".//MESSAGE")) | Select-Object -First 8) { "        $($m.TEXT)" }
}
if ($xml.REPORT.OVERALL_RESULT -eq "FAIL") { throw "проверка Microsoft не пройдена" }
