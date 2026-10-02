param(
    [switch]$WithPlugins,
    [switch]$SkipPluginProbe
)

$ErrorActionPreference = "Stop"

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$venvRoot = Join-Path $repoRoot ".venv"
$python = Join-Path $venvRoot "Scripts\python.exe"

function Invoke-Checked {
    param(
        [string]$Label,
        [string]$FilePath,
        [string[]]$Arguments
    )

    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed with exit code $LASTEXITCODE"
    }
}

Push-Location $repoRoot
try {
    if (-not (Test-Path $python)) {
        Invoke-Checked "venv creation" "python" @("-m", "venv", $venvRoot)
    }

    Invoke-Checked "pip bootstrap" $python @("-m", "pip", "install", "--upgrade", "pip")
    # The desktop launcher runs the source tree.  Install the same tree in
    # editable mode so commands launched from any working directory cannot
    # fall back to an older wheel left in site-packages.
    Invoke-Checked "remove stale package" $python @(
        "-m", "pip", "uninstall", "--yes", "tof-sims-studio"
    )
    $installTarget = if ($WithPlugins) { ".[plugins,dev]" } else { ".[dev]" }
    Invoke-Checked "editable package install" $python @(
        "-m", "pip", "install", "--upgrade", "-e", $installTarget
    )
    Invoke-Checked "dependency check" $python @("-m", "pip", "check")

    if ($WithPlugins -and -not $SkipPluginProbe) {
        Invoke-Checked "plugin probe" $python @("-m", "tof_sims_studio.cli", "plugins", "--json")
    }
} finally {
    Pop-Location
}
