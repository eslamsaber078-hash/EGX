<#
.SYNOPSIS
    Pre-launch guard for VS Code debug sessions (F5).

.DESCRIPTION
    Stops only launcher-owned application services (backend/frontend/supervisor)
    so a debug session does not create duplicate instances or port conflicts.
    PostgreSQL is intentionally preserved.

    If a required port is still occupied by a process that the launcher does not
    own, this script fails with a clear message and NEVER terminates that process.

.PARAMETER Target
    Backend, Frontend, or All (default: All)
#>

[CmdletBinding()]
param(
    [ValidateSet("Backend", "Frontend", "All")]
    [string]$Target = "All"
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$Launcher = Join-Path $ScriptDir "start_project.ps1"

if (-not (Test-Path $Launcher)) { throw "Launcher not found: $Launcher" }

function Test-PortOpen {
    param([string]$TargetHost, [int]$Port)
    try {
        $socket = New-Object System.Net.Sockets.TcpClient
        $result = $socket.BeginConnect($TargetHost, $Port, $null, $null)
        $ok = $result.AsyncWaitHandle.WaitOne(1500, $false)
        if ($ok) { $socket.EndConnect($result) }
        $socket.Close()
        return $ok
    } catch { return $false }
}

function Get-PortOwnerPid {
    param([int]$Port)
    try {
        $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop | Select-Object -First 1
        if ($conn) { return [int]$conn.OwningProcess }
    } catch { }
    return $null
}

Write-Host "[pre-debug] Stopping launcher-owned application services (PostgreSQL preserved)..." -ForegroundColor "Yellow"
& powershell -NoProfile -ExecutionPolicy Bypass -File $Launcher -Action StopApps | Out-Host

# Allow sockets a moment to be released.
Start-Sleep -Seconds 2

$checks = @()
switch ($Target) {
    "Backend"  { $checks = @(@{ Name = "Backend";  Host = "127.0.0.1"; Port = 8000 }) }
    "Frontend" { $checks = @(@{ Name = "Frontend"; Host = "127.0.0.1"; Port = 8080 }) }
    "All" {
        $checks = @(
            @{ Name = "Backend";  Host = "127.0.0.1"; Port = 8000 },
            @{ Name = "Frontend"; Host = "127.0.0.1"; Port = 8080 }
        )
    }
}

$conflicts = @()
foreach ($check in $checks) {
    if (Test-PortOpen $check.Host $check.Port) {
        $ownerPid = Get-PortOwnerPid $check.Port
        $ownerName = "unknown"
        try {
            $p = Get-Process -Id $ownerPid -ErrorAction SilentlyContinue
            if ($p) { $ownerName = $p.ProcessName }
        } catch { }
        $conflicts += "$($check.Name) port $($check.Port) is in use by PID $ownerPid ($ownerName)"
    }
}

if ($conflicts.Count -gt 0) {
    Write-Host "[pre-debug] Port conflict detected - NOT terminating the occupant(s):" -ForegroundColor "Red"
    $conflicts | ForEach-Object { Write-Host "  - $_" -ForegroundColor "Red" }
    Write-Host "[pre-debug] Stop the conflicting process/session, or use the launcher instead of F5." -ForegroundColor "Red"
    exit 1
}

Write-Host "[pre-debug] Target port(s) free. Starting debug session without duplicates." -ForegroundColor "Green"
exit 0
