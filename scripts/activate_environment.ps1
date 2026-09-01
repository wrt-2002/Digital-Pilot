[CmdletBinding()]
param(
    [string]$EnvironmentFile
)

$ProjectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
if (-not $EnvironmentFile) {
    $EnvironmentFile = Join-Path $ProjectRoot ".env.local"
}

if (Test-Path -LiteralPath $EnvironmentFile -PathType Leaf) {
    foreach ($Line in Get-Content -LiteralPath $EnvironmentFile -Encoding UTF8) {
        $Trimmed = $Line.Trim()
        if (-not $Trimmed -or $Trimmed.StartsWith("#") -or -not $Trimmed.Contains("=")) {
            continue
        }
        $Name, $Value = $Trimmed.Split("=", 2)
        [Environment]::SetEnvironmentVariable($Name.Trim(), $Value.Trim(), "Process")
    }
}

if (-not $env:DIGITAL_PILOT_ROOT) { $env:DIGITAL_PILOT_ROOT = $ProjectRoot }
if (-not $env:DIGITAL_PILOT_OUTPUT_ROOT) {
    $env:DIGITAL_PILOT_OUTPUT_ROOT = Join-Path $ProjectRoot "output\runs"
}
if (-not $env:DIGITAL_PILOT_REFERENCE_ROOT) {
    $env:DIGITAL_PILOT_REFERENCE_ROOT = Join-Path $ProjectRoot "references"
}
if (-not $env:XPC_HOST) { $env:XPC_HOST = "127.0.0.1" }
if (-not $env:XPC_PORT) { $env:XPC_PORT = "49009" }

$Activate = Join-Path $ProjectRoot ".venv\Scripts\Activate.ps1"
if (Test-Path -LiteralPath $Activate -PathType Leaf) {
    . $Activate
}

Write-Host "Digital Pilot environment loaded from $ProjectRoot"
