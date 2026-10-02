<#
.SYNOPSIS
    End-to-end GUI smoke for TOF-SIMS Studio.

.DESCRIPTION
    Boots the Qt workbench, loads a real RAW, switches through every view,
    constructs the napari canvas with a real ion image, and (where the
    platform allows) captures a screenshot, round-trips a 3D camera preset
    and records a short turntable animation.

    Default uses a native window on a GPU Windows machine. Use -Headless
    for offscreen automation; that mode does not validate GPU rendering.

.PARAMETER Raw
    RAW file to load. Defaults to Examples\009_TOF_Pos_Sample_led-Sapphire.raw.

.PARAMETER Out
    Output directory for the JSON report and artifacts.
    Defaults to .validation\smoke_gui.

.PARAMETER Headless
    Force the offscreen Qt platform (CI / no display). Default uses the real
    windowing platform so a display machine exercises the GL legs too.

.PARAMETER TimeoutSeconds
    Hard wall-clock cap. The smoke auto-exits, but this guards against a
    napari/vispy GL hang on a misconfigured machine.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\smoke_gui.ps1
    # Real-window run on a GPU machine for visual confirmation.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\smoke_gui.ps1 -Headless
    # Headless CI run (GL legs degrade gracefully).
#>
[CmdletBinding()]
param(
    [string]$Raw = "",
    [string]$Out = "",
    [switch]$Headless,
    [int]$TimeoutSeconds = 300
)

$ErrorActionPreference = "Stop"
Set-Location -Path (Resolve-Path (Join-Path $PSScriptRoot ".."))

$env:QT_API = "pyside6"
if ($Headless) {
    $env:QT_QPA_PLATFORM = "offscreen"
} else {
    Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue
}

$python = Join-Path (Get-Location) ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    $python = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $python) {
        Write-Error "python not found and no .venv\Scripts\python.exe"
        exit 2
    }
}

function ConvertTo-NativeArgument {
    param([string]$Value)
    # Start-Process joins ArgumentList into a Windows command line. Escape
    # embedded quotes and terminal backslashes before enclosing each value.
    $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

$smokeArguments = @("scripts\smoke_gui.py")
if ($Raw) { $smokeArguments += @("--raw", $Raw) }
if ($Out) { $smokeArguments += @("--out", $Out) }
if ($Headless) { $smokeArguments += "--headless" }
$smokeCommandLine = ($smokeArguments | ForEach-Object { ConvertTo-NativeArgument $_ }) -join ' '

Write-Host "Running: $python $smokeCommandLine"
Write-Host "Headless: $([bool]$Headless)"
Write-Host "Timeout: ${TimeoutSeconds}s"

$process = Start-Process -FilePath $python `
    -ArgumentList $smokeCommandLine `
    -WindowStyle Hidden `
    -PassThru

if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
    Write-Warning "Smoke exceeded ${TimeoutSeconds}s; terminating."
    try { $process.Kill() } catch { }
    exit 3
}

$code = $process.ExitCode
if ($code -eq 0) {
    Write-Host "SMOKE PASS (offscreen-capable steps)" -ForegroundColor Green
} else {
    Write-Host "SMOKE EXIT CODE: $code" -ForegroundColor Yellow
}
exit $code
