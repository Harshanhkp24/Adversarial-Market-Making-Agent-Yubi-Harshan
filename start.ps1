$ErrorActionPreference = 'Stop'

# Build the image, run tests and tournament to completion, then open the dashboard.
docker build -t yubi-mm .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

docker run --rm yubi-mm
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$existing = docker ps -aq --filter 'name=^yubi-mm-desk$'
if ($existing) {
    docker rm -f yubi-mm-desk | Out-Null
}
docker run -d --name yubi-mm-desk --rm -p 8765:8765 yubi-mm python run_ui.py --host 0.0.0.0 --no-browser
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$url = 'http://127.0.0.1:8765/'
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    try {
        Invoke-WebRequest -Uri $url -TimeoutSec 2 | Out-Null
        Start-Process $url
        Write-Host "Yubi dashboard opened at $url"
        exit 0
    } catch {
        Start-Sleep -Seconds 1
    }
}
Write-Error "Container started, but the dashboard did not respond at $url. Check: docker logs yubi-mm-desk"
exit 1
