[CmdletBinding()]
param(
    [ValidateSet("all", "frontend", "backend")]
    [string]$Service = "all"
)

$ErrorActionPreference = "Stop"

$workspaceRoot = (Resolve-Path $PSScriptRoot).Path
$backendRoot = Join-Path $workspaceRoot "backend"
$python = Join-Path $backendRoot ".venv\Scripts\python.exe"
$backendEnv = Join-Path $backendRoot ".env"
$frontendPort = 5500
$backendPort = 8001
$frontendUrl = "http://127.0.0.1:$frontendPort"
$backendUrl = "http://127.0.0.1:$backendPort"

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
$null = New-Item -ItemType Directory -Path $stateDirectory -Force

function Test-BearXFrontend {
    try {
        $response = Invoke-WebRequest `
            -Uri "$frontendUrl/index.html" `
            -UseBasicParsing `
            -TimeoutSec 3
        return ($response.StatusCode -eq 200 -and $response.Content.Contains('name="bearx-api-base-url"'))
    }
    catch {
        return $false
    }
}

function Test-BearXBackend {
    try {
        $response = Invoke-RestMethod -Uri "$backendUrl/" -TimeoutSec 3
        if ($response.application -ne "BearX Personal AI Assistant") {
            return $false
        }

        $openApi = Invoke-RestMethod -Uri "$backendUrl/openapi.json" -TimeoutSec 3
        $streamRoute = $openApi.paths.PSObject.Properties |
            Where-Object { $_.Name -eq "/chat/stream" } |
            Select-Object -First 1
        return (
            ($null -ne $streamRoute) -and
            ($streamRoute.Value.PSObject.Properties.Name -contains "post")
        )
    }
    catch {
        return $false
    }
}

function Get-PortListeners {
    param([int]$Port)

    return @(
        Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique
    )
}

function Write-ServiceState {
    param(
        [string]$Name,
        [System.Diagnostics.Process]$Process,
        [string]$CommandLineMarker,
        [string]$StandardOutput,
        [string]$StandardError
    )

    $Process.Refresh()
    $processExecutable = $Process.MainModule.FileName
    $state = [ordered]@{
        WorkspaceRoot = $workspaceRoot
        Service = $Name
        ProcessId = $Process.Id
        Executable = [System.IO.Path]::GetFullPath($processExecutable)
        ProcessStartTimeUtc = $Process.StartTime.ToUniversalTime().ToString("o")
        CommandLineMarker = $CommandLineMarker
        StandardOutput = $StandardOutput
        StandardError = $StandardError
    }
    $statePath = Join-Path $stateDirectory "$Name.json"
    [System.IO.File]::WriteAllText(
        $statePath,
        ($state | ConvertTo-Json -Depth 3),
        [System.Text.UTF8Encoding]::new($false)
    )
}

function Start-BearXService {
    param([ValidateSet("frontend", "backend")][string]$Name)

    $mutexName = "Local\BearX-$projectId-$Name"
    $mutex = [System.Threading.Mutex]::new($false, $mutexName)
    $ownsMutex = $false

    try {
        try {
            $ownsMutex = $mutex.WaitOne(45000)
        }
        catch [System.Threading.AbandonedMutexException] {
            $ownsMutex = $true
        }
        if (-not $ownsMutex) {
            throw "Timed out waiting to check the $Name service startup lock."
        }

        if (-not (Test-Path $python -PathType Leaf)) {
            throw "Backend virtual environment not found at '$python'. Install backend\requirements.txt into backend\.venv."
        }

        if ($Name -eq "frontend") {
            $port = $frontendPort
            $ready = { Test-BearXFrontend }
            $workingDirectory = $workspaceRoot
            $arguments = @("-u", "frontend_server.py")
            $commandLineMarker = "frontend_server.py"
            $readyMessage = "Frontend ready at $frontendUrl/index.html"
        }
        else {
            if (-not (Test-Path $backendEnv -PathType Leaf)) {
                throw "Backend configuration file not found at 'backend\.env'. Create it from backend\.env.example and configure it without printing secrets."
            }

            $port = $backendPort
            $ready = { Test-BearXBackend }
            $workingDirectory = $backendRoot
            $arguments = @(
                "-u", "-m", "uvicorn", "app.main:app",
                "--host", "127.0.0.1", "--port", "$backendPort",
                "--log-level", "info"
            )
            $commandLineMarker = "-m uvicorn app.main:app --host 127.0.0.1 --port $backendPort"
            $readyMessage = "Backend ready at $backendUrl"
        }

        if (& $ready) {
            Write-Output "$($Name.Substring(0, 1).ToUpperInvariant() + $Name.Substring(1)) already available; reusing $port."
            return
        }

        $listeners = @(Get-PortListeners -Port $port)
        if ($listeners.Count -gt 0) {
            $ownerId = [int]$listeners[0]
            $owner = Get-Process -Id $ownerId -ErrorAction SilentlyContinue
            $ownerName = if ($owner) { $owner.ProcessName } else { "unknown process" }
            if ($Name -eq "backend") {
                $isBearXBackend = $false
                try {
                    $root = Invoke-RestMethod -Uri "$backendUrl/" -TimeoutSec 3
                    $isBearXBackend = $root.application -eq "BearX Personal AI Assistant"
                }
                catch {
                    $isBearXBackend = $false
                }
                if ($isBearXBackend) {
                    throw "A BearX backend is listening on port $port but does not publish POST /chat/stream. No process was stopped; restart that backend, then run .\start_bearx.ps1."
                }
            }
            throw "Port $port is occupied by $ownerName (PID $ownerId), not a responding BearX $Name service."
        }

        $standardOutput = Join-Path $stateDirectory "$Name.out.log"
        $standardError = Join-Path $stateDirectory "$Name.err.log"
        $process = Start-Process `
            -FilePath $python `
            -ArgumentList ($arguments -join " ") `
            -WorkingDirectory $workingDirectory `
            -WindowStyle Hidden `
            -RedirectStandardOutput $standardOutput `
            -RedirectStandardError $standardError `
            -PassThru

        $isReady = $false
        for ($attempt = 0; $attempt -lt 60; $attempt++) {
            $process.Refresh()
            if (& $ready) {
                $isReady = $true
                break
            }
            if ($process.HasExited) {
                break
            }
            Start-Sleep -Milliseconds 500
        }

        if (-not $isReady) {
            $process.Refresh()
            if (-not $process.HasExited) {
                Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
            }
            if (& $ready) {
                Write-Output "$($Name.Substring(0, 1).ToUpperInvariant() + $Name.Substring(1)) became available during startup; reusing port $port."
                return
            }
            $exitDetail = if ($process.HasExited) {
                "The process exited with code $($process.ExitCode)."
            }
            else {
                "The readiness check timed out."
            }
            throw "$Name failed to start. $exitDetail Review the local startup log at '$standardError'. No credentials are printed."
        }

        Write-ServiceState `
            -Name $Name `
            -Process $process `
            -CommandLineMarker $commandLineMarker `
            -StandardOutput $standardOutput `
            -StandardError $standardError
        Write-Output $readyMessage
    }
    finally {
        if ($ownsMutex) {
            $mutex.ReleaseMutex()
        }
        $mutex.Dispose()
    }
}

function Test-BackendIntegration {
    $docs = Invoke-WebRequest -Uri "$backendUrl/docs" -UseBasicParsing -TimeoutSec 10
    if ($docs.StatusCode -ne 200) {
        throw "FastAPI documentation was not ready at $backendUrl/docs."
    }

    $health = Invoke-RestMethod -Uri "$backendUrl/health" -TimeoutSec 20
    if (-not $health.database_connected) {
        throw "Backend health check reports the database is unavailable."
    }
    if (-not $health.gemini_configured) {
        throw "Backend health check reports the Gemini API key/model is not configured. The key was not displayed."
    }

    $origin = "http://127.0.0.1:$frontendPort"
    try {
        $preflight = Invoke-WebRequest `
            -Uri "$backendUrl/auth/login" `
            -Method Options `
            -UseBasicParsing `
            -TimeoutSec 10 `
            -Headers @{
                Origin = $origin
                "Access-Control-Request-Method" = "POST"
                "Access-Control-Request-Headers" = "content-type"
            }
    }
    catch {
        throw "CORS preflight from $origin failed. Check CORS_ORIGINS in backend\.env."
    }
    if ($preflight.Headers["Access-Control-Allow-Origin"] -ne $origin) {
        throw "CORS did not allow the local frontend origin $origin."
    }

    $healthWithOrigin = Invoke-WebRequest `
        -Uri "$backendUrl/health" `
        -UseBasicParsing `
        -TimeoutSec 20 `
        -Headers @{ Origin = $origin }
    if ($healthWithOrigin.Headers["Access-Control-Allow-Origin"] -ne $origin) {
        throw "The frontend origin could not read the backend health endpoint."
    }

    try {
        $null = Invoke-WebRequest -Uri "$backendUrl/auth/me" -UseBasicParsing -TimeoutSec 10
        throw "Authentication check failed: /auth/me accepted a request without a session."
    }
    catch {
        if (-not $_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 401) {
            throw
        }
    }

    Write-Output "FastAPI docs: OK ($backendUrl/docs)"
    Write-Output "Database connectivity: OK (read-only health check)"
    Write-Output "Gemini configuration: present (credentials not displayed; no model request sent)"
    Write-Output "Frontend-to-backend CORS: OK ($origin)"
    Write-Output "Authentication guard: OK (unauthenticated /auth/me returns 401)"
}

