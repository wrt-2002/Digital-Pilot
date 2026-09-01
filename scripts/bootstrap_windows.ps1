[CmdletBinding()]
param(
    [string]$Python = "py"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$Venv = Join-Path $ProjectRoot ".venv"
$Wheelhouse = Join-Path $ProjectRoot "wheelhouse"
$Lock = Join-Path $ProjectRoot "requirements-lock-win-py311.txt"

if (-not (Test-Path -LiteralPath $Wheelhouse -PathType Container)) {
    throw "Offline wheelhouse is missing: $Wheelhouse"
}
if (-not (Test-Path -LiteralPath $Lock -PathType Leaf)) {
    throw "Dependency lock is missing: $Lock"
}
if (-not (Test-Path -LiteralPath $Venv -PathType Container)) {
    if ($Python -eq "py") { & py -3.11 -m venv $Venv } else { & $Python -m venv $Venv }
}
$VenvPython = Join-Path $Venv "Scripts\python.exe"
$Version = & $VenvPython -c "import platform; print(platform.python_version())"
if (-not $Version.StartsWith("3.11.")) { throw "Python 3.11 x64 is required; found $Version" }
$Bits = & $VenvPython -c "import struct; print(struct.calcsize('P') * 8)"
if ($Bits -ne "64") { throw "64-bit Python is required" }

& $VenvPython -m pip install --no-index --find-links $Wheelhouse --require-hashes -r $Lock
& $VenvPython -m pip install --no-index --find-links $Wheelhouse --no-build-isolation --no-deps -e $ProjectRoot
& $VenvPython -m pip check
Write-Host "Bootstrap complete. Run: . .\scripts\activate_environment.ps1"
