param(
    [switch]$SkipSlow
)

$ErrorActionPreference = "Stop"

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (Test-Path $venvPython) {
    $python = $venvPython
} else {
    $python = "python"
}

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
    $validationRoot = Join-Path $repoRoot ".validation"
    if (-not (Test-Path $validationRoot)) {
        New-Item -ItemType Directory -Path $validationRoot | Out-Null
    }

    Invoke-Checked "repository boundaries" $python @("scripts/repository_guard.py")
    Invoke-Checked "compileall" $python @("-m", "compileall", "-q", "tof_sims_studio", "tests", "scripts")
    Invoke-Checked "ruff" $python @("-m", "ruff", "check", "tof_sims_studio", "tests", "scripts")
    Invoke-Checked "Web unit tests" "npm.cmd" @("run", "test:web:unit")

    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"

    if ($SkipSlow) {
        Invoke-Checked "pytest" $python @(
            "-m", "pytest", "-q", "-m", "not slow", "--basetemp", ".validation\pytest_quality_tmp"
        )
    } else {
        Invoke-Checked "pytest" $python @(
            "-m", "pytest", "-q", "--basetemp", ".validation\pytest_quality_tmp"
        )
    }
} finally {
    Pop-Location
}
