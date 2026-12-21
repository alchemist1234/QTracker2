$ErrorActionPreference = "Stop"
Push-Location (Join-Path $PSScriptRoot "..")
try {
    function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
        & $Exe @Arguments
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    Invoke-Checked uv @("sync", "--locked")
    Invoke-Checked uv @("run", "ruff", "check", ".")
    $env:QT_QPA_PLATFORM = "offscreen"
    Invoke-Checked uv @("run", "pytest", "-q")
}
finally {
    Pop-Location
}
