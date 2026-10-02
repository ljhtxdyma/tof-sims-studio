param(
    [switch]$E2E,
    [switch]$StartServer,
    [string]$BaseUrl = $env:TOF_WEB_BASE_URL,
    [string]$RawPath = $env:TOF_WEB_RAW,
    [string]$DepthRawPath = $env:TOF_WEB_DEPTH_RAW,
    [string]$OutputDir = $env:TOF_WEB_OUTPUT_DIR,
    [string]$BrowserExecutable = $env:TOF_WEB_BROWSER_EXECUTABLE,
    [string]$Cases = $env:TOF_WEB_CASES,
    [switch]$SkipUnit
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$serverProcess = $null
$priorNumba = $env:NUMBA_DISABLE_JIT

function Invoke-WebChecked {
    param([string]$Label, [string]$Command, [string[]]$Arguments)
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Label failed with exit code $LASTEXITCODE" }
}

Push-Location $repoRoot
try {
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        throw 'Node.js 22+ is required. Install Node, then run npm ci in the repository root.'
    }
    if (-not $SkipUnit) {
        Invoke-WebChecked 'Web unit tests' 'node' @('--experimental-vm-modules', '--test', 'tests/web_unit/*.test.mjs')
    }
    if (-not ($E2E -or $StartServer)) { return }
    if (-not (Test-Path -LiteralPath (Join-Path $repoRoot 'node_modules/playwright-core/package.json'))) {
        throw 'Pinned Playwright dependency is missing. Run npm ci, then repeat this command.'
    }
    if (-not $OutputDir) { $OutputDir = Join-Path $repoRoot '.validation/web_e2e' }
    $OutputDir = [System.IO.Path]::GetFullPath($OutputDir)
    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null

    if ($StartServer) {
        if (-not $BaseUrl) {
            $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
            $listener.Start()
            $port = $listener.LocalEndpoint.Port
            $listener.Stop()
            $BaseUrl = "http://127.0.0.1:$port"
        }
        $serverUri = [System.Uri]$BaseUrl
        if (-not $serverUri.IsLoopback -or $serverUri.Scheme -ne 'http' -or $serverUri.AbsolutePath -ne '/' `
            -or $serverUri.Query -or $serverUri.Fragment -or $serverUri.UserInfo) {
            throw '-StartServer requires an HTTP loopback origin without a path.'
        }
        $probe = New-Object System.Net.Sockets.TcpClient
        try {
            $connection = $probe.BeginConnect($serverUri.Host, $serverUri.Port, $null, $null)
            if ($connection.AsyncWaitHandle.WaitOne(500) -and $probe.Connected) {
                throw "Port already in use at $BaseUrl. Choose another port; the harness will not replace an existing server."
            }
        } finally { $probe.Close() }
        $python = Join-Path $repoRoot '.venv/Scripts/python.exe'
        if (-not (Test-Path -LiteralPath $python)) { $python = 'python' }
        $env:NUMBA_DISABLE_JIT = '1'
        $serverArguments = @('-m', 'tof_sims_studio', 'serve', '--host', $serverUri.Host, '--port', $serverUri.Port, '--no-browser')
        $serverProcess = Start-Process -FilePath $python -ArgumentList $serverArguments -WorkingDirectory $repoRoot `
            -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $OutputDir 'server.stdout.log') `
            -RedirectStandardError (Join-Path $OutputDir 'server.stderr.log')
        $deadline = [DateTime]::UtcNow.AddSeconds(45)
        $ready = $false
        while ([DateTime]::UtcNow -lt $deadline) {
            if ($serverProcess.HasExited) { throw "Web server exited; inspect $OutputDir/server.stderr.log" }
            try {
                Invoke-RestMethod -Uri "$BaseUrl/api/dataset" -TimeoutSec 2 | Out-Null
                $ready = $true
                break
            } catch { Start-Sleep -Milliseconds 250 }
        }
        if (-not $ready) { throw "Web server did not start at $BaseUrl; inspect $OutputDir/server.stderr.log" }
    }
    if (-not $BaseUrl) { $BaseUrl = 'http://127.0.0.1:8765' }
    $arguments = @('scripts/web_e2e/run.mjs', '--base-url', $BaseUrl, '--output-dir', $OutputDir)
    if ($RawPath) { $arguments += @('--raw', $RawPath) }
    if ($DepthRawPath) { $arguments += @('--depth-raw', $DepthRawPath) }
    if ($BrowserExecutable) { $arguments += @('--browser-executable', $BrowserExecutable) }
    if ($Cases) { $arguments += @('--cases', $Cases) }
    Invoke-WebChecked 'Web E2E' 'node' $arguments
} finally {
    if ($serverProcess -and -not $serverProcess.HasExited) { Stop-Process -Id $serverProcess.Id -Force }
    $env:NUMBA_DISABLE_JIT = $priorNumba
    Pop-Location
}
