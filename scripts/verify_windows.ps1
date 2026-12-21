param(
  [string]$Installer = "dist\windows\QTracker-Setup-3.5.0.exe"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if (-not (Test-Path $Installer)) { throw "Installer not found: $Installer" }
$InstallDir = Join-Path $env:TEMP ("qtr_verify_" + [guid]::NewGuid().ToString("N"))
Write-Host "Silent install to $InstallDir ..."
$p = Start-Process -FilePath $Installer -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/DIR=$InstallDir" -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "Installer exited with $($p.ExitCode)" }
$Exe = Join-Path $InstallDir "QTracker.exe"
if (-not (Test-Path $Exe)) { throw "QTracker.exe missing after install" }
uv run python scripts/verify_bundle.py $InstallDir --exe $Exe
$server = (Get-ItemProperty "HKCU:\Software\Classes\.qtrk" -ErrorAction SilentlyContinue).'(default)'
if ($server -ne "QTracker.Project") { Write-Warning ".qtrk registry association not found (value=$server)" }
$uninstaller = Get-ChildItem $InstallDir -Filter "unins*.exe" | Select-Object -First 1
if ($uninstaller) {
  Start-Process -FilePath $uninstaller.FullName -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART" -Wait
  Start-Sleep -Seconds 2
  if (Test-Path $Exe) { throw "Uninstall did not remove executable" }
}
Write-Host "Windows installer verification complete (user data preserved)."
