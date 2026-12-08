$ErrorActionPreference = "Stop"

$workspaceRoot = (Resolve-Path $PSScriptRoot).Path
$hash = [System.Security.Cryptography.SHA256]::Create()
try {
    $workspaceBytes = [System.Text.Encoding]::UTF8.GetBytes($workspaceRoot.ToLowerInvariant())
    $hashText = [System.BitConverter]::ToString($hash.ComputeHash($workspaceBytes))
    $projectId = $hashText.Replace("-", "").Substring(0, 16).ToLowerInvariant()
}
finally {
    $hash.Dispose()
}

$stateDirectory = Join-Path $env:LOCALAPPDATA "BearX\processes\$projectId"
$failedToStop = $false

foreach ($name in @("frontend", "backend")) {
    $statePath = Join-Path $stateDirectory "$name.json"
    if (-not (Test-Path $statePath -PathType Leaf)) {
        Write-Output "No BearX-managed $name process is recorded; leaving any existing service untouched."
        continue
    }

    try {
        $state = Get-Content $statePath -Raw | ConvertFrom-Json
    }
    catch {
        Write-Error "Could not read the BearX $name process record at '$statePath'; no process was stopped."
        $failedToStop = $true
        continue
    }

    if ($state.WorkspaceRoot -ne $workspaceRoot -or $state.Service -ne $name) {
        Write-Error "The BearX $name process record does not match this workspace; no process was stopped."
        $failedToStop = $true
        continue
    }

    $processInfo = Get-CimInstance `
        -ClassName Win32_Process `
        -Filter "ProcessId = $([int]$state.ProcessId)" `
        -ErrorAction SilentlyContinue
    if (-not $processInfo) {
        Write-Output "The recorded BearX $name process is already stopped."
        continue
    }

    $expectedExecutable = [System.IO.Path]::GetFullPath([string]$state.Executable)
    $executableMatches = [string]::Equals(
        [string]$processInfo.ExecutablePath,
        $expectedExecutable,
        [System.StringComparison]::OrdinalIgnoreCase
    )
    $commandLineUsesRecordedLauncher = ([string]$processInfo.CommandLine).IndexOf(
        $expectedExecutable,
        [System.StringComparison]::OrdinalIgnoreCase
    ) -ge 0
    if (-not $executableMatches -and -not $commandLineUsesRecordedLauncher) {
        Write-Error "PID $($state.ProcessId) no longer matches the recorded BearX executable; leaving it untouched."
        $failedToStop = $true
        continue
    }

    if (-not ([string]$processInfo.CommandLine).Contains([string]$state.CommandLineMarker)) {
        Write-Error "PID $($state.ProcessId) no longer matches the recorded BearX command; leaving it untouched."
        $failedToStop = $true
        continue
    }

    try {
        $currentProcess = Get-Process -Id ([int]$state.ProcessId) -ErrorAction Stop
        $actualStartTime = $currentProcess.StartTime.ToUniversalTime()
        $recordedStartTime = [DateTime]::Parse(
            [string]$state.ProcessStartTimeUtc,
            [System.Globalization.CultureInfo]::InvariantCulture,
            [System.Globalization.DateTimeStyles]::RoundtripKind
        ).ToUniversalTime()
        if ([Math]::Abs(($actualStartTime - $recordedStartTime).TotalSeconds) -gt 3) {
            Write-Error "PID $($state.ProcessId) was reused by another process; leaving it untouched."
            $failedToStop = $true
            continue
        }

        Stop-Process -Id ([int]$state.ProcessId) -Force -ErrorAction Stop
        Write-Output "Stopped BearX-managed $name process (PID $($state.ProcessId))."
    }
    catch {
        Write-Error "Could not safely stop the recorded BearX $name process: $($_.Exception.Message)"
        $failedToStop = $true
    }
}

if ($failedToStop) {
    throw "Some recorded processes could not be verified or stopped. No unverified process was terminated."
}

Write-Output "BearX stop check completed. Services that were reused rather than started by BearX were left untouched."
