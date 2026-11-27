$ErrorActionPreference = 'Stop'
$base = Join-Path $PSScriptRoot 'base'
$expected = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'base-manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$actual = Get-ChildItem -LiteralPath $base -File -Recurse -Force |
    Where-Object { $_.Name -notmatch '^\.env($|\.)' } |
    ForEach-Object {
        [pscustomobject]@{
            Path = $_.FullName.Substring($base.Length + 1)
            Length = $_.Length
            SHA256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
        }
    }
$diff = Compare-Object $expected $actual -Property Path,Length,SHA256
if ($diff) {
    $diff | Format-Table
    throw 'Base inventory differs from the release manifest'
}
Write-Output "Verified $($expected.Count) base files (path, length, SHA-256)."
