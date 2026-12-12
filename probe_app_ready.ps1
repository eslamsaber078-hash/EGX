<#
.SYNOPSIS
    Waits until the EGX Flutter Web app has really rendered its first frame.

.DESCRIPTION
    Flutter's web server answers HTTP 200 with index.html long before the Dart
    code is compiled/loaded/painted. Opening the browser at that moment shows a
    blank white page.

    This probe launches a throw-away headless Chromium instance (isolated
    profile + ephemeral debugging port), navigates to the app and waits for
    real application readiness:

        - <flutter-view> exists and contains <flt-glass-pane>
        - the engine's <canvas> exists inside the glass pane shadow root
        - the canvas has a non-zero backing size
        - the app signalled first paint (window.__egxBootDone set by the
          startup loader in web/index.html) OR MaterialApp updated the
          document title away from the bootstrap title.

    It never touches the user's browser profile and always tears the headless
    browser down.

.PARAMETER Url
    Application URL to probe (default http://127.0.0.1:8080/).

.PARAMETER TimeoutSec
    Maximum time to wait for first paint (default 60).

.PARAMETER Quiet
    Suppress the human-readable progress line.

.EXIT CODES
    0  App rendered (ready)
    1  Timed out / probe failed
    2  Skipped: no Chromium-based browser found
#>

[CmdletBinding()]
param(
    [string]$Url = "http://127.0.0.1:8080/",
    [int]$TimeoutSec = 60,
    [switch]$Quiet
)

$ErrorActionPreference = "Stop"

function Write-Probe([string]$Message) {
    if (-not $Quiet) { Write-Output $Message }
}

function Find-Chromium {
    $candidates = @(
        (Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe"),
        (Join-Path $env:LOCALAPPDATA "Google\Chrome\Application\chrome.exe"),
        (Join-Path $env:ProgramFiles "Microsoft\Edge\Application\msedge.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Microsoft\Edge\Application\msedge.exe")
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    return $null
}

function Get-FreeTcpPort {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    try { return ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port }
    finally { $listener.Stop() }
}

$chrome = Find-Chromium
if (-not $chrome) {
    Write-Probe "SKIP: no Chrome/Edge executable found"
    exit 2
}

$port = Get-FreeTcpPort
$profile = Join-Path ([System.IO.Path]::GetTempPath()) ("egx-ready-" + [guid]::NewGuid().ToString("N"))
$chromeProc = $null
$ws = $null
$sw = [System.Diagnostics.Stopwatch]::StartNew()

try {
    $chromeArgs = @(
        "--headless=new",
        "--disable-gpu",
        "--disable-extensions",
        "--no-first-run",
        "--no-default-browser-check",
        "--mute-audio",
        "--hide-scrollbars",
        "--window-size=1280,900",
        "--force-device-scale-factor=1",
        "--remote-debugging-port=$port",
        "--user-data-dir=`"$profile`"",
        "about:blank"
    )
    $chromeProc = Start-Process -FilePath $chrome -ArgumentList $chromeArgs -PassThru -WindowStyle Hidden

    # Wait for the DevTools endpoint and the initial page target.
    $target = $null
    for ($i = 0; $i -lt 80; $i++) {
        Start-Sleep -Milliseconds 250
        try {
            $list = Invoke-RestMethod -Uri "http://127.0.0.1:$port/json/list" -TimeoutSec 2
            $target = $list | Where-Object { $_.type -eq "page" } | Select-Object -First 1
            if ($target) { break }
        } catch { }
        if ($chromeProc.HasExited) { break }
    }
    if (-not $target) {
        Write-Probe "FAIL: headless browser did not expose a DevTools page target"
        exit 1
    }

    $ws = [System.Net.WebSockets.ClientWebSocket]::new()
    $ct = [System.Threading.CancellationToken]::None
    if (-not $ws.ConnectAsync([Uri]$target.webSocketDebuggerUrl, $ct).Wait(10000)) {
        Write-Probe "FAIL: could not connect to DevTools websocket"
        exit 1
    }

    $script:rpcId = 0
    function Invoke-Cdp {
        param([string]$Method, [hashtable]$Params = @{})
        $script:rpcId++
        $id = $script:rpcId
        $payload = @{ id = $id; method = $Method; params = $Params } | ConvertTo-Json -Compress -Depth 8
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($payload)
        $segment = [System.ArraySegment[byte]]::new($bytes)
        $sendTask = $ws.SendAsync($segment, [System.Net.WebSockets.WebSocketMessageType]::Text, $true, $ct)
        if (-not $sendTask.Wait(5000)) { throw "CDP send timeout ($Method)" }

        $buffer = New-Object byte[] 65536
        $deadline = [datetime]::UtcNow.AddSeconds(10)
        while ([datetime]::UtcNow -lt $deadline) {
            $ms = [System.IO.MemoryStream]::new()
            do {
                $recvSegment = [System.ArraySegment[byte]]::new($buffer)
                $recvTask = $ws.ReceiveAsync($recvSegment, $ct)
                if (-not $recvTask.Wait(5000)) { break }
                $r = $recvTask.Result
                $ms.Write($buffer, 0, $r.Count)
            } while (-not $r.EndOfMessage)
            if ($ms.Length -eq 0) { continue }
            $msg = [System.Text.Encoding]::UTF8.GetString($ms.ToArray()) | ConvertFrom-Json
            if ($msg.id -eq $id) { return $msg }
        }
        throw "CDP response timeout ($Method)"
    }

    [void](Invoke-Cdp "Page.enable")
    [void](Invoke-Cdp "Runtime.enable")
    [void](Invoke-Cdp "Page.navigate" @{ url = $Url })

    $probeJs = @'
(() => {
  const fv = document.querySelector('flutter-view');
  const pane = fv && fv.querySelector('flt-glass-pane');
  const root = pane && pane.shadowRoot;
  const cv = root && root.querySelector('flt-canvas-container > canvas, canvas');
  return {
    title: document.title,
    flutterView: !!fv,
    glassPane: !!pane,
    canvas: !!cv,
    width: cv ? cv.width : 0,
    height: cv ? cv.height : 0,
    bootDone: window.__egxBootDone === true,
    apiCalls: (performance.getEntriesByType('resource') || []).filter(e => /\/api\//.test(e.name)).length
  };
})()
'@

    $state = $null
    $consecutive = 0
    $ready = $false
    $lastError = $null

    while ($sw.Elapsed.TotalSeconds -lt $TimeoutSec) {
        try {
            $res = Invoke-Cdp "Runtime.evaluate" @{ expression = $probeJs; returnByValue = $true }
            $state = $res.result.result.value
            $lastError = $null
        } catch {
            $lastError = $_.Exception.Message
            $state = $null
        }

        if ($state -and $state.canvas -and $state.width -gt 0 -and $state.height -gt 0 -and
            ($state.bootDone -or $state.title -ne "egx_intelligence")) {
            $consecutive++
            if ($consecutive -ge 2) { $ready = $true; break }
        } else {
            $consecutive = 0
        }
        Start-Sleep -Milliseconds 250
    }

    $sw.Stop()
    $elapsed = [Math]::Round($sw.Elapsed.TotalSeconds, 2)

    if ($ready) {
        Write-Probe ("APP_READY elapsed={0}s title={1} canvas={2}x{3} apiCalls={4}" -f `
            $elapsed, $state.title, $state.width, $state.height, $state.apiCalls)
        exit 0
    }

    Write-Probe ("APP_NOT_READY elapsed={0}s lastState={1} lastError={2}" -f `
        $elapsed, ($state | ConvertTo-Json -Compress), $lastError)
    exit 1
}
finally {
    $sw.Stop()
    if ($ws) {
        try { $ws.Dispose() } catch { }
    }
    if ($chromeProc) {
        # Kill the whole headless tree; this Chrome instance owns only our profile.
        & taskkill.exe /PID $chromeProc.Id /T /F 2>&1 | Out-Null
        try { Stop-Process -Id $chromeProc.Id -Force -ErrorAction SilentlyContinue } catch { }
    }
    if (Test-Path $profile) {
        Start-Sleep -Milliseconds 200
        Remove-Item $profile -Recurse -Force -ErrorAction SilentlyContinue
    }
}
