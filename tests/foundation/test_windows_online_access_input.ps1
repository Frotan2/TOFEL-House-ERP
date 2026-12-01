$ErrorActionPreference = 'Stop'
$path = Join-Path $PSScriptRoot '../../tools/release/windows/Online Access Setup.ps1'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'Connector script syntax error.' }
$fn = $ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Get-PastedTunnelToken'}, $true)
if (-not $fn) { throw 'Input parser missing.' }
. ([scriptblock]::Create($fn.Extent.Text))
$sample = 'abcDEF_123+456/789=='
foreach ($inputValue in @($sample, "cloudflared.exe service install $sample", "cloudflared service install $sample", ".\cloudflared.exe service install $sample")) {
    if ((Get-PastedTunnelToken $inputValue) -cne $sample) { throw 'Valid input refused.' }
}
foreach ($inputValue in @("cloudflared.exe service install $sample; whoami", "cloudflared.exe service install $sample --extra", "powershell.exe $sample", ("cloudflared.exe service install $sample" + [Environment]::NewLine + 'whoami'))) {
    if (Get-PastedTunnelToken $inputValue) { throw 'Unexpected command accepted.' }
}
Write-Host 'Connector input parser accepted only fixed command or bare token.'
