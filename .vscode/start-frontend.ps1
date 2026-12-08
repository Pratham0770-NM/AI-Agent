$ErrorActionPreference = "Stop"

$workspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$launcher = Join-Path $workspaceRoot "start_bearx.ps1"
if (-not (Test-Path $launcher -PathType Leaf)) {
    throw "BearX launcher not found at '$launcher'."
}

& $launcher -Service frontend
if (-not $?) {
    exit 1
}
