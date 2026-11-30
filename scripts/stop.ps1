[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [int[]]$ProcessIds
)

$ErrorActionPreference = 'Stop'
foreach ($processId in $ProcessIds) {
    if ($processId -le 0 -or $processId -eq $PID) { throw "Refusing invalid/self process ID $processId." }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$processId" -ErrorAction SilentlyContinue
    if ($process) {
        & taskkill.exe /PID $processId /T /F | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Could not stop process tree rooted at $processId." }
        Write-Output "Stopped process tree $processId."
    } else {
        Write-Output "Process $processId is already stopped."
    }
}
