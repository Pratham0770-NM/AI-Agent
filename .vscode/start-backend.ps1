$ErrorActionPreference = "Stop"

$workspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$backendRoot = Join-Path $workspaceRoot "backend"
$python = Join-Path $backendRoot ".venv\Scripts\python.exe"
$port = 8001
$url = "http://127.0.0.1:$port"

if (-not (Test-Path $python)) {
    throw "Backend virtual environment not found at '$python'. Create backend\.venv and install backend\requirements.txt."
}
if (-not (Test-Path (Join-Path $backendRoot ".env"))) {
    throw "Backend configuration file not found at 'backend\.env'. Create it from backend\.env.example and configure the required values."
}

$listeners = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
if ($listeners.Count -gt 0) {
    $response = $null
    try {
        $response = Invoke-RestMethod -Uri "$url/" -TimeoutSec 3
    }
    catch {
        $response = $null
    }

    if ($response -and $response.application -eq "BearX Personal AI Assistant") {
        Write-Output "Backend already available at $url"
        exit 0
    }

    $ownerId = $listeners[0].OwningProcess
    $owner = Get-Process -Id $ownerId -ErrorAction SilentlyContinue
    $ownerName = if ($owner) { $owner.ProcessName } else { "unknown process" }
    throw "Port $port is occupied by $ownerName (PID $ownerId), not the BearX backend. Stop that process or choose another port."
}

Set-Location $backendRoot
& $python -c "from app.database import engine; engine.dispose()"
if ($LASTEXITCODE -ne 0) {
    throw "Backend configuration is invalid. Ensure backend\.env DATABASE_URL contains only a valid PostgreSQL URL, without a repeated 'DATABASE_URL=' prefix."
}

Write-Output "Starting BearX backend on $url"
& $python -u -m uvicorn app.main:app --reload --host 127.0.0.1 --port $port
exit $LASTEXITCODE
