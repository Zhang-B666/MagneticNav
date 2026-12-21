# Only completed disposable test sandboxes, never an experiment workspace.
[CmdletBinding(SupportsShouldProcess)]
param([ValidateRange(0,3650)][int]$Days=7)
$ErrorActionPreference = 'Stop'
$base = Join-Path $PSScriptRoot 'output'
if (-not (Test-Path -LiteralPath $base -PathType Container)) { return }
$base = (Resolve-Path -LiteralPath $base).ProviderPath
$link = [IO.FileAttributes]::ReparsePoint
if ((Get-Item -LiteralPath $base).Attributes -band $link) { return }
foreach ($run in Get-ChildItem -LiteralPath $base -Directory) {
    if ($run.Name -notmatch '^qa_r[0-9]+(_[a-z]+)?$' -or ($run.Attributes -band $link)) { continue }
    $path = Join-Path $run.FullName 'scratch'
    if (-not (Test-Path -LiteralPath $path -PathType Container)) { continue }
    $root = Get-Item -LiteralPath $path
    if (($root.Attributes -band $link) -or $root.Parent.FullName -ne $run.FullName -or $run.Parent.FullName -ne $base) { continue }
    if ((Resolve-Path -LiteralPath $path).ProviderPath -ne $path) { continue }
    $tag = Join-Path $path '.r19-qa'
    if (-not (Test-Path -LiteralPath $tag -PathType Leaf)) { continue }
    $marker = Get-Item -LiteralPath $tag -Force
    if (($marker.Attributes -band $link) -or $marker.LastWriteTime -gt (Get-Date).AddDays(-$Days)) { continue }
    if ((Get-Content -LiteralPath $tag -Raw).Trim() -cne 'aeromag:qa-scratch:v1:complete') { continue }
    $files = @(Get-ChildItem -LiteralPath $path -Recurse -Force)
    if ($files | Where-Object { ($_.Attributes -band $link) -or -not $_.FullName.StartsWith($path+'\',[StringComparison]::OrdinalIgnoreCase) -or $_.LastWriteTime -gt $marker.LastWriteTime }) { continue }
    if ($PSCmdlet.ShouldProcess($path,'Remove completed simulation test scratch data')) {
        $bytes = ($files | Where-Object { -not $_.PSIsContainer } | Measure-Object Length -Sum).Sum
        Remove-Item -LiteralPath $path -Recurse -Force
        Write-Verbose "Removed $bytes bytes of QA files in $path"
    }
}
