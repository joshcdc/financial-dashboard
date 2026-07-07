$ErrorActionPreference = "Stop"

$port = 8765
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$dataDir = Join-Path $root "data"
$pidFile = Join-Path $dataDir "server.pid"

New-Item -ItemType Directory -Force -Path $dataDir | Out-Null

$listeners = netstat -ano |
    Select-String "127\.0\.0\.1:$port\s+.*LISTENING" |
    ForEach-Object { ($_ -split "\s+")[-1] } |
    Sort-Object -Unique

foreach ($processId in $listeners) {
    Stop-Process -Id ([int]$processId) -Force -ErrorAction SilentlyContinue
}

Set-Location $root
$PID | Set-Content -Path $pidFile

Write-Host "Financial dashboard started at http://127.0.0.1:$port"
Write-Host "Process ID: $PID"
Write-Host "Press Ctrl+C in this window to stop, or run stop.cmd from another window."
python -m app.server --host 127.0.0.1 --port $port
