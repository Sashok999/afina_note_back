$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
function New-AfinaSecret {
    $buffer = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($buffer) } finally { $rng.Dispose() }
    return [BitConverter]::ToString($buffer).Replace('-', '')
}
if (-not (Test-Path .env)) {
    $values = (Get-Content .env.example) -replace '^JWT_SECRET=$', ("JWT_SECRET=" + (New-AfinaSecret))
    $values = $values -replace '^POSTGRES_PASSWORD=$', ("POSTGRES_PASSWORD=" + (New-AfinaSecret))
    Set-Content -Encoding ascii .env -Value $values
}
docker compose up -d --build --wait app
if ($LASTEXITCODE -ne 0) { throw 'Check Docker Desktop and docker compose logs app' }
$status = Invoke-RestMethod http://127.0.0.1:8000/health
Write-Host 'AfinaNote http://localhost:8000 | Swagger http://localhost:8000/docs'
if (-not $status.gigachatConfigured) {
    Write-Warning 'Set GIGACHAT_CREDENTIALS in .env and run this script again to enable AI.'
}

