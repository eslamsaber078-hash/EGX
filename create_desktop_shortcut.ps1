<#
.SYNOPSIS
    Creates a Windows desktop shortcut named "EGX Intelligence" that runs the
    unified launcher with the correct working directory.

.DESCRIPTION
    Idempotent: re-running updates the existing shortcut. Does not change ports,
    environment files, database data, or trading logic.
#>

[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$Launcher = Join-Path $ScriptDir "start_all.bat"
$Desktop = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $Desktop "EGX Intelligence.lnk"

if (-not (Test-Path $Launcher)) {
    throw "Launcher not found: $Launcher"
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($ShortcutPath)
$shortcut.TargetPath = $Launcher
$shortcut.WorkingDirectory = $ScriptDir
$shortcut.IconLocation = "$env:SystemRoot\System32\cmd.exe,0"
$shortcut.Description = "Start EGX Intelligence (PostgreSQL + FastAPI + Flutter Web)"
$shortcut.WindowStyle = 1
$shortcut.Save()

Write-Host "Desktop shortcut created/updated:" -ForegroundColor "Green"
Write-Host "  Path             : $ShortcutPath"
Write-Host "  Target           : $Launcher"
Write-Host "  WorkingDirectory : $ScriptDir"
