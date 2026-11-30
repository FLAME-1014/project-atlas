[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [switch]$SkipFrontend,
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Backend = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'

function Require-Command([string]$Name, [string]$Hint) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "Missing prerequisite '$Name'. $Hint"
    }
}

Require-Command 'uv' 'Install uv and add it to PATH.'
if (-not $SkipFrontend) { Require-Command 'node' 'Install Node.js 22 or newer.'; Require-Command 'npm' 'Install npm with Node.js.' }
$pythonPath = (& uv python find 3.12).Trim()
if ($LASTEXITCODE -ne 0) { throw 'uv could not locate Python 3.12.' }
if (-not $pythonPath -or -not (Test-Path -LiteralPath $pythonPath)) { throw 'Python 3.12 is required; install it with uv python install 3.12.' }
$pythonVersion = (& $pythonPath -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 could not start.' }
if ($pythonVersion -ne '3.12') { throw "Python 3.12 is required; found $pythonVersion" }
if (-not $SkipFrontend) {
    $nodeMajor = [int]((& node --version).Trim().TrimStart('v').Split('.')[0])
    if ($nodeMajor -lt 22) { throw "Node.js 22 or newer is required; found Node $nodeMajor" }
}
if ($CheckOnly) { Write-Output "Prerequisites OK: Python $pythonVersion, uv, $(if ($SkipFrontend) { 'frontend skipped' } else { 'Node/npm' })"; exit 0 }

Push-Location $Backend
try { & uv sync --locked; if ($LASTEXITCODE -ne 0) { throw 'uv sync --locked failed.' } } finally { Pop-Location }
if (-not $SkipFrontend) {
    Push-Location $Frontend
    try {
        & npm ci
        if ($LASTEXITCODE -ne 0) { throw 'npm ci failed.' }
        if (-not $SkipBuild) { & npm run build; if ($LASTEXITCODE -ne 0) { throw 'npm run build failed.' } }
    } finally { Pop-Location }
}
Write-Output "ATLAS v0.1.0 installed in $Root"
