$ErrorActionPreference = "Stop"

$port = 8765
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pidFile = Join-Path $root "data\server.pid"

$processIds = @()

if (Test-Path $pidFile) {
    $savedPid = Get-Content -Path $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($savedPid) {
        $processIds += [int]$savedPid
    }
}

$listeners = netstat -ano |
    Select-String "127\.0\.0\.1:$port\s+.*LISTENING" |
    ForEach-Object { ($_ -split "\s+")[-1] } |
    Sort-Object -Unique

foreach ($processId in $listeners) {
    $processIds += [int]$processId
}

$processIds | Sort-Object -Unique | ForEach-Object {
    Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue
}

if (Test-Path $pidFile) {
    Remove-Item -Path $pidFile -Force -ErrorAction SilentlyContinue
}

Write-Host "Financial dashboard stopped on port $port."
