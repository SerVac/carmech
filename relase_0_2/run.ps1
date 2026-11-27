$ErrorActionPreference = 'Stop'
$composeArgs = @(
    '--env-file', (Join-Path $PSScriptRoot 'compose.defaults'),
    '-p', 'carmech-release-02',
    '-f', (Join-Path $PSScriptRoot 'base/docker-compose.yml'),
    '-f', (Join-Path $PSScriptRoot 'compose.release.yml')
)
docker compose @composeArgs @args
exit $LASTEXITCODE
