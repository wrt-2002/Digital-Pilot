[CmdletBinding()]
param(
    [switch]$ProbeXpc,
    [switch]$FullQuality
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
. (Join-Path $PSScriptRoot "activate_environment.ps1")
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Run scripts\bootstrap_windows.ps1 first"
}
& $Python -m pip check
$Arguments = @("-m", "digital_pilot.cli", "env-check")
if ($ProbeXpc) { $Arguments += "--probe-xpc" }
& $Python @Arguments
& $Python -m digital_pilot.cli run-shadow --source fixture --duration-s 0
if ($FullQuality) {
    & $Python -m ruff check src scripts tests
    & $Python -m mypy src scripts
    & $Python -m pytest --cov=src/digital_pilot --cov-report=term-missing
}
Write-Host "Installation verification complete; no simulator write path was invoked."
