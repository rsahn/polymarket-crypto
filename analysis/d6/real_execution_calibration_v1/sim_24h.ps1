param([double]$Hours = 24, [string]$OutputDirectory = "")
$ErrorActionPreference = "Stop"
$RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "../../..")).Path
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $RepoDir ("runtime/paper_" + (Get-Date -Format "yyyyMMdd_HHmmss"))
}
Set-Location -LiteralPath $RepoDir
python -m analysis.d6.real_execution_calibration_v1.paper_24h --hours $Hours --directory $OutputDirectory
exit $LASTEXITCODE
