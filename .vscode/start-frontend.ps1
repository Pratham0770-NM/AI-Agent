$ErrorActionPreference = "Stop"

$workspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$python = Join-Path $workspaceRoot "backend\.venv\Scripts\python.exe"
$port = 5500
$url = "http://127.0.0.1:$port"

if (-not (Test-Path $python)) {
    throw "Backend virtual environment not found at '$python'. Create backend\.venv and install backend\requirements.txt."
}

$listeners = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
if ($listeners.Count -gt 0) {
    $response = $null
    try {
        $response = Invoke-WebRequest -Uri "$url/index.html" -UseBasicParsing -TimeoutSec 3
    }
    catch {
        $response = $null
    }

    if ($response -and $response.StatusCode -eq 200 -and $response.Content.Contains("BearX")) {
        Write-Output "Frontend already available at $url"
        exit 0
    }

    $ownerId = $listeners[0].OwningProcess
    $owner = Get-Process -Id $ownerId -ErrorAction SilentlyContinue
    $ownerName = if ($owner) { $owner.ProcessName } else { "unknown process" }
    throw "Port $port is occupied by $ownerName (PID $ownerId), not the BearX frontend. Stop that process or choose another port."
}

Write-Output "Starting BearX frontend on $url"
Set-Location $workspaceRoot
& $python -u -m http.server $port --bind 127.0.0.1 --directory $workspaceRoot
exit $LASTEXITCODE
