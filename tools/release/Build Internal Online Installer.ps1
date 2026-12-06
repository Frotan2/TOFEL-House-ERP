# Internal distribution only: exact CI-qualified factory payload, no update grant.
param(
    [Parameter(Mandatory=$true)][string]$FactorySetup,
    [Parameter(Mandatory=$true)][string]$SourceRevision,
    [Parameter(Mandatory=$true)][string]$OutputExe
)
$ErrorActionPreference = 'Stop'
if ($SourceRevision -cnotmatch '^[a-f0-9]{40}$') { throw 'Exact source revision required.' }
$factory = Get-Item -LiteralPath $FactorySetup
if ($factory.PSIsContainer -or ($factory.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    $factory.Length -lt 1 -or $factory.Length -ge 2147483648) { throw 'Invalid factory package.' }
$output = [IO.Path]::GetFullPath($OutputExe)
if ([IO.Path]::GetExtension($output) -ine '.exe' -or
    (Test-Path -LiteralPath $output) -or (Test-Path -LiteralPath ($output + '.sha256'))) {
    throw 'Choose a new EXE output. Existing release assets are never overwritten.'
}
$hash = (Get-FileHash -LiteralPath $factory.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
$tag = 'internal-setup-' + $SourceRevision.Substring(0,12)
$uri = 'https://github.com/Frotan2/TOFEL-House-ERP/releases/download/' + $tag + '/TOEFL-House-ERP-Setup.exe'
$staging = Join-Path (Split-Path -Parent $output) ('.internal-online-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($staging)
try {
    $plan = Join-Path $staging 'online-plan.txt'
    [IO.File]::WriteAllText($plan, ((@('TH_INTERNAL_ONLINE_PLAN_V1', $uri, $hash,
        [string]$factory.Length, 'INTERNAL_UNSIGNED') -join [Environment]::NewLine) +
        [Environment]::NewLine), (New-Object System.Text.UTF8Encoding($false)))
    $source = Join-Path $PSScriptRoot 'windows\OnlineSetup.cs'
    $csc = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    $exe = Join-Path $staging 'online.exe'
    $icon = Join-Path $PSScriptRoot '..\..\product\windows\toefl-house.ico'
    & $csc /nologo /target:winexe /platform:x64 /define:INTERNAL_ONLINE_SETUP ("/out:" + $exe) /reference:System.Windows.Forms.dll /reference:System.Drawing.dll ('/resource:' + $plan + ',TOEFLHouse.OnlinePlan') ('/win32icon:' + $icon) $source
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $exe -PathType Leaf) -or (Get-Item -LiteralPath $exe).Length -gt 20MB) {
        throw 'Internal online bootstrap build failed.'
    }
    $sidecar = Join-Path $staging 'online.sha256'
    [IO.File]::WriteAllText($sidecar, ((Get-FileHash -LiteralPath $exe).Hash.ToLowerInvariant() +
        '  ' + [IO.Path]::GetFileName($output) + [Environment]::NewLine))
    [IO.File]::Move($exe, $output)
    try { [IO.File]::Move($sidecar, $output + '.sha256') }
    catch { [IO.File]::Move($output, $exe); throw }
    Write-Host ('Internal online installer built: ' + $output)
} finally {
    if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
}