function Test-FrontendResources {
    $resources = @(
        "index.html",
        "manifest.webmanifest",
        "sw.js",
        "offline.html",
        "assets/branding/bearx-icon.svg",
        "assets/branding/bearx-logo.svg",
        "assets/branding/bearx-logo-dark.svg",
        "assets/branding/bearx-logo-light.svg",
        "assets/branding/favicon.svg",
        "assets/voice-orb.png",
        "assets/icons/apple-touch-icon.png",
        "assets/icons/bearx-192.png",
        "assets/icons/bearx-512.png",
        "assets/icons/bearx-maskable-512.png"
    )
    foreach ($resource in $resources) {
        $response = Invoke-WebRequest `
            -Uri "$frontendUrl/$resource" `
            -UseBasicParsing `
            -TimeoutSec 10
        if ($response.StatusCode -ne 200) {
            throw "Frontend resource '$resource' returned HTTP $($response.StatusCode)."
        }
        if ($resource -eq "index.html" -and $response.Headers["Cache-Control"] -notmatch "\bno-store\b") {
            throw "Frontend index.html is cacheable; check the local frontend server's no-store headers."
        }
    }
    Write-Output "Frontend entry page, PWA files, and image resources: OK"
}

if ($Service -in @("all", "frontend")) {
    Start-BearXService -Name frontend
    Test-FrontendResources
}

if ($Service -in @("all", "backend")) {
    Start-BearXService -Name backend
    Test-BackendIntegration
}

Write-Output "BearX startup checks completed for service selection '$Service'."
