param(
    [switch]$Demo,
    [switch]$NoBrowser,
    [ValidateRange(1, 65535)][int]$Port = 8800
)

$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '..')
$browserJob = $null
try {
    $python = '.\.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw 'Create .venv and install the backend first (see README.md).' }

    if (-not (Test-Path -LiteralPath 'web/dist/index.html')) {
        & "$PSScriptRoot/npm.ps1" --prefix web ci
        if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
        & "$PSScriptRoot/npm.ps1" --prefix web run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    }

    $db = if ($Demo) { 'data/demo/cvauto.db' } else { 'data/cvauto.db' }
    if (-not (Test-Path -LiteralPath $db)) {
        $command = if ($Demo) { 'seed-demo' } else { 'init-db' }
        & $python -m cvauto.cli $command --db $db
        if ($LASTEXITCODE -ne 0) { throw 'Database setup failed.' }
    }

    $token = & $python -c "from chatproxy_core.security import load_token; print(load_token('cvauto'))"
    if ($LASTEXITCODE -ne 0) { throw 'Could not load the workspace token.' }
    $origin = "http://127.0.0.1:$Port"
    $unlockUrl = "$origin/#token=$([uri]::EscapeDataString($token))"
    Write-Host "Open CV_Auto (keep this URL private): $unlockUrl"

    if (-not $NoBrowser) {
        $browserJob = Start-Job -ArgumentList "$origin/api/health", $unlockUrl, $token -ScriptBlock {
            param($HealthUrl, $UnlockUrl, $Token)
            $deadline = [DateTime]::UtcNow.AddSeconds(30)
            while ([DateTime]::UtcNow -lt $deadline) {
                try {
                    $health = Invoke-RestMethod -Uri $HealthUrl -Headers @{Authorization = "Bearer $Token"} -TimeoutSec 3 -ErrorAction Stop
                } catch {
                    Start-Sleep -Milliseconds 300
                    continue
                }
                if ($health.ok -eq $true) {
                    Start-Process $UnlockUrl
                    break
                }
            }
        }
    }

    & $python -m cvauto.cli serve --db $db --port $Port
    if ($LASTEXITCODE -ne 0) { throw "The server exited with code $LASTEXITCODE." }
} finally {
    if ($browserJob) { Remove-Job -Job $browserJob -Force }
    Pop-Location
}
