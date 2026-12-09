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
$goalStorageMode = "supabase"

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

function Test-BearXAnalyzeContract {
    param([object]$OpenApi)

    $route = $OpenApi.paths.PSObject.Properties |
        Where-Object { $_.Name -eq "/api/goal/analyze" } |
        Select-Object -First 1
    if ($null -eq $route -or $null -eq $route.Value.post) {
        return $false
    }

    $schemaReference = $route.Value.post.requestBody.content.'application/json'.schema.'$ref'
    if (-not $schemaReference) {
        return $false
    }

    $schemaName = ($schemaReference -split "/")[-1]
    $requestSchema = $OpenApi.components.schemas.$schemaName
    if ($null -eq $requestSchema -or $null -eq $requestSchema.properties) {
        return $false
    }

    $fields = @($requestSchema.properties.PSObject.Properties.Name)
    foreach ($field in @("agent", "details", "constraints", "target_deadline")) {
        if ($fields -notcontains $field) {
            return $false
        }
    }
    return $true
}

function Test-BearXBackend {
    try {
        $response = Invoke-RestMethod -Uri "$backendUrl/" -TimeoutSec 3
        if ($response.application -ne "BearX Personal AI Assistant") {
            return $false
        }

        $openApi = Invoke-RestMethod -Uri "$backendUrl/openapi.json" -TimeoutSec 3
        $requiredRoutes = @(
            @{ Path = "/chat/stream"; Method = "post" },
            @{ Path = "/api/goal/analyze"; Method = "post" },
            @{ Path = "/api/goal/approve"; Method = "post" },
            @{ Path = "/api/goal/not-approve"; Method = "post" },
            @{ Path = "/api/goal/chat"; Method = "post" },
            @{ Path = "/api/goals/{goal_id}"; Method = "delete" },
            @{ Path = "/api/goals/{goal_id}/schedule"; Method = "delete" },
            @{ Path = "/api/tasks/{task_id}"; Method = "delete" },
            @{ Path = "/api/schedule/plan"; Method = "post" },
            @{ Path = "/api/schedule/reschedule"; Method = "post" },
            @{ Path = "/api/reschedule"; Method = "post" },
            @{ Path = "/api/schedule"; Method = "get" },
            @{ Path = "/api/schedules"; Method = "get" },
            @{ Path = "/api/tasks/{task_id}/schedule"; Method = "patch" },
            @{ Path = "/api/analytics"; Method = "get" },
            @{ Path = "/api/notifications"; Method = "get" },
            @{ Path = "/api/notifications/read"; Method = "post" },
            @{ Path = "/api/notifications/{notification_id}/remind-later"; Method = "post" },
            @{ Path = "/api/notifications/{notification_id}/dismiss"; Method = "post" },
            @{ Path = "/api/goals/current"; Method = "get" },
            @{ Path = "/api/tasks"; Method = "get" },
            @{ Path = "/api/tasks/{task_id}/complete"; Method = "post" },
            @{ Path = "/api/tasks/{task_id}/verify"; Method = "post" },
            @{ Path = "/api/tasks/{task_id}/move"; Method = "patch" },
            @{ Path = "/api/goals/{goal_id}/tasks"; Method = "post" }
        )
        foreach ($route in $requiredRoutes) {
            $routeProperty = $openApi.paths.PSObject.Properties |
                Where-Object { $_.Name -eq $route.Path } |
                Select-Object -First 1
            if (
                $null -eq $routeProperty -or
                $routeProperty.Value.PSObject.Properties.Name -notcontains $route.Method
            ) {
                return $false
            }
        }
        if (-not (Test-BearXAnalyzeContract -OpenApi $openApi)) {
            return $false
        }
        return $true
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

            $storageProbe = "from dotenv import load_dotenv; import os; load_dotenv(r'$backendEnv'); url=os.getenv('SUPABASE_URL','').strip(); key=os.getenv('SUPABASE_KEY','').strip(); print('supabase' if url and key else ('local_demo' if not url and not key else 'invalid'))"
            $storageModeOutput = & $python -c $storageProbe
            if ($LASTEXITCODE -ne 0) {
                throw "Could not determine Goal Studio storage mode from backend configuration."
            }
            $goalStorageMode = ([string]($storageModeOutput | Select-Object -Last 1)).Trim()
            if ($goalStorageMode -eq "invalid") {
                throw "Set both SUPABASE_URL and SUPABASE_KEY, or leave both unset for the approved local demo mode."
            }
            if ($goalStorageMode -eq "local_demo") {
                Write-Warning "SUPABASE_URL and SUPABASE_KEY are absent. Goal Studio will use process-local demo storage; data resets when the backend restarts."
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
                $hasChatStreamRoute = $false
                $hasGoalAnalyzeContract = $false
                $missingGoalRoutes = @()
                try {
                    $root = Invoke-RestMethod -Uri "$backendUrl/" -TimeoutSec 3
                    $isBearXBackend = $root.application -eq "BearX Personal AI Assistant"
                    if ($isBearXBackend) {
                        $openApi = Invoke-RestMethod -Uri "$backendUrl/openapi.json" -TimeoutSec 3
                        $hasGoalAnalyzeContract = Test-BearXAnalyzeContract -OpenApi $openApi
                        $hasChatStreamRoute = $null -ne (
                            $openApi.paths.PSObject.Properties |
                                Where-Object { $_.Name -eq "/chat/stream" -and $_.Value.PSObject.Properties.Name -contains "post" } |
                                Select-Object -First 1
                        )
                        $goalRoutes = @(
                            @{ Path = "/api/goal/analyze"; Method = "post" },
                            @{ Path = "/api/goal/approve"; Method = "post" },
                            @{ Path = "/api/goal/not-approve"; Method = "post" },
                            @{ Path = "/api/goal/chat"; Method = "post" },
                            @{ Path = "/api/goals/{goal_id}"; Method = "delete" },
                            @{ Path = "/api/goals/{goal_id}/schedule"; Method = "delete" },
                            @{ Path = "/api/tasks/{task_id}"; Method = "delete" },
                            @{ Path = "/api/schedule/plan"; Method = "post" },
                            @{ Path = "/api/schedule/reschedule"; Method = "post" },
                            @{ Path = "/api/reschedule"; Method = "post" },
                            @{ Path = "/api/schedule"; Method = "get" },
                            @{ Path = "/api/schedules"; Method = "get" },
                            @{ Path = "/api/tasks/{task_id}/schedule"; Method = "patch" },
                            @{ Path = "/api/analytics"; Method = "get" },
                            @{ Path = "/api/notifications"; Method = "get" },
                            @{ Path = "/api/notifications/read"; Method = "post" },
                            @{ Path = "/api/notifications/{notification_id}/remind-later"; Method = "post" },
                            @{ Path = "/api/notifications/{notification_id}/dismiss"; Method = "post" },
                            @{ Path = "/api/goals/current"; Method = "get" },
                            @{ Path = "/api/tasks"; Method = "get" },
                            @{ Path = "/api/tasks/{task_id}/complete"; Method = "post" },
                            @{ Path = "/api/tasks/{task_id}/verify"; Method = "post" },
                            @{ Path = "/api/tasks/{task_id}/move"; Method = "patch" },
                            @{ Path = "/api/goals/{goal_id}/tasks"; Method = "post" }
                        )
                        foreach ($route in $goalRoutes) {
                            $routeProperty = $openApi.paths.PSObject.Properties |
                                Where-Object { $_.Name -eq $route.Path } |
                                Select-Object -First 1
                            if (
                                $null -eq $routeProperty -or
                                $routeProperty.Value.PSObject.Properties.Name -notcontains $route.Method
                            ) {
                                $missingGoalRoutes += $route.Path
                            }
                        }
                    }
                }
                catch {
                    $isBearXBackend = $false
                }
                if ($isBearXBackend) {
                    if (-not $hasChatStreamRoute) {
                        throw "A BearX backend is listening on port $port but does not publish POST /chat/stream. No process was stopped; restart that backend, then run .\start_bearx.ps1."
                    }
                    if ($missingGoalRoutes.Count -gt 0) {
                        throw "A stale BearX backend is listening on port $port and is missing Goal Studio routes: $($missingGoalRoutes -join ', '). No process was stopped; restart the backend, then run .\start_bearx.ps1."
                    }
                    if (-not $hasGoalAnalyzeContract) {
                        throw "A stale BearX backend is listening on port $port and rejects current Goal Studio fields such as target_deadline. No process was stopped; stop the old BearX backend and run .\start_bearx.ps1."
                    }
                }
            }
            throw "Port $port is occupied by $ownerName (PID $ownerId), not a responding BearX $Name service."
        }

        $standardOutput = Join-Path $stateDirectory "$Name.out.log"
        $standardError = Join-Path $stateDirectory "$Name.err.log"
        $previousGoalStorageMode = [Environment]::GetEnvironmentVariable(
            "BEARX_GOAL_STORAGE_MODE",
            "Process"
        )
        try {
            if ($Name -eq "backend") {
                [Environment]::SetEnvironmentVariable(
                    "BEARX_GOAL_STORAGE_MODE",
                    $goalStorageMode,
                    "Process"
                )
            }
            $process = Start-Process `
                -FilePath $python `
                -ArgumentList ($arguments -join " ") `
                -WorkingDirectory $workingDirectory `
                -WindowStyle Hidden `
                -RedirectStandardOutput $standardOutput `
                -RedirectStandardError $standardError `
                -PassThru
        }
        finally {
            if ($Name -eq "backend") {
                [Environment]::SetEnvironmentVariable(
                    "BEARX_GOAL_STORAGE_MODE",
                    $previousGoalStorageMode,
                    "Process"
                )
            }
        }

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
    if ($health.goal_storage_mode -ne "local_demo" -and -not $health.supabase_connected) {
        throw "Backend health check reports Supabase is unavailable."
    }
    if ($health.goal_storage_mode -eq "local_demo") {
        Write-Warning "Goal Studio is using process-local demo storage. Data will reset when the backend restarts."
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
        if ($resource -eq "index.html") {
            $cacheControl = [string]$response.Headers["Cache-Control"]
            $isFreshOnEveryRequest = (
                $cacheControl -match "\bno-store\b" -or
                $cacheControl -match "\bno-cache\b" -or
                $cacheControl -match "\bmax-age\s*=\s*0\b"
            )
            if (-not $isFreshOnEveryRequest) {
                throw "Frontend index.html may be served stale; configure no-store, no-cache, or max-age=0."
            }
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
