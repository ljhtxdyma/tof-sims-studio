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
    # The two tracked Python files outside the product/test/script trees are
    # maintained source too; leaving them out let lint errors accumulate there.
    $extraSources = @(
        "cross-section/phi_cross_section_reference.py",
        "RAWHeaderViewer/raw_header_cli.py"
    )
    Invoke-Checked "compileall" $python @("-m", "compileall", "-q", "tof_sims_studio", "tests", "scripts") + $extraSources
    Invoke-Checked "ruff" $python @("-m", "ruff", "check", "tof_sims_studio", "tests", "scripts") + $extraSources
    Invoke-Checked "Web unit tests" "npm.cmd" @("run", "test:web:unit")

    # A numba cache written by a previous install path makes collection fail
    # ("no locator available for file ...\site-packages\napari\...") before any
    # test runs. Disabling the JIT for the gate keeps it runnable on such a
    # machine; nothing in the gate needs compiled numba kernels.
    if (-not $env:NUMBA_DISABLE_JIT) {
        $env:NUMBA_DISABLE_JIT = "1"
    }

    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"

    if ($SkipSlow) {
        Write-Warning "SkipSlow: the 35 real-data slow tests (Examples/ and cross-section/raw/) are excluded. CI green is not scientific parity evidence; run scripts/scientific_gate.py or quality.ps1 without -SkipSlow on a data-bearing machine before release."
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
