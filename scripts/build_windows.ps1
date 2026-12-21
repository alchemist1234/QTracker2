param(
  [switch]$Clean,
  [switch]$SkipTests
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$argsList = @("scripts/build.py", "--output-dir", "dist/windows", "--channel", "release")
if ($Clean) { $argsList += "--clean" }
if ($SkipTests) { $argsList += "--skip-tests" }
uv run python @argsList
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$Version = uv run python -c "import qtracker; print(qtracker.__version__)"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$Iss = Join-Path $Root "packaging/windows/QTracker.iss"
$Iscc = (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source
if (-not $Iscc) {
  $candidates = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe")
  $Iscc = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $Iscc) { Write-Error "Inno Setup 6 (iscc.exe) not found"; exit 1 }
& $Iscc "/DAppVersion=$Version" "/DSourceDir=$Root\dist\windows\QTracker-$Version" $Iss
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& (Join-Path $Root "scripts/verify_windows.ps1") -Installer "dist\windows\QTracker-Setup-$Version.exe"
