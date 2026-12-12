<#
.SYNOPSIS
    Unified startup manager for EGX Intelligence project.

.DESCRIPTION
    Starts, stops, checks status, or restarts PostgreSQL, FastAPI Backend,
    and Flutter Web services with proper ordering and health checks.

    The Flutter frontend is served as a prebuilt release bundle in Release
    mode (default): the launcher builds it once with `flutter build web`, then
    serves it with a small static server and only opens the browser after a
    headless probe confirms the app painted its first frame. This avoids the
    blank white page caused by `flutter run -d web-server` accepting the first
    HTTP request while the Dart code is still compiling.

    DevServer mode keeps the legacy behaviour (`flutter run -d web-server`)
    for interactive troubleshooting; VS Code F5 still uses `flutter run`
    directly and supports hot reload as before.

    Only manages processes it starts (tracks via PID files in .startup_manager\).
    Does NOT modify .env, PostgreSQL config, run migrations, or touch database data.
    Does NOT delete postmaster.pid automatically.

.PARAMETER Action
    Start, Stop, StopApps, Status, Restart, Monitor, or BuildFrontend (default: Start)

.PARAMETER FlutterMode
    Release (default): prebuilt static bundle, no compile on first request.
    DevServer: legacy `flutter run -d web-server` (compiles on demand).

.PARAMETER RebuildFrontend
    Force `flutter build web --release` even when the cached bundle is current.

.PARAMETER SkipReadinessProbe
    Open the browser after HTTP asset checks without the headless first-paint probe.

.PARAMETER NoBrowser
    Do not open the browser automatically (useful for scripted tests).

.EXAMPLE
    .\start_project.ps1
    .\start_project.ps1 -Action Start
    .\start_project.ps1 -Action Stop
    .\start_project.ps1 -Action Status
    .\start_project.ps1 -Action Restart
    .\start_project.ps1 -Action BuildFrontend
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory=$false)]
    [ValidateSet("Start", "Stop", "StopApps", "Status", "Restart", "Monitor", "BuildFrontend")]
    [string]$Action = "Start",

    [ValidateSet("Release", "DevServer")]
    [string]$FlutterMode = "Release",

    [switch]$RebuildFrontend,
    [switch]$SkipReadinessProbe,
    [switch]$NoBrowser
)

# ============================================================================
# CONFIGURATION
# ============================================================================
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$BackendDir = Join-Path $ScriptDir "backend"
$FrontendDir = Join-Path $ScriptDir "frontend"
$ManagerDir = Join-Path $ScriptDir ".startup_manager"
$PidDir = Join-Path $ManagerDir "pids"
$LogDir = Join-Path $ManagerDir "logs"

# PostgreSQL
$PgBinDir = "C:\Users\Administrator\.qoder\tools\pgsql\bin"
$PgCtl = Join-Path $PgBinDir "pg_ctl.exe"
$PgData = "C:\Users\Administrator\.qoder\tools\pgdata"
$PgHost = "127.0.0.1"
$PgPort = 5433
$PgDb = "egx"
$PgUser = "postgres"

# Backend
$BackendPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$BackendHost = "127.0.0.1"
$BackendPort = 8000
$HealthUrl = "http://${BackendHost}:${BackendPort}/api/health"

# Flutter
$FlutterHost = "127.0.0.1"
$FlutterPort = 8080
$ApiBase = "http://${BackendHost}:${BackendPort}/api"
$BrowserUrl = "http://localhost:8080"

# Flutter frontend (release bundle + static server + readiness probe)
$FrontendBuildDir     = Join-Path $FrontendDir "build\web"
$FrontendServerScript = Join-Path $ScriptDir "tools\serve_frontend.py"
$FrontendBuildStamp   = Join-Path $ManagerDir "flutter_build.stamp"
$FrontendModeFile     = Join-Path $ManagerDir "flutter_mode"
$ReadinessProbeScript = Join-Path $ScriptDir "probe_app_ready.ps1"
$ReadinessTimeoutSec  = 60

# Auto-recovery supervisor (launcher-owned backend/frontend only)
$MonitorStopFlag   = Join-Path $ManagerDir "monitor.stop"
$MonitorIntervalSec = 3
$MonitorMaxAttempts = 3
$MonitorCooldownSec = 30
$MonitorStableSec   = 60

# Set when this run actually launched the service (used for browser auto-open)
$script:FlutterStartedThisRun = $false
$script:BackendStartedThisRun = $false

# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

function Write-StatusLine {
    param([string]$Service, [string]$State, [string]$Detail = "")
    $stateColor = switch ($State) {
        "RUNNING" { "Green" }
        "STOPPED" { "Gray" }
        "FAILED"  { "Red" }
        "EXTERNAL" { "Cyan" }
        default   { "White" }
    }
    Write-Host ("{0,-22} : " -f $Service) -NoNewline -ForegroundColor $stateColor
    Write-Host ("{0}" -f $State) -ForegroundColor $stateColor
    if ($Detail) {
        Write-Host ("{0,-22}   {1}" -f "", $Detail) -ForegroundColor "DarkGray"
    }
}

function Test-PortOpen {
    param([string]$TargetHost, [int]$Port)
    try {
        $socket = New-Object System.Net.Sockets.TcpClient
        $result = $socket.BeginConnect($TargetHost, $Port, $null, $null)
        $success = $result.AsyncWaitHandle.WaitOne(1500, $false)
        if ($success) { $socket.EndConnect($result) }
        $socket.Close()
        return $success
    } catch {
        return $false
    }
}

function Get-PortOwnerPid {
    param([int]$Port)
    try {
        $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop | Select-Object -First 1
        if ($conn) { return [int]$conn.OwningProcess }
    } catch { }
    return $null
}

