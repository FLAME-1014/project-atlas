[CmdletBinding()]
param(
    [int]$ApiPort = 8765,
    [int]$WebPort = 5173,
    [string]$Database = '',
    [switch]$CheckOnly,
    [switch]$DevFrontend
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Backend = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'
$LogDir = Join-Path $Root '.cache\logs'
$Database = if (-not $Database) { Join-Path $Root 'data\harbor-town.sqlite3' } else { [IO.Path]::GetFullPath($Database) }
if (-not ([System.Net.IPAddress]::Parse('127.0.0.1').ToString() -eq '127.0.0.1')) { throw 'Refusing non-loopback binding.' }
if ($ApiPort -lt 1024 -or $ApiPort -gt 65535 -or $WebPort -lt 1024 -or $WebPort -gt 65535) { throw 'Ports must be between 1024 and 65535.' }
if ($ApiPort -eq $WebPort) { throw 'API and web ports must be different.' }
if ($DevFrontend -and $ApiPort -ne 8765) { throw 'Vite proxy targets API port 8765; use the default API port with -DevFrontend.' }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'uv is required; run scripts\install.ps1 first.' }
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw 'npm is required; run scripts\install.ps1 first.' }
if ([IO.Path]::GetFileName($Database) -match '^acceptance.*\.sqlite3(?:-wal|-shm)?$') { throw 'Refusing to use an acceptance database as the live application database.' }
if (-not $DevFrontend -and -not (Test-Path -LiteralPath (Join-Path $Frontend 'dist\index.html'))) { throw 'Production frontend is not built; run scripts\install.ps1 or use -DevFrontend.' }
$previousDatabase = $env:ATLAS_DB
$env:ATLAS_DB = $Database
try {
    if (Test-Path -LiteralPath $Database) {
        Push-Location $Backend
        try { & uv run --locked atlas db inspect --database $Database | Out-Null } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { throw 'atlas db inspect returned a failure code.' }
    } elseif (-not $CheckOnly) {
        New-Item -ItemType Directory -Force -Path (Split-Path $Database) | Out-Null
        Push-Location $Backend
        try { & uv run --locked python -c "import os; from atlas.runtime import Runtime; Runtime(os.environ['ATLAS_DB']).close()" } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { throw 'ATLAS could not initialize the configured database.' }
    }
} catch {
    throw "Database validation failed; services were not started. $($_.Exception.Message)"
} finally {
    if ($null -eq $previousDatabase) { Remove-Item Env:ATLAS_DB -ErrorAction SilentlyContinue } else { $env:ATLAS_DB = $previousDatabase }
}
if ($CheckOnly) { Write-Output "Start configuration OK: API 127.0.0.1:$ApiPort, web 127.0.0.1:$WebPort, database $Database"; exit 0 }
$portSet = if ($DevFrontend) { @($ApiPort,$WebPort) } else { @($ApiPort) }
$portOwners = Get-NetTCPConnection -State Listen -LocalPort $portSet -ErrorAction SilentlyContinue
if ($portOwners) { throw "A listener already owns port $($portOwners[0].LocalPort); no service was started." }
New-Item -ItemType Directory -Force -Path $LogDir, (Split-Path $Database) | Out-Null
$ErrorActionPreference = 'Stop'
$python = Join-Path $Backend '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Backend environment is missing; run scripts\install.ps1 first.' }
$apiLog = Join-Path $LogDir 'api.log'
$apiErrorLog = Join-Path $LogDir 'api.error.log'
$webLog = Join-Path $LogDir 'web.log'
$webErrorLog = Join-Path $LogDir 'web.error.log'
$env:ATLAS_DB = [IO.Path]::GetFullPath($Database)
$api = Start-Process -FilePath $python -ArgumentList @('-m','uvicorn','atlas.api:create_app','--factory','--host','127.0.0.1','--port',"$ApiPort") -WorkingDirectory $Backend -WindowStyle Hidden -RedirectStandardOutput $apiLog -RedirectStandardError $apiErrorLog -PassThru
$web = $null
try {
    if ($DevFrontend) {
        $deadline = (Get-Date).AddSeconds(30)
        do {
            if ($api.HasExited) { throw "API process exited during startup; see $apiErrorLog" }
            try { $health = Invoke-RestMethod -Uri "http://127.0.0.1:$ApiPort/healthz" -TimeoutSec 1 } catch { Start-Sleep -Milliseconds 250; continue }
            if ($health.status -eq 'ok') { break }
            Start-Sleep -Milliseconds 250
        } while ((Get-Date) -lt $deadline)
        if (-not $health -or $health.status -ne 'ok') { throw "API did not become healthy; see $apiLog and $apiErrorLog" }
        $nodeCommand = Get-Command node
        $node = if ($nodeCommand.Source) { $nodeCommand.Source } else { $nodeCommand.Definition }
        $vite = Join-Path $Frontend 'node_modules\vite\bin\vite.js'
        if (-not (Test-Path -LiteralPath $vite)) { throw 'Frontend dependencies are missing; run scripts\install.ps1 first.' }
        $web = Start-Process -FilePath $node -ArgumentList @($vite,'--host','127.0.0.1','--port',"$WebPort") -WorkingDirectory $Frontend -WindowStyle Hidden -RedirectStandardOutput $webLog -RedirectStandardError $webErrorLog -PassThru
        try {
            $webHealth = $null
            $deadline = (Get-Date).AddSeconds(30)
            do {
                if ($web.HasExited) { throw "Vite process exited during startup; see $webErrorLog" }
                try { $webHealth = Invoke-WebRequest -Uri "http://127.0.0.1:$WebPort" -TimeoutSec 1 } catch { Start-Sleep -Milliseconds 250; continue }
                if ($webHealth.StatusCode -eq 200) { break }
                Start-Sleep -Milliseconds 250
            } while ((Get-Date) -lt $deadline)
            if (-not $webHealth -or $webHealth.StatusCode -ne 200) { throw "Vite did not become healthy; see $webLog and $webErrorLog" }
        } catch {
            Stop-Process -Id $web.Id -Force -ErrorAction SilentlyContinue
            throw
        }
    } else {
        $health = $null
        $deadline = (Get-Date).AddSeconds(30)
        do {
            if ($api.HasExited) { throw "API process exited during startup; see $apiErrorLog" }
            try { $health = Invoke-RestMethod -Uri "http://127.0.0.1:$ApiPort/healthz" -TimeoutSec 1 } catch { Start-Sleep -Milliseconds 250; continue }
            if ($health.status -eq 'ok') { break }
            Start-Sleep -Milliseconds 250
        } while ((Get-Date) -lt $deadline)
        if (-not $health -or $health.status -ne 'ok') { throw "API did not become healthy; see $apiLog and $apiErrorLog" }
    }
} catch {
    & taskkill.exe /PID $api.Id /T /F | Out-Null
    if ($null -ne $web -and -not $web.HasExited) { & taskkill.exe /PID $web.Id /T /F | Out-Null }
    throw
} finally {
    if ($null -eq $previousDatabase) { Remove-Item Env:ATLAS_DB -ErrorAction SilentlyContinue } else { $env:ATLAS_DB = $previousDatabase }
}
if ($DevFrontend) {
    Write-Output "API PID $($api.Id): http://127.0.0.1:$ApiPort"
    Write-Output "Vite PID $($web.Id): http://127.0.0.1:$WebPort"
    Write-Output ".\scripts\stop.ps1 -ProcessIds $($api.Id),$($web.Id)"
} else {
    Write-Output "Frontend: http://127.0.0.1:$ApiPort"
    Write-Output "API PID $($api.Id)"
    Write-Output ".\scripts\stop.ps1 -ProcessIds $($api.Id)"
}
Write-Output "Logs: $LogDir"
