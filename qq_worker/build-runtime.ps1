[CmdletBinding()]
param([string]$Output)

$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot '..\scripts\build_qq_runtime.py'
$arguments = if ($Output) { @('--output', $Output) } else { @() }
& python $script @arguments
if ($LASTEXITCODE -ne 0) { throw 'QQ runtime build failed' }
