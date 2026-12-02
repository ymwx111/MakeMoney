param([switch]$Dev)

$ErrorActionPreference = 'Stop'
$uv = (Get-Command uv -CommandType Application -ErrorAction SilentlyContinue).Source
if (-not $uv) {
    $uv = Join-Path $env:USERPROFILE '.local/bin/uv.exe'
    if (-not (Test-Path -LiteralPath $uv -PathType Leaf)) { throw 'Install uv and make it available on PATH.' }
}
$npm = (Get-Command npm.cmd -CommandType Application).Source
$backendDirectory = Join-Path $PSScriptRoot 'backend'
$frontendDirectory = Join-Path $PSScriptRoot 'frontend'
$backendArgs = @('run', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000', '--no-proxy-headers')
if ($Dev) { $backendArgs += '--reload' }

$previousMode = $env:APP_ENV
try {
    $env:APP_ENV = if ($Dev) { 'development' } else { 'production' }
    $backend = Start-Process -FilePath $uv -ArgumentList $backendArgs -WorkingDirectory $backendDirectory -WindowStyle Hidden -PassThru
} finally {
    $env:APP_ENV = $previousMode
}

$frontend = Start-Process -FilePath $npm -ArgumentList @('run', 'dev', '--', '--host', '127.0.0.1') -WorkingDirectory $frontendDirectory -WindowStyle Hidden -PassThru
Write-Host "Started backend (PID $($backend.Id)) and frontend (PID $($frontend.Id)). Open http://127.0.0.1:5173." -ForegroundColor Green
