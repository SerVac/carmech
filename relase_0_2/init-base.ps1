$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$run = Join-Path $PSScriptRoot 'run.ps1'

function Invoke-ReleaseCompose {
    & $run @args
    if ($LASTEXITCODE -ne 0) { throw "Compose failed ($LASTEXITCODE)" }
}

Invoke-ReleaseCompose config --quiet
Invoke-ReleaseCompose up -d app
Invoke-ReleaseCompose run --rm app alembic upgrade head
$import = Invoke-ReleaseCompose run --rm app python -m kb import
$import | Write-Host
$version = [regex]::Match(($import -join "`n"), 'Imported (corpus-[a-zA-Z0-9_-]+);').Groups[1].Value
if (-not $version) { throw 'Corpus revision missing from import output' }

$sql = @"
SELECT f.id
FROM fragments f
JOIN pages p ON p.id = f.page_id
JOIN documents d ON d.id = p.document_id
JOIN corpus_versions v ON v.id = d.corpus_version_id
WHERE v.name = '$version'
  AND d.relative_path LIKE '%zmz-40904-40905_rk_2025.pdf'
  AND p.pdf_page = 169
  AND regexp_replace(f.text, '[[:space:]]+', ' ', 'g') LIKE '%95,5 мм%'
ORDER BY f.ordinal
LIMIT 1;
"@
$user = if ($env:POSTGRES_USER) { $env:POSTGRES_USER } else { 'kb' }
$database = if ($env:POSTGRES_DB) { $env:POSTGRES_DB } else { 'knowledge_base' }
$fragment = (Invoke-ReleaseCompose exec -T postgres psql -XAt -U $user -d $database -c $sql | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not ($fragment -as [guid])) { throw 'Control fragment missing' }
$checks = ConvertTo-Json -InputObject @(@{
    engine_model = 'ЗМЗ-40904.10'
    text = 'поршни номинального диаметра 95,5 мм'
    expected_fragment_id = $fragment
})
$path = Join-Path $PSScriptRoot 'control/activation.json'
[IO.File]::WriteAllText($path, $checks, [Text.UTF8Encoding]::new($false))
Invoke-ReleaseCompose run --rm app python -m kb index --version $version --activate --control-checks /checks/activation.json