function Test-BackendHealth {
    try {
        $response = Invoke-WebRequest -Uri $HealthUrl -TimeoutSec 3 -UseBasicParsing -ErrorAction SilentlyContinue
        return ($response -and $response.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Test-FlutterServing {
    try {
        $response = Invoke-WebRequest -Uri "http://${FlutterHost}:${FlutterPort}/" -TimeoutSec 3 -UseBasicParsing -ErrorAction SilentlyContinue
        if (-not $response -or $response.StatusCode -ne 200) { return $false }
        # A real Flutter Web index references flutter_bootstrap.js; an unrelated
        # process returning 200 HTML must not be mistaken for our frontend.
        return ($response.Content -match "flutter_bootstrap\.js|<base href")
    } catch {
        return $false
    }
}

function Test-FlutterAsset {
    param([string]$Path, [int64]$MinBytes = 1)
    try {
        $response = Invoke-WebRequest -Uri ("http://{0}:{1}{2}" -f $FlutterHost, $FlutterPort, $Path) `
            -Method Head -TimeoutSec 10 -UseBasicParsing -ErrorAction Stop
        if ($response.StatusCode -ne 200) { return $false }
        $length = 0
        try { $length = [int64]$response.Headers["Content-Length"] } catch { }
        if (-not $length -or $length -le 0) { $length = [int64]$response.RawContentLength }
        return ($length -ge $MinBytes)
    } catch {
        return $false
    }
}

function Test-FlutterReleaseAssets {
    # index.html alone proves nothing: a dev server answers it before anything
    # is compiled. A release bundle therefore also has to serve the real app
    # script (megabytes) and the locally bundled CanvasKit engine.
    if (-not (Test-FlutterServing)) { return $false }
    if (-not (Test-FlutterAsset "/flutter_bootstrap.js" 1000)) { return $false }
    if (-not (Test-FlutterAsset "/main.dart.js" 500000)) { return $false }
    if (-not (Test-FlutterAsset "/canvaskit/canvaskit.wasm" 1000000)) { return $false }
    return $true
}

function Get-EffectiveFlutterMode {
    if ($FlutterMode -ne "Release") { return $FlutterMode }
    # The supervisor is started as `-Action Monitor` and inherits the mode from
    # the file the main launcher wrote, so recovery never switches modes.
    if ($Action -eq "Monitor" -and (Test-Path $FrontendModeFile)) {
        $saved = (Get-Content $FrontendModeFile -Raw -ErrorAction SilentlyContinue)
        if ($saved) {
            $saved = $saved.Trim()
            if ($saved -in @("Release", "DevServer")) { return $saved }
        }
    }
    return $FlutterMode
}

function Test-FlutterHealthy {
    if ((Get-EffectiveFlutterMode) -eq "Release") { return (Test-FlutterReleaseAssets) }
    return (Test-FlutterServing)
}

function Test-AllServicesHealthy {
    if (-not (Test-PortOpen $PgHost $PgPort)) { return $false }
    if (-not (Test-BackendHealth)) { return $false }
    if (-not (Test-FlutterHealthy)) { return $false }
    return $true
}

function Get-ManagedPid {
    param([string]$ServiceName)
    $pidFile = Join-Path $PidDir "$ServiceName.pid"
    if (-not (Test-Path $pidFile)) { return $null }
    $content = Get-Content $pidFile -ErrorAction SilentlyContinue
    if (-not $content) {
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
        return $null
    }
    # Format: "PID StartTimeTicks"
    $parts = $content -split '\s+'
    if ($parts.Length -lt 2) {
        # Legacy format: just PID
        $storedPid = [int]$parts[0]
        $storedStartTime = $null
    } else {
        $storedPid = [int]$parts[0]
        $storedStartTime = [int64]$parts[1]
    }
    try {
        $proc = Get-Process -Id $storedPid -ErrorAction SilentlyContinue
        if (-not $proc) {
            Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
            return $null
        }
        # Verify StartTime matches to prevent PID reuse
        if ($storedStartTime -and $proc.StartTime.Ticks -ne $storedStartTime) {
            Write-Log $serviceName "WARNING: PID $storedPid was reused (StartTime mismatch). Ignoring stale PID file."
            Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
            return $null
        }
        return @{ Pid = $storedPid; StartTime = $proc.StartTime.Ticks; ProcessName = $proc.ProcessName }
    } catch {
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
        return $null
    }
}

function Save-PidFile {
    param([string]$ServiceName, [int]$ProcessId, [int64]$StartTimeTicks = 0)
    if (-not (Test-Path $PidDir)) { New-Item -ItemType Directory -Path $PidDir -Force | Out-Null }
    if ($StartTimeTicks -gt 0) {
        Set-Content -Path (Join-Path $PidDir "$ServiceName.pid") -Value "$ProcessId $StartTimeTicks" -Force -ErrorAction SilentlyContinue
    } else {
        Set-Content -Path (Join-Path $PidDir "$ServiceName.pid") -Value "$ProcessId" -Force -ErrorAction SilentlyContinue
    }
}

function Remove-PidFile {
    param([string]$ServiceName)
    $pidFile = Join-Path $PidDir "$ServiceName.pid"
    if (Test-Path $pidFile) {
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
    }
}

function Get-ProcessTree {
    param([int]$RootPid, [int]$Depth = 0)
    $result = @()
    try {
        $proc = Get-Process -Id $RootPid -ErrorAction SilentlyContinue
        if (-not $proc) { return $result }
        $result += @{ Pid = $RootPid; Depth = $Depth; ProcessName = $proc.ProcessName; StartTime = $proc.StartTime.Ticks; CommandLine = "" }
        # Try to get command line via WMI
        try {
            $wmiProc = Get-CimInstance Win32_Process -Filter "ProcessId = $RootPid" -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($wmiProc) {
                $result[-1].CommandLine = $wmiProc.CommandLine
            }
        } catch {
            # WMI may not be available
        }
        # Get children recursively
        $children = Get-CimInstance Win32_Process -Filter "ParentProcessId = $RootPid" -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty ProcessId
        foreach ($childPid in $children) {
            $result += Get-ProcessTree -RootPid $childPid -Depth ($Depth + 1)
        }
    } catch {
        # Process may have exited
    }
    return $result
}

function Stop-ProcessTree {
    param([int]$RootPid, [string]$ServiceName)
    $tree = Get-ProcessTree -RootPid $RootPid
    if ($tree.Count -eq 0) {
        Write-Log $ServiceName "No process tree found for PID $RootPid"
        return $false
    }
    # Sort by Depth descending (children first, then parents)
    $sorted = $tree | Sort-Object -Property Depth -Descending
    $allStopped = $true
    foreach ($entry in $sorted) {
        $entryPid = $entry.Pid
        $depth = $entry.Depth
        $pname = $entry.ProcessName
        $stime = $entry.StartTime
        $cmdline = $entry.CommandLine
        # Verify process still exists
        try {
            $curProc = Get-Process -Id $entryPid -ErrorAction Stop
            # Verify StartTime matches (PID reuse prevention)
            if ($curProc.StartTime.Ticks -ne $stime) {
                Write-Log $ServiceName "SKIP: PID $entryPid (depth $depth) StartTime mismatch - possible PID reuse. Leaving running."
                continue
            }
            # Verify this is a process we started (not a system process)
            if ($depth -eq 0) {
                # Root process must match expected service
                if ($ServiceName -eq "backend" -and $pname -ne "python") {
                    Write-Log $ServiceName "SKIP: Root PID $entryPid is not python ($pname). Not a backend process."
                    continue
                }
                if ($ServiceName -eq "flutter" -and $pname -notin @("flutter", "dart", "dartvm", "dartaotruntime")) {
                    # Release frontend runs as a small Python static server.
                    $isStaticServer = ($pname -match "^python") -and ($cmdline -match "serve_frontend\.py")
                    if (-not $isStaticServer) {
                        Write-Log $ServiceName "SKIP: Root PID $entryPid is not a Flutter process or frontend static server ($pname)."
                        continue
                    }
                }
                if ($ServiceName -eq "postgres" -and $pname -ne "postgres") {
                    Write-Log $ServiceName "SKIP: Root PID $entryPid is not postgres ($pname)."
                    continue
                }
            }
            Write-Log $ServiceName "Stopping PID $entryPid (depth $depth, $pname)..."
            Stop-Process -Id $entryPid -Force -ErrorAction Stop
        } catch {
            Write-Log $ServiceName "WARNING: Could not stop PID $entryPid (depth $depth): $($_.Exception.Message)"
            $allStopped = $false
        }
    }
    return $allStopped
}

function Read-ApiTokenFromEnv {
    param([string]$EnvFile)
    if (-not (Test-Path $EnvFile)) { return $null }
    $content = Get-Content $EnvFile -ErrorAction SilentlyContinue
    foreach ($line in $content) {
        if ($line -match "^API_AUTH_TOKEN=(.+)$") {
            $token = $Matches[1].Trim('"').Trim("'")
            if ($token) { return $token }
        }
    }
    return $null
}

# ----------------------------------------------------------------------------
# Flutter release build helpers
# ----------------------------------------------------------------------------

function Get-Sha256Hex {
    param([string]$Text)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
        return ([System.BitConverter]::ToString($sha.ComputeHash($bytes)) -replace "-", "")
    } finally {
        $sha.Dispose()
    }
}

function Get-FrontendSignature {
    param([string]$ApiBaseValue, [string]$Token)
    # Store only a hash of the token so the stamp file never contains the secret.
    $tokenHash = if ($Token) { Get-Sha256Hex $Token } else { "no-token" }
    return (Get-Sha256Hex ("{0}|{1}" -f $ApiBaseValue, $tokenHash))
}

function Get-FrontendSourceLatestWriteUtc {
    $latest = [datetime]::MinValue
    $files = @()
    foreach ($dir in @((Join-Path $FrontendDir "lib"), (Join-Path $FrontendDir "web"))) {
        if (Test-Path $dir) {
            $files += @(Get-ChildItem -Path $dir -Recurse -File -ErrorAction SilentlyContinue)
        }
    }
    foreach ($name in @("pubspec.yaml", "pubspec.lock", "analysis_options.yaml")) {
        $path = Join-Path $FrontendDir $name
        if (Test-Path $path) { $files += @(Get-Item $path) }
    }
    foreach ($file in $files) {
        if ($file.LastWriteTimeUtc -gt $latest) { $latest = $file.LastWriteTimeUtc }
    }
    return $latest
}

function Test-FrontendBuildCurrent {
    param([string]$Signature)
    $bundle = Join-Path $FrontendBuildDir "main.dart.js"
    if (-not (Test-Path $bundle)) { return $false }
    if (-not (Test-Path $FrontendBuildStamp)) { return $false }

    $stampLines = @(Get-Content $FrontendBuildStamp -ErrorAction SilentlyContinue)
    if ($stampLines.Count -eq 0 -or $stampLines[0].Trim() -ne $Signature) { return $false }

    $bundleTime = (Get-Item $bundle).LastWriteTimeUtc
    if ((Get-FrontendSourceLatestWriteUtc) -gt $bundleTime) { return $false }

    # A bundle produced by a plain `flutter build web` (e.g. the VS Code task)
    # may point at the wrong API base. Rebuild rather than serve it blindly.
    try {
        $text = [System.IO.File]::ReadAllText($bundle)
        if (-not $text.Contains($ApiBase)) { return $false }
    } catch {
        return $false
    }
    return $true
}

function Invoke-FlutterReleaseBuild {
    param([string]$Signature, [string]$Token)

    $flutterCmd = Get-Command flutter -ErrorAction SilentlyContinue
    if (-not $flutterCmd) {
        Write-Log "flutter" "FAILED: flutter command not found in PATH"
        return $false
    }
    if (-not (Test-Path $FrontendServerScript)) {
        Write-Log "flutter" "FAILED: static frontend server not found: $FrontendServerScript"
        return $false
    }

    $buildArgs = @(
        "build", "web",
        "--release",
        "--pwa-strategy=none",
        "--no-web-resources-cdn",
        "--dart-define=API_BASE=$ApiBase"
    )
    if ($Token) { $buildArgs += "--dart-define=API_TOKEN=$Token" }

    $buildOut = Join-Path $LogDir "flutter_build.log"
    $buildErr = Join-Path $LogDir "flutter_build.err.log"
    Remove-Item $buildOut, $buildErr -Force -ErrorAction SilentlyContinue

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $proc = Start-Process -FilePath "flutter" -ArgumentList $buildArgs `
            -WorkingDirectory $FrontendDir -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput $buildOut -RedirectStandardError $buildErr
    } catch {
        Write-Log "flutter" "FAILED: could not start the release build: $($_.Exception.Message)"
        return $false
    }

    $finished = $proc.WaitForExit(900000)
    $sw.Stop()
    if (-not $finished) {
        Write-Log "flutter" "FAILED: release build exceeded 15 minutes; stopping it"
        & taskkill.exe /PID $proc.Id /T /F 2>&1 | Out-Null
        return $false
    }

    $bundle = Join-Path $FrontendBuildDir "main.dart.js"
    $bundleOk = (Test-Path $bundle) -and ((Get-Item $bundle).Length -gt 500000)
    if (-not $bundleOk) {
        $tail = @(Get-Content $buildOut -Tail 15 -ErrorAction SilentlyContinue) -join " | "
        Write-Log "flutter" ("FAILED: release build produced no valid bundle (exit {0}). Build log: {1}" -f $proc.ExitCode, $tail)
        return $false
    }

    Set-Content -Path $FrontendBuildStamp -Value @($Signature, (Get-Date -Format "o")) -Encoding ascii
    Write-Log "flutter" ("Release bundle built in {0:N1}s (main.dart.js {1:N0} bytes)" -f `
        $sw.Elapsed.TotalSeconds, (Get-Item $bundle).Length)
    return $true
}

function Wait-FlutterAppReady {
    param([int]$TimeoutSec = $ReadinessTimeoutSec)

    if ($SkipReadinessProbe) {
        Write-Log "startup" "Readiness probe skipped (-SkipReadinessProbe); relying on HTTP asset checks"
        return $true
    }
    if (-not (Test-Path $ReadinessProbeScript)) {
        Write-Log "startup" "WARNING: readiness probe not found ($ReadinessProbeScript); relying on HTTP asset checks"
        return $true
    }

    $probeUrl = "http://${FlutterHost}:${FlutterPort}/"
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        $probeOutput = & powershell -NoProfile -ExecutionPolicy Bypass -File $ReadinessProbeScript `
            -Url $probeUrl -TimeoutSec $TimeoutSec -Quiet 2>&1
        $probeExit = $LASTEXITCODE
        $sw.Stop()
        $text = (($probeOutput | Out-String).Trim())
        Write-Log "startup" ("Readiness probe attempt {0}: exit={1} elapsed={2:N1}s {3}" -f `
            $attempt, $probeExit, $sw.Elapsed.TotalSeconds, $text)

        if ($probeExit -eq 0) { return $true }
        if ($probeExit -eq 2) {
            Write-Log "startup" "WARNING: no Chrome/Edge available for the first-paint probe; relying on HTTP asset checks"
            return $true
        }
        if ($attempt -eq 1) {
            Write-Host "  App has not painted yet; giving it a little longer..." -ForegroundColor "DarkGray"
            Start-Sleep -Seconds 3
        }
    }
    return $false
}

function Write-Log {
    param([string]$Service, [string]$Message)
    if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $logMessage = "[{0}] {1}" -f $timestamp, $Message
    $logMessage | Out-File -FilePath (Join-Path $LogDir "$Service.log") -Append -Encoding utf8
}

function Get-CurrentPythonPids {
    Get-Process -Name "python" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id
}

# ============================================================================
# ACTION: STATUS
# ============================================================================

function Do-Status {
    Write-Host "`n=== EGX Intelligence Service Status ===" -ForegroundColor "Cyan"
    Write-Host ("Date: {0}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
    Write-Host ""

    # --- PostgreSQL ---
    $pgRunning = Test-PortOpen $PgHost $PgPort
    $pgPidInfo = Get-ManagedPid "postgres"
    $pgPid = if ($pgPidInfo) { $pgPidInfo.Pid } else { $null }

    if ($pgRunning) {
        if ($pgPid) {
            Write-StatusLine "PostgreSQL" "RUNNING" "(managed, PID $pgPid, port $PgPort)"
        } else {
            Write-StatusLine "PostgreSQL" "EXTERNAL" "(already running, port $PgPort, not managed by this script)"
        }
    } else {
        Write-StatusLine "PostgreSQL" "STOPPED" "(port $PgPort not listening)"
    }

    if ($pgRunning) {
        try {
            $dbResult = & "$PgBinDir\psql.exe" -h $PgHost -p $PgPort -U $PgUser -d $PgDb -c "SELECT 1;" -t -A 2>$null
            if ($dbResult -eq "1") {
                Write-StatusLine "Database egx" "RUNNING" "(accessible via psql)"
            } else {
                Write-StatusLine "Database egx" "FAILED" "(unexpected query result)"
            }
        } catch {
            Write-StatusLine "Database egx" "FAILED" "(psql connection error)"
        }
    }

    # --- Backend ---
    $beRunning = Test-PortOpen $BackendHost $BackendPort
    $bePidInfo = Get-ManagedPid "backend"
    $bePid = if ($bePidInfo) { $bePidInfo.Pid } else { $null }

    if ($beRunning) {
        if ($bePid) {
            Write-StatusLine "FastAPI Backend" "RUNNING" "(managed, PID $bePid, port $BackendPort)"
        } else {
            Write-StatusLine "FastAPI Backend" "EXTERNAL" "(already running, port $BackendPort, not managed)"
        }
    } else {
        Write-StatusLine "FastAPI Backend" "STOPPED" "(port $BackendPort not listening)"
    }

    if ($beRunning) {
        try {
            $response = Invoke-WebRequest -Uri $HealthUrl -TimeoutSec 3 -UseBasicParsing -ErrorAction SilentlyContinue
            if ($response) {
                $sc = $response.StatusCode
                if ($sc -eq 200) {
                    Write-StatusLine "Health Check (/api/health)" "RUNNING" "(responded OK)"
                } else {
                    Write-StatusLine "Health Check (/api/health)" "FAILED" "(HTTP $sc)"
                }
            } else {
                Write-StatusLine "Health Check (/api/health)" "FAILED" "(no response)"
            }
        } catch {
            Write-StatusLine "Health Check (/api/health)" "FAILED" "(connection error)"
        }
    }

    # --- Flutter ---
    $flRunning = Test-PortOpen $FlutterHost $FlutterPort
    $flPidInfo = Get-ManagedPid "flutter"
    $flPid = if ($flPidInfo) { $flPidInfo.Pid } else { $null }

    if ($flRunning) {
        if ($flPid) {
            Write-StatusLine "Flutter Web" "RUNNING" "(managed, PID $flPid, port $FlutterPort)"
        } else {
            Write-StatusLine "Flutter Web" "EXTERNAL" "(already running, port $FlutterPort, not managed)"
        }
    } else {
        Write-StatusLine "Flutter Web" "STOPPED" "(port $FlutterPort not listening)"
    }

    # --- Auto-recovery supervisor ---
    $monInfo = Get-ManagedPid "monitor"
    if ($monInfo) {
        Write-StatusLine "Auto-Recovery" "RUNNING" "(managed, PID $($monInfo.Pid), bounded retries)"
    } else {
        Write-StatusLine "Auto-Recovery" "STOPPED" "(supervisor not running)"
    }

    Write-Host ""
}

# ============================================================================
# ACTION: START POSTGRESQL
# ============================================================================

function Start-PostgreSQL {
    if (Test-PortOpen $PgHost $PgPort) {
        Write-Log "postgres" "PostgreSQL already listening on ${PgHost}:${PgPort}"
        return $true
    }

    $postmasterPid = Join-Path $PgData "postmaster.pid"
    if (Test-Path $postmasterPid) {
        Write-Log "postgres" "WARNING: postmaster.pid exists but port $PgPort is not listening"
        Write-Log "postgres" "Not deleting postmaster.pid (pg_ctl will handle stale PID)"
    }

    Write-Log "postgres" "Starting PostgreSQL 17.7 on ${PgHost}:${PgPort}..."

    $pgArgs = "-D `"$PgData`" -o `"-p $PgPort`" start"
    $pgOut = Join-Path $LogDir "postgres.out.log"
    $pgErr = Join-Path $LogDir "postgres.err.log"
    try {
        # Do NOT use Start-Process -Wait here: on Windows it can wait on the
        # postmaster process tree indefinitely. pg_ctl exits after startup; we
        # poll the port below instead.
        $proc = Start-Process -FilePath $PgCtl -ArgumentList $pgArgs -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput $pgOut -RedirectStandardError $pgErr
    } catch {
        Write-Log "postgres" "pg_ctl start failed: $_"
        return $false
    }

    for ($i = 0; $i -lt 60; $i++) {
        if (Test-PortOpen $PgHost $PgPort) {
            Write-Log "postgres" "PostgreSQL is listening on port $PgPort"
            break
        }
        Start-Sleep -Seconds 1
    }

    if (-not (Test-PortOpen $PgHost $PgPort)) {
        Write-Log "postgres" "FAILED: PostgreSQL did not start within 60 seconds"
        if (Test-Path $pgErr) {
            Get-Content $pgErr -Tail 10 -ErrorAction SilentlyContinue | ForEach-Object {
                Write-Log "postgres" "pg_ctl: $_"
            }
        }
        return $false
    }

    try {
        $dbResult = & "$PgBinDir\psql.exe" -h $PgHost -p $PgPort -U $PgUser -d $PgDb -c "SELECT 1;" -t -A 2>$null
        if ($dbResult -eq "1") {
            Write-Log "postgres" "Database 'egx' is accessible"
        } else {
            Write-Log "postgres" "WARNING: Database 'egx' query returned: $dbResult"
        }
    } catch {
        Write-Log "postgres" "WARNING: Could not verify database 'egx': $_"
    }

    if (Test-Path $postmasterPid) {
        $pidLine = Get-Content $postmasterPid -TotalCount 1 -ErrorAction SilentlyContinue
        if ($pidLine -match "^(\d+)$") {
            $pgStoredPid = [int]$Matches[1]
            # Capture StartTime for PID reuse prevention
            try {
                $pgProcInfo = Get-Process -Id $pgStoredPid -ErrorAction SilentlyContinue
                $pgStartTime = if ($pgProcInfo) { $pgProcInfo.StartTime.Ticks } else { 0 }
            } catch {
                $pgStartTime = 0
            }
            Save-PidFile "postgres" $pgStoredPid $pgStartTime
            Write-Log "postgres" "Tracking PostgreSQL PID $pgStoredPid, StartTime $pgStartTime"
        }
    }

    return $true
}

# ============================================================================
# ACTION: START BACKEND
# ============================================================================

function Start-Backend {
    if (Test-PortOpen $BackendHost $BackendPort) {
        $managed = Get-ManagedPid "backend"
        if ($managed) {
            Write-Log "backend" "Backend already running (managed, PID $($managed.Pid), port $BackendPort)"
            return $true
        }
        # Port is occupied by something we did not start. Never terminate it.
        if (Test-BackendHealth) {
            Write-Log "backend" "Port $BackendPort is served by an EXTERNAL healthy backend. Leaving it untouched."
            return $true
        }
        $ownerPid = Get-PortOwnerPid $BackendPort
        Write-Log "backend" "FAILED: Port $BackendPort is occupied by an UNRELATED process (PID $ownerPid) that is not a healthy EGX backend. Not terminating it."
        return $false
    }

    if (-not (Test-Path $BackendPython)) {
        Write-Log "backend" "FAILED: Python interpreter not found: $BackendPython"
        return $false
    }

    Write-Log "backend" "Starting FastAPI Backend on ${BackendHost}:${BackendPort}..."

    $beArgs = "-m uvicorn app.main:app --host $BackendHost --port $BackendPort"
    $beOut = Join-Path $LogDir "backend.out.log"
    $beErr = Join-Path $LogDir "backend.err.log"
    try {
        $proc = Start-Process -FilePath $BackendPython -ArgumentList $beArgs `
            -WorkingDirectory $BackendDir -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput $beOut -RedirectStandardError $beErr
    } catch {
        $errMsg = $_.Exception.Message
        Write-Log "backend" "FAILED: Could not start backend: $errMsg"
        return $false
    }

    # Capture StartTime for PID reuse prevention
    try {
        $beProcInfo = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
        $beStartTime = if ($beProcInfo) { $beProcInfo.StartTime.Ticks } else { 0 }
    } catch {
        $beStartTime = 0
    }
    Save-PidFile "backend" $proc.Id $beStartTime
    $script:BackendStartedThisRun = $true
    Write-Log "backend" "Backend process started (hidden), PID $($proc.Id), StartTime $beStartTime"

    # Wait for health check (up to 300 seconds)
    for ($i = 0; $i -lt 300; $i++) {
        Start-Sleep -Seconds 1
        if (Test-BackendHealth) {
            Write-Log "backend" "Health check /api/health passed"
            return $true
        }
    }

    Write-Log "backend" "FAILED: Backend health check did not pass within 300 seconds"
    return $false
}

# ============================================================================
# ACTION: BUILD FRONTEND (Release bundle)
# ============================================================================

function Build-FrontendRelease {
    param([switch]$Force)

    $envFile = Join-Path $BackendDir ".env"
    $apiToken = Read-ApiTokenFromEnv $envFile
    $signature = Get-FrontendSignature -ApiBaseValue $ApiBase -Token $apiToken

    if (-not $Force -and (Test-FrontendBuildCurrent -Signature $signature)) {
        Write-Log "flutter" "Release bundle is current (no rebuild needed)"
        return $true
    }

    if (Invoke-FlutterReleaseBuild -Signature $signature -Token $apiToken) {
        return $true
    }
    return $false
}

# ============================================================================
# ACTION: START FLUTTER (Release static server OR DevServer)
# ============================================================================

function Start-Flutter {
    $effectiveMode = Get-EffectiveFlutterMode
    Write-Log "flutter" "Starting Flutter Web (mode=$effectiveMode) on ${FlutterHost}:${FlutterPort}..."

    if ($effectiveMode -eq "Release") {
        return (Start-FlutterRelease)
    } else {
        return (Start-FlutterDevServer)
    }
}

function Start-FlutterRelease {
    if (Test-PortOpen $FlutterHost $FlutterPort) {
        $managed = Get-ManagedPid "flutter"
        if ($managed) {
            Write-Log "flutter" "Flutter Web (release static) already running (managed, PID $($managed.Pid), port $FlutterPort)"
            return $true
        }
        # Port is occupied by something we did not start. Never terminate it.
        if (Test-FlutterReleaseAssets) {
            Write-Log "flutter" "Port $FlutterPort is served by an EXTERNAL healthy frontend. Leaving it untouched."
            return $true
        }
        $ownerPid = Get-PortOwnerPid $FlutterPort
        Write-Log "flutter" "FAILED: Port $FlutterPort is occupied by an UNRELATED process (PID $ownerPid) that is not a healthy EGX frontend. Not terminating it."
        return $false
    }

    $envFile = Join-Path $BackendDir ".env"
    $apiToken = Read-ApiTokenFromEnv $envFile

    if (-not $apiToken) {
        Write-Log "flutter" "WARNING: API_AUTH_TOKEN not found in backend/.env"
        Write-Log "flutter" "Flutter will run without API token (write operations will fail with 401)"
    } else {
        Write-Log "flutter" "API_TOKEN loaded from backend/.env (value redacted)"
    }

    # Build or reuse the release bundle
    $signature = Get-FrontendSignature -ApiBaseValue $ApiBase -Token $apiToken
    if (-not (Build-FrontendRelease)) { return $false }

    # Persist mode so the supervisor recovers in the same mode
    Set-Content -Path $FrontendModeFile -Value "Release" -Encoding ascii

    $svcOut = Join-Path $LogDir "flutter.out.log"
    $svcErr = Join-Path $LogDir "flutter.err.log"
    $py = $BackendPython
    if (-not (Test-Path $py)) {
        Write-Log "flutter" "FAILED: Python not found at $py"
        return $false
    }
    if (-not (Test-Path $FrontendServerScript)) {
        Write-Log "flutter" "FAILED: Static server script not found: $FrontendServerScript"
        return $false
    }

    Write-Log "flutter" "Starting release static server on ${FlutterHost}:${FlutterPort}..."
    try {
        $proc = Start-Process -FilePath $py -ArgumentList @(
            $FrontendServerScript,
            "--root", $FrontendBuildDir,
            "--host", $FlutterHost,
            "--port", $FlutterPort
        ) -WorkingDirectory $FrontendBuildDir -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput $svcOut -RedirectStandardError $svcErr
    } catch {
        $errMsg = $_.Exception.Message
        Write-Log "flutter" "FAILED: Could not start static frontend server: $errMsg"
        return $false
    }

    try {
        $flProcInfo = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
        $flStartTime = if ($flProcInfo) { $flProcInfo.StartTime.Ticks } else { 0 }
    } catch {
        $flStartTime = 0
    }
    Save-PidFile "flutter" $proc.Id $flStartTime
    $script:FlutterStartedThisRun = $true
    Write-Log "flutter" "Flutter static server started (hidden), PID $($proc.Id), StartTime $flStartTime"

    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        if (Test-PortOpen $FlutterHost $FlutterPort) {
            for ($j = 0; $j -lt 30; $j++) {
                if (Test-FlutterReleaseAssets) {
                    Write-Log "flutter" "Flutter Web (release) is serving on port $FlutterPort"
                    return $true
                }
                Start-Sleep -Seconds 1
            }
            Write-Log "flutter" "FAILED: port $FlutterPort opened but did not serve release assets within 30 seconds"
            return $false
        }
    }

    Write-Log "flutter" "FAILED: Flutter static server did not start within 60 seconds"
    return $false
}

function Start-FlutterDevServer {
    if (Test-PortOpen $FlutterHost $FlutterPort) {
        $managed = Get-ManagedPid "flutter"
        if ($managed) {
            Write-Log "flutter" "Flutter Web (dev server) already running (managed, PID $($managed.Pid), port $FlutterPort)"
            return $true
        }
        if (Test-FlutterServing) {
            Write-Log "flutter" "Port $FlutterPort is served by an EXTERNAL Flutter Web instance. Leaving it untouched."
            return $true
        }
        $ownerPid = Get-PortOwnerPid $FlutterPort
        Write-Log "flutter" "FAILED: Port $FlutterPort is occupied by an UNRELATED process (PID $ownerPid) that is not Flutter Web. Not terminating it."
        return $false
    }

    $envFile = Join-Path $BackendDir ".env"
    $apiToken = Read-ApiTokenFromEnv $envFile

    if (-not $apiToken) {
        Write-Log "flutter" "WARNING: API_AUTH_TOKEN not found in backend/.env"
        Write-Log "flutter" "Flutter will run without API token (write operations will fail with 401)"
    } else {
        Write-Log "flutter" "API_TOKEN loaded from backend/.env (value redacted)"
    }

    $flutterCmd = Get-Command flutter -ErrorAction SilentlyContinue
    if (-not $flutterCmd) {
        Write-Log "flutter" "FAILED: flutter command not found in PATH"
        return $false
    }

    Set-Content -Path $FrontendModeFile -Value "DevServer" -Encoding ascii

    Write-Log "flutter" "Starting Flutter Web (dev server) on ${FlutterHost}:${FlutterPort}..."

    $flutterArgs = "run -d web-server --web-port $FlutterPort --web-hostname $FlutterHost `"--dart-define=API_BASE=$ApiBase`""
    if ($apiToken) {
        $flutterArgs += " `"--dart-define=API_TOKEN=$apiToken`""
    }

    $flOut = Join-Path $LogDir "flutter.out.log"
    $flErr = Join-Path $LogDir "flutter.err.log"
    try {
        $proc = Start-Process -FilePath "flutter" -ArgumentList $flutterArgs `
            -WorkingDirectory $FrontendDir -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput $flOut -RedirectStandardError $flErr
    } catch {
        $errMsg = $_.Exception.Message
        Write-Log "flutter" "FAILED: Could not start Flutter dev server: $errMsg"
        return $false
    }

    try {
        $flProcInfo = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
        $flStartTime = if ($flProcInfo) { $flProcInfo.StartTime.Ticks } else { 0 }
    } catch {
        $flStartTime = 0
    }
    Save-PidFile "flutter" $proc.Id $flStartTime
    $script:FlutterStartedThisRun = $true
    Write-Log "flutter" "Flutter dev server started (hidden), PID $($proc.Id), StartTime $flStartTime"

    for ($i = 0; $i -lt 300; $i++) {
        Start-Sleep -Seconds 1
        if (Test-PortOpen $FlutterHost $FlutterPort) {
            for ($j = 0; $j -lt 30; $j++) {
                if (Test-FlutterServing) {
                    Write-Log "flutter" "Flutter Web (dev server) is serving on port $FlutterPort"
                    return $true
                }
                Start-Sleep -Seconds 1
            }
            Write-Log "flutter" "FAILED: port $FlutterPort opened but did not serve Flutter within 30 seconds"
            return $false
        }
    }

    Write-Log "flutter" "FAILED: Flutter dev server did not start within 300 seconds"
    return $false
}

# ============================================================================
# ACTION: STOP
# ============================================================================

function Stop-OneService {
    param([string]$Service)
    $svcInfo = Get-ManagedPid $Service
    if (-not $svcInfo) { return $null }
    $svcPid = $svcInfo.Pid

    # Use safe process tree termination with ownership verification
    $stoppedOk = Stop-ProcessTree -RootPid $svcPid -ServiceName $Service
    Start-Sleep -Seconds 2

    $stillRunning = $false
    try {
        if (Get-Process -Id $svcPid -ErrorAction SilentlyContinue) { $stillRunning = $true }
    } catch { }

    if (-not $stillRunning -and $stoppedOk) {
        Remove-PidFile $Service
        return "$Service (PID $svcPid, tree terminated)"
    }

    Write-Log $Service "WARNING: Process tree for $Service (PID $svcPid) may still be running. PID file retained."
    if ($stillRunning) {
        return "$Service (PID $svcPid, PARTIAL - process may still be running)"
    }
    return "$Service (PID $svcPid, tree terminated)"
}

function Stop-AppServices {
    # Signal the supervisor first so it does not restart services we are stopping.
    if (-not (Test-Path $ManagerDir)) { New-Item -ItemType Directory -Path $ManagerDir -Force | Out-Null }
    Set-Content -Path $MonitorStopFlag -Value "stop" -Force -ErrorAction SilentlyContinue

    $stopped = @()
    $monitorResult = Stop-OneService "monitor"
    if ($monitorResult) { $stopped += $monitorResult }

    foreach ($service in @("flutter", "backend")) {
        $result = Stop-OneService $service
        if ($result) { $stopped += $result }
    }

    Remove-Item $MonitorStopFlag -Force -ErrorAction SilentlyContinue
    return $stopped
}

function Stop-ManagedPostgreSQL {
    $pgInfo = Get-ManagedPid "postgres"
    if (-not $pgInfo) { return $null }

    Write-Log "postgres" "Stopping managed PostgreSQL gracefully (pg_ctl stop -m fast)..."
    $pgStopArgs = "-D `"$PgData`" stop -m fast"
    $pgStopOut = Join-Path $LogDir "postgres.stop.log"
    $pgStopErr = Join-Path $LogDir "postgres.stop.err.log"
    try {
        # No -Wait: poll the port to avoid blocking on the server process tree.
        [void](Start-Process -FilePath $PgCtl -ArgumentList $pgStopArgs -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput $pgStopOut -RedirectStandardError $pgStopErr)
    } catch {
        Write-Log "postgres" "WARNING: pg_ctl stop failed: $($_.Exception.Message). Leaving PostgreSQL running."
        return "postgres (PID $($pgInfo.Pid), pg_ctl stop failed - left running)"
    }

    for ($i = 0; $i -lt 30; $i++) {
        if (-not (Test-PortOpen $PgHost $PgPort)) { break }
        Start-Sleep -Seconds 1
    }

    if (Test-PortOpen $PgHost $PgPort) {
        Write-Log "postgres" "WARNING: PostgreSQL still listening after graceful stop. Leaving it running (no force kill)."
        return "postgres (PID $($pgInfo.Pid), graceful stop timed out - left running)"
    }

    Remove-PidFile "postgres"
    Write-Log "postgres" "PostgreSQL stopped gracefully"
    return "postgres (PID $($pgInfo.Pid), graceful stop)"
}

function Stop-Services {
    $stopped = @(Stop-AppServices)
    $pgResult = Stop-ManagedPostgreSQL
    if ($pgResult) { $stopped += $pgResult }

    if ($stopped.Count -gt 0) {
        Write-Host "Stopped services (manager-owned only):" -ForegroundColor "Cyan"
        $stopped | ForEach-Object { Write-Host "  - $_" -ForegroundColor "Green" }
    } else {
        Write-Host "No manager-owned services were running." -ForegroundColor "Gray"
    }
}

# ============================================================================
# AUTO-RECOVERY SUPERVISOR (launcher-owned backend/frontend only)
# ============================================================================

function Start-Supervisor {
    $existing = Get-ManagedPid "monitor"
    if ($existing) {
        Write-Log "monitor" "Auto-recovery supervisor already running (PID $($existing.Pid))"
        return $true
    }

    if (Test-Path $MonitorStopFlag) { Remove-Item $MonitorStopFlag -Force -ErrorAction SilentlyContinue }

    $psExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $mOut = Join-Path $LogDir "monitor.out.log"
    $mErr = Join-Path $LogDir "monitor.err.log"
    try {
        $proc = Start-Process -FilePath $psExe `
            -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$ScriptDir\start_project.ps1`"", "-Action", "Monitor") `
            -WorkingDirectory $ScriptDir -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput $mOut -RedirectStandardError $mErr
    } catch {
        Write-Log "monitor" "FAILED: Could not start auto-recovery supervisor: $($_.Exception.Message)"
        return $false
    }

    try {
        $mProcInfo = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
        $mStartTime = if ($mProcInfo) { $mProcInfo.StartTime.Ticks } else { 0 }
    } catch {
        $mStartTime = 0
    }
    Save-PidFile "monitor" $proc.Id $mStartTime
    Write-Log "monitor" "Auto-recovery supervisor started, PID $($proc.Id) (interval ${MonitorIntervalSec}s, max ${MonitorMaxAttempts} attempts, cooldown ${MonitorCooldownSec}s)"
    return $true
}

function Invoke-MonitorLoop {
    $attempts = @{ "backend" = 0; "flutter" = 0 }
    $lastAttempt = @{ "backend" = [datetime]::MinValue; "flutter" = [datetime]::MinValue }
    $healthySince = @{ "backend" = $null; "flutter" = $null }

    Write-Log "monitor" "Monitor loop started (interval ${MonitorIntervalSec}s, max ${MonitorMaxAttempts} attempts, cooldown ${MonitorCooldownSec}s)"

    while (-not (Test-Path $MonitorStopFlag)) {
        foreach ($service in @("backend", "flutter")) {
            if ($service -eq "backend") {
                $svcHost = $BackendHost; $svcPort = $BackendPort
            } else {
                $svcHost = $FlutterHost; $svcPort = $FlutterPort
            }

            $info = Get-ManagedPid $service
            $portUp = Test-PortOpen $svcHost $svcPort
            $healthy = $false
            if ($info -and $portUp) {
                if ($service -eq "backend") { $healthy = Test-BackendHealth }
                else { $healthy = Test-FlutterHealthy }
            }

            if ($healthy) {
                if (-not $healthySince[$service]) { $healthySince[$service] = Get-Date }
                elseif (((Get-Date) - $healthySince[$service]).TotalSeconds -ge $MonitorStableSec) {
                    if ($attempts[$service] -ne 0) {
                        Write-Log "monitor" "$service stable for ${MonitorStableSec}s; retry budget reset"
                    }
                    $attempts[$service] = 0
                }
                continue
            }

            $healthySince[$service] = $null
            $now = Get-Date

            # Bounded retries: after max attempts, enforce a cooldown before trying again.
            if ($attempts[$service] -ge $MonitorMaxAttempts) {
                $elapsed = ($now - $lastAttempt[$service]).TotalSeconds
                if ($elapsed -lt $MonitorCooldownSec) {
                    $left = [int]($MonitorCooldownSec - $elapsed)
                    Write-Log "monitor" "$service is down; in cooldown (${left}s left, attempts $($attempts[$service])/$MonitorMaxAttempts)"
                    continue
                }
                Write-Log "monitor" "$service cooldown elapsed; retry budget reset"
                $attempts[$service] = 0
            }

            if (($now - $lastAttempt[$service]).TotalSeconds -lt $MonitorIntervalSec) { continue }

            $attempts[$service]++
            $lastAttempt[$service] = $now
            Write-Log "monitor" "Recovery attempt $($attempts[$service])/$MonitorMaxAttempts for $service..."

            if ($service -eq "backend") { $ok = Start-Backend } else { $ok = Start-Flutter }
            if ($ok) {
                Write-Log "monitor" "$service recovered successfully"
                $healthySince[$service] = Get-Date
            } else {
                Write-Log "monitor" "$service recovery attempt failed"
            }
        }
        Start-Sleep -Seconds $MonitorIntervalSec
    }

    Write-Log "monitor" "Stop flag detected; supervisor exiting"
}

# ============================================================================
# SHARED START SEQUENCE (Start and Restart)
# ============================================================================

function Start-AllServices {
    $script:FlutterStartedThisRun = $false
    $script:BackendStartedThisRun = $false

    Write-Host "[1/3] Starting PostgreSQL..." -ForegroundColor "Yellow"
    if (-not (Start-PostgreSQL)) {
        Write-Host "`nFAILED: PostgreSQL could not be started." -ForegroundColor "Red"
        return $false
    }
    Write-Host "  PostgreSQL: OK" -ForegroundColor "Green"

    Write-Host "[2/3] Starting FastAPI Backend..." -ForegroundColor "Yellow"
    if (-not (Start-Backend)) {
        Write-Host "`nFAILED: Backend could not be started. Flutter will NOT be launched." -ForegroundColor "Red"
        return $false
    }
    Write-Host "  FastAPI Backend: OK" -ForegroundColor "Green"

    Write-Host "[3/3] Starting Flutter Web..." -ForegroundColor "Yellow"
    if (-not (Start-Flutter)) {
        Write-Host "`nFAILED: Flutter Web could not be started." -ForegroundColor "Red"
        return $false
    }
    Write-Host "  Flutter Web: OK" -ForegroundColor "Green"

    [void](Start-Supervisor)

    # Wait for actual app readiness (first paint) before opening the browser
    Write-Host "[4/4] Verifying Flutter app readiness..." -ForegroundColor "Yellow"
    if (-not (Wait-FlutterAppReady)) {
        Write-Log "startup" "WARNING: Flutter app readiness probe did not pass; opening browser anyway"
        Write-Host "  WARNING: App readiness probe did not pass; opening browser anyway" -ForegroundColor "Yellow"
    } else {
        Write-Host "  App readiness confirmed" -ForegroundColor "Green"
    }

    if (Test-AllServicesHealthy) {
        Write-Host "`n=== All services healthy ===" -ForegroundColor "Green"
        if ($script:FlutterStartedThisRun -and -not $NoBrowser) {
            Write-Log "startup" "All services healthy; opening $BrowserUrl in default browser"
            Write-Host "  Opening $BrowserUrl ..." -ForegroundColor "Cyan"
            try {
                Start-Process $BrowserUrl | Out-Null
            } catch {
                Write-Log "startup" "WARNING: Could not open default browser: $($_.Exception.Message)"
            }
        } elseif ($script:FlutterStartedThisRun -and $NoBrowser) {
            Write-Log "startup" "All services healthy; browser auto-open disabled (-NoBrowser)"
            Write-Host "  Browser auto-open disabled (-NoBrowser)" -ForegroundColor "DarkGray"
        } else {
            Write-Log "startup" "All services healthy; browser not reopened because frontend was already running"
            Write-Host "  (Frontend was already running; browser was not reopened.)" -ForegroundColor "DarkGray"
        }
    } else {
        Write-Log "startup" "WARNING: Not all services passed health checks; browser was not opened"
        Write-Host "`nWARNING: Not all services passed health checks. Browser was not opened." -ForegroundColor "Yellow"
    }

    return $true
}

# ============================================================================
# MAIN
# ============================================================================

if (-not (Test-Path $PidDir)) { New-Item -ItemType Directory -Path $PidDir -Force | Out-Null }
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }

# Duplicate-instance prevention for mutating actions (Start/Stop/StopApps/Restart).
# A concurrent invocation exits immediately; the supervisor (Monitor) is excluded
# so that Stop can always signal it.
$isMutatingAction = @("Start", "Stop", "StopApps", "Restart") -contains $Action
$actionMutex = $null
$actionMutexAcquired = $false
if ($isMutatingAction) {
    try {
        $actionMutex = New-Object System.Threading.Mutex($false, "Global\EGXIntelligenceStartupManager")
    } catch {
        # "Global\" can require privileges on some systems; fall back to per-session.
        $actionMutex = New-Object System.Threading.Mutex($false, "Local\EGXIntelligenceStartupManager")
    }
    try {
        $actionMutexAcquired = $actionMutex.WaitOne(0)
    } catch [System.Threading.AbandonedMutexException] {
        $actionMutexAcquired = $true
    }
    if (-not $actionMutexAcquired) {
        Write-Host "`nAnother EGX startup-manager action is already in progress." -ForegroundColor "Yellow"
        Write-Host "Exiting to prevent duplicate service instances." -ForegroundColor "Yellow"
        exit 0
    }
}

try {
    switch ($Action) {
        "Status" {
            Do-Status
        }

        "Start" {
            Write-Host "`n=== EGX Intelligence Startup Manager ===" -ForegroundColor "Cyan"
            Write-Host ("Start time: {0}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
            Write-Host ""

            if (-not (Start-AllServices)) { exit 1 }

            Write-Host "`n=== All services started successfully ===" -ForegroundColor "Green"
            Do-Status
        }

        "Stop" {
            Write-Host "`n=== EGX Intelligence Shutdown ===" -ForegroundColor "Cyan"
            Stop-Services
        }

        "StopApps" {
            Write-Host "`n=== EGX Intelligence App Shutdown (PostgreSQL preserved) ===" -ForegroundColor "Cyan"
            $stopped = @(Stop-AppServices)
            if ($stopped.Count -gt 0) {
                $stopped | ForEach-Object { Write-Host "  - $_" -ForegroundColor "Green" }
            } else {
                Write-Host "No manager-owned application services were running." -ForegroundColor "Gray"
            }
        }

        "Restart" {
            Write-Host "`n=== EGX Intelligence Restart ===" -ForegroundColor "Cyan"
            Stop-Services
            Start-Sleep -Seconds 3

            if (-not (Start-AllServices)) { exit 1 }

            Write-Host "`n=== All services restarted successfully ===" -ForegroundColor "Green"
            Do-Status
        }

        "Monitor" {
            Invoke-MonitorLoop
        }

        "BuildFrontend" {
            Write-Host "`n=== EGX Intelligence Frontend Build ===" -ForegroundColor "Cyan"
            $envFile = Join-Path $BackendDir ".env"
            $apiToken = Read-ApiTokenFromEnv $envFile
            $signature = Get-FrontendSignature -ApiBaseValue $ApiBase -Token $apiToken
            if (Invoke-FlutterReleaseBuild -Signature $signature -Token $apiToken) {
                Write-Host "Frontend release bundle built successfully." -ForegroundColor "Green"
            } else {
                Write-Host "FAILED: Frontend release build failed." -ForegroundColor "Red"
                exit 1
            }
        }
    }
} finally {
    if ($actionMutexAcquired) {
        try { [void]$actionMutex.ReleaseMutex() } catch { }
    }
    if ($actionMutex) { $actionMutex.Dispose() }
}
