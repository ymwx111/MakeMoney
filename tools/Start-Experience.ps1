param(
    [int]$Port = 5183,
    [string]$StaticDirectory = '',
    [string]$RuntimeDirectory = '',
    [string]$PythonPath = ''
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$backend = Join-Path $repo 'backend'
if (-not $PythonPath) { $PythonPath = Join-Path $backend '.venv\Scripts\python.exe' }
if (-not $StaticDirectory) { $StaticDirectory = Join-Path $repo 'frontend\dist' }
if (-not $RuntimeDirectory) { $RuntimeDirectory = Join-Path $repo 'backend\data_cache\experience' }

if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) { throw 'Install the backend dependencies first.' }
if (-not (Test-Path -LiteralPath (Join-Path $StaticDirectory 'index.html') -PathType Leaf)) {
    throw 'Build the frontend, or pass -StaticDirectory with a completed Vite build.'
}
New-Item -ItemType Directory -Path $RuntimeDirectory -Force | Out-Null
$dataPath = (Resolve-Path -LiteralPath $RuntimeDirectory).Path
$staticPath = (Resolve-Path -LiteralPath $StaticDirectory).Path
$base = "http://127.0.0.1:$Port"
$healthy = & curl.exe --silent --noproxy '*' --max-time 2 --fail "$base/health"
if ($LASTEXITCODE -eq 0) { throw "Port $Port is already serving an application. Stop that instance or choose another port." }

$settings = @{
    APP_ENV = 'production'
    PREVIEW_RUNTIME_DIR = $dataPath
    DATABASE_URL = 'sqlite:///' + ((Join-Path $dataPath 'experience.db') -replace '\\','/')
    FRONTEND_DIST = $staticPath
}
$previous = @{}
foreach ($item in $settings.GetEnumerator()) {
    $previous[$item.Key] = [Environment]::GetEnvironmentVariable($item.Key, 'Process')
    [Environment]::SetEnvironmentVariable($item.Key, $item.Value, 'Process')
}
try {
    $server = Start-Process -FilePath $PythonPath -ArgumentList @(
        '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', $Port.ToString(), '--no-proxy-headers'
    ) -WorkingDirectory $backend -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $dataPath 'server.log') `
        -RedirectStandardError (Join-Path $dataPath 'server-error.log')
} finally {
    foreach ($item in $previous.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($item.Key, $item.Value, 'Process')
    }
}
for ($count = 0; $count -lt 30; $count++) {
    $health = & curl.exe --silent --noproxy '*' --max-time 2 --fail "$base/health"
    if ($LASTEXITCODE -eq 0 -and $health -match 'makemoney-backend') {
        Write-Output "MakeMoney experience is running at $base/ (PID $($server.Id))."
        exit 0
    }
    if ($server.HasExited) { break }
    Start-Sleep -Seconds 1
}
throw "Experience did not become ready. See $dataPath\server-error.log."
