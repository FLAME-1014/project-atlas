[CmdletBinding()]
param(
    [string]$Database = '',
    [string]$Destination = '',
    [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not $Database) { $Database = Join-Path $Root 'data\harbor-town.sqlite3' }
if (-not $Destination) { $Destination = Join-Path $Root ("data\harbor-town-backup-{0}.sqlite3" -f (Get-Date -Format 'yyyyMMdd-HHmmss')) }
$Database = [IO.Path]::GetFullPath($Database)
$Destination = [IO.Path]::GetFullPath($Destination)
if ($Database -eq $Destination) { throw 'Backup destination must differ from source.' }
if (-not (Test-Path -LiteralPath $Database -PathType Leaf)) { throw "SQLite source not found: $Database" }
if (Test-Path -LiteralPath $Destination) { throw "Refusing to overwrite existing backup: $Destination" }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'uv is required; run scripts\install.ps1 first.' }
if ($CheckOnly) { Write-Output "Backup configuration OK: $Database -> $Destination"; exit 0 }
Push-Location (Join-Path $Root 'backend')
try {
    & uv run --locked atlas db backup --database $Database $Destination
    if ($LASTEXITCODE -ne 0) { throw 'ATLAS SQLite backup failed.' }
} finally { Pop-Location }
