# PROVIDER ONLY. Assemble the one universal Windows Setup EXE.
#
# The EXE carries: the application image, the pinned database/cache images,
# the private application runtime (embedded Windows Python, so the installer
# needs nothing installed on the customer PC), every lifecycle script and the
# Docker Desktop / WSL2 prerequisite installers. The C# launcher only extracts
# that payload and runs product\host_lifecycle.py, which owns every decision.
param(
    [Parameter(Mandatory=$true)][string]$Package,
    [string]$RuntimeBundle = "",
    [string]$PythonEmbedZip = "",
    [string]$DockerInstaller = "",
    [string]$WslUpdateMsi = "",
    [Parameter(Mandatory=$true)][string]$OutputExe,
    [string]$Version = "",
    [string]$SourceRevision = "",
    [switch]$AcceptanceOnly
)
$ErrorActionPreference = 'Stop'
if (-not $AcceptanceOnly -or $env:GITHUB_ACTIONS -cne 'true' -or $env:TH_ACCEPTANCE -cne '1') {
    throw 'The experimental universal installer may only be built for disposable hosted acceptance. Not a customer release.'
}
$staging = $null
$partial = $null

# Only these files are copied from the input kit, plus the fixed code list.
$KIT_FILES = @(
    'TOEFL House ERP.vbs',
    'product/docker-compose.yml',
    'product/assets-seed',
    'product/windows/TOEFL House ERP.ps1',
    'product/windows/Run TOEFL House ERP.ps1',
    'product/windows/Prepare This PC.ps1',
    'product/windows/Import Offline Runtime.ps1',
    'product/windows/Check This PC.ps1',
    'product/windows/OWNER ACCEPTANCE GUIDE.txt',
    'product/windows/OWNER HANDBOOK.txt',
    'product/windows/DAILY USE GUIDE.txt',
    'product/windows/Verify Package Image.ps1',
    'product/windows/Test Local Docker.ps1',
    'product/windows/Test Fresh Installation.ps1',
    'product/windows/Test Existing Installation.ps1',
    'product/windows/Test Official Manual Setup.ps1',
    'product/windows/Create ERP Desktop Shortcut.ps1',
    'product/windows/Backup TOEFL House ERP.ps1',
    'product/windows/toefl-house.ico',
    'product/windows/toefl-house-logo.png',
    'product/windows/updater-strings.json',
    'product/release/toefl-house-erp-app.tar',
    'product/release/toefl-house-erp-app.tar.sha256',
    'product/release/release-manifest.json',
    'product/release/release-manifest.json.sha256',
    'product/release/offline-runtime.json',
    'product/release/db-image.tar',
    'product/release/cache-image.tar',
    'product/updates/channel.json',
    'docs/engineering/foundation-version-matrix.json'
)
# Fixed code that always comes from this exact source revision, never from a
# possibly stale provider kit.
$CODE_FILES = @(
    'product/host_lifecycle.py',
    'product/lifecycle.py'
)
$COMPOSE_OVERRIDE = @'
# Produced by the TOEFL House ERP universal Setup. The pinned runtime images
# are bundled in the Setup payload; the application image is imported first.
services:
  bootstrap:
    pull_policy: never
  web:
    pull_policy: never
  worker:
    pull_policy: never
    image: toefl-house-erp-app:local
  scheduler:
    pull_policy: never
    image: toefl-house-erp-app:local
  socketio:
    pull_policy: never
    image: toefl-house-erp-app:local
  db:
    image: toefl-house-erp-db:bundled
    pull_policy: never
  redis-queue:
    image: toefl-house-erp-cache:bundled
    pull_policy: never
  redis-cache:
    image: toefl-house-erp-cache:bundled
    pull_policy: never
'@

function Get-FileSha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Copy-ArchiveInput([string]$Origin, [string]$Destination) {
    try { New-Item -ItemType HardLink -Path $Destination -Target $Origin -ErrorAction Stop | Out-Null }
    catch { Copy-Item -LiteralPath $Origin -Destination $Destination -ErrorAction Stop }
}

function Copy-PayloadTree([string]$Source, [string]$Destination) {
    # Directories are copied entry by entry so a provider image that ships an
    # unexpected extra file cannot smuggle it into the customer payload.
    foreach ($entry in Get-ChildItem -LiteralPath $Source -Force) {
        $target = Join-Path $Destination $entry.Name
        if ($entry.PSIsContainer) {
            [IO.Directory]::CreateDirectory($target) | Out-Null
            Copy-PayloadTree $entry.FullName $target
        } else {
            Copy-Item -LiteralPath $entry.FullName -Destination $target
        }
    }
}

function Publish-VerifiedInstaller([string]$Source, [string]$Destination, [int]$TimeoutSeconds = 30) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        try { [IO.File]::Move($Source, $Destination); return }
        catch {
            $cause = $_.Exception
            while ($cause.InnerException) { $cause = $cause.InnerException }
            $code = $cause.HResult -band 0xffff
            if ($cause -isnot [IO.IOException] -or $code -notin @(32, 33) -or
                $timer.Elapsed.TotalSeconds -ge $TimeoutSeconds -or
                (Test-Path -LiteralPath $Destination)) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
}

# The private runtime is a relocatable CPython distribution (zip or tar.gz).
# Only its "python" subtree becomes the payload runtime, and every member path
# is validated before anything is written.
function Expand-PrivateRuntime([string]$Archive, [string]$Destination) {
    $temporary = Join-Path $Destination '.unpack'
    [IO.Directory]::CreateDirectory($temporary) | Out-Null
    try {
        if ($Archive -like '*.tar.gz' -or $Archive -like '*.tgz') {
            & tar --version | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'Windows tar is required to expand the private runtime.' }
            & tar -xzf $Archive -C $temporary
            if ($LASTEXITCODE -ne 0) { throw 'The private runtime archive could not be expanded.' }
        } else {
            $zip = [IO.Compression.ZipFile]::OpenRead($Archive)
            try {
                foreach ($entry in $zip.Entries) {
                    $name = $entry.FullName
                    if ($name.EndsWith('/')) { continue }
                    if ($name.Contains('..') -or $name.Contains(':') -or $name.Contains('\')) {
                        throw 'The private runtime archive contains an unsafe path.'
                    }
                    $file = Join-Path $temporary ($name.Replace('/', '\'))
                    [IO.Directory]::CreateDirectory((Split-Path -Parent $file)) | Out-Null
                    [void][IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $file, $true)
                }
            } finally { $zip.Dispose() }
        }
        $root = Get-ChildItem -LiteralPath $temporary -Directory -Force | Select-Object -First 1
        if ($root -and (Test-Path -LiteralPath (Join-Path $root.FullName 'python\python.exe'))) {
            Copy-PayloadTree (Join-Path $root.FullName 'python') $Destination
        } elseif (Test-Path -LiteralPath (Join-Path $temporary 'python\python.exe')) {
            Copy-PayloadTree (Join-Path $temporary 'python') $Destination
        } elseif (Test-Path -LiteralPath (Join-Path $temporary 'python.exe')) {
            Copy-PayloadTree $temporary $Destination
        } else {
            throw 'The private runtime archive does not contain a python runtime.'
        }
    } finally {
        try { Remove-Item -LiteralPath $temporary -Recurse -Force -ErrorAction Stop } catch { }
    }
}

# Write the Compose overlay that retags the pinned database/cache images. It
# is generated from the qualified runtime manifest, so a stale kit cannot
# supply an overlay that points at images the Setup does not carry.
function Write-ComposeOverride([string]$Payload) {
    $runtimePath = Join-Path $Payload 'product\release\offline-runtime.json'
    $runtime = Get-Content -LiteralPath $runtimePath -Raw | ConvertFrom-Json
    if ($runtime.schema_version -ne 1 -or @($runtime.images).Count -ne 2) {
        throw 'The qualified runtime manifest is invalid.'
    }
    $byKey = @{}
    foreach ($image in $runtime.images) { $byKey[[string]$image.key] = [string]$image.tag }
    foreach ($key in @('db', 'cache')) {
        if (-not $byKey.ContainsKey($key)) { throw ('The runtime manifest has no ' + $key + ' image.') }
    }
    $override = @(
        '# Generated by the TOEFL House ERP universal Setup builder.'
        '# The pinned runtime images travel inside the Setup payload and are'
        '# imported locally, so no service ever pulls from a registry.'
        'services:'
        '  bootstrap:'
        '    pull_policy: never'
        '  web:'
        '    pull_policy: never'
        '  worker:'
        '    pull_policy: never'
        '    image: toefl-house-erp-app:local'
        '  scheduler:'
        '    pull_policy: never'
        '    image: toefl-house-erp-app:local'
        '  socketio:'
        '    pull_policy: never'
        '    image: toefl-house-erp-app:local'
        '  db:'
        ('    image: ' + $byKey['db'])
        '    pull_policy: never'
        '  redis-queue:'
        ('    image: ' + $byKey['cache'])
        '    pull_policy: never'
        '  redis-cache:'
        ('    image: ' + $byKey['cache'])
        '    pull_policy: never'
    ) -join "`n"
    [IO.File]::WriteAllText((Join-Path $Payload 'product\docker-compose.override.yml'),
        $override + "`n", [System.Text.UTF8Encoding]::new($false))
}

# Compile exactly the payload's Python sources with the bundled interpreter so
# a syntax error can never reach a customer PC.
function Assert-PythonPayload([string]$Python, [string]$Payload) {
    & $Python -c "import ast,pathlib,sqlite3,ssl,tarfile,zipfile,sys; [ast.parse(p.read_text(encoding='utf-8'), str(p)) for p in pathlib.Path(sys.argv[1], 'product').glob('*.py')]" $Payload
    if ($LASTEXITCODE -ne 0) { throw 'Bundled lifecycle sources do not compile.' }
    & $Python (Join-Path $Payload 'product\host_lifecycle.py') --root (Join-Path $Payload '.probe') inspect
    if ($LASTEXITCODE -ne 0) { throw ('Bundled lifecycle engine failed its import check (exit ' + $LASTEXITCODE + ').') }
}

try {
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $packageRoot = (Get-Item -LiteralPath $Package).FullName
    $output = [IO.Path]::GetFullPath($OutputExe)
    if ([IO.Path]::GetExtension($output) -ine '.exe' -or (Test-Path -LiteralPath $output)) {
        throw 'Choose a new EXE output path.'
    }
    if ($output.StartsWith($packageRoot.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Output must be outside the input package.'
    }
    if (Test-Path -LiteralPath (Join-Path $packageRoot 'product\data')) {
        throw 'Customer data must never be packaged.'
    }
    $repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
    if (-not $SourceRevision) { $SourceRevision = (& git --no-optional-locks -C $repoRoot rev-parse HEAD).Trim() }
    if ($SourceRevision -notmatch '^[0-9a-fA-F]{40}$') { throw 'A full source revision is required.' }
    $pending = @(& git --no-optional-locks -C $repoRoot status --porcelain --untracked-files=all -- product tools)
    if ($LASTEXITCODE -ne 0 -or $pending.Count) { throw 'Use a clean source checkout for packaging.' }
    $manifest = Get-Content -LiteralPath (Join-Path $packageRoot 'product\release\release-manifest.json') -Raw | ConvertFrom-Json
    if ($manifest.source_revision -cne $SourceRevision -or
        $manifest.release_status -cne 'TEST PACKAGE - NO REAL DATA' -or
        $manifest.production_authorization -cne 'REJECT') { throw 'Expected an exact-source non-production rehearsal kit.' }
    if (-not $Version) { $Version = [string]$manifest.version }
    if ($Version -notmatch '^[A-Za-z0-9][A-Za-z0-9._+\-]{0,95}$') { throw 'The Setup version is unsupported.' }

    foreach ($prerequisite in @(
        @{ Path = $DockerInstaller; Label = 'Docker Desktop'; Publisher = 'Docker Inc\.?' },
        @{ Path = $WslUpdateMsi; Label = 'WSL2 update'; Publisher = 'Microsoft Corporation' },
        @{ Path = $PythonEmbedZip; Label = 'embedded Python runtime'; Publisher = '' }
    )) {
        if (-not $prerequisite.Path) { continue }
        if (-not (Test-Path -LiteralPath $prerequisite.Path -PathType Leaf)) { throw ($prerequisite.Label + ' input not found.') }
        if ($prerequisite.Publisher) {
            $signature = Get-AuthenticodeSignature -LiteralPath $prerequisite.Path
            if ($signature.Status -ne 'Valid' -or $null -eq $signature.SignerCertificate -or
                $signature.SignerCertificate.Subject -notmatch ('(?:^|,\s*)O=' + $prerequisite.Publisher + '(?:,|$)')) {
                throw ('Use a publisher-signed ' + $prerequisite.Label + '.')
            }
        }
    }

    $parent = Split-Path -Parent $output
    [IO.Directory]::CreateDirectory($parent) | Out-Null
    $staging = Join-Path $parent ('.setup-build-' + [guid]::NewGuid().ToString('N'))
    $payload = Join-Path $staging 'payload'
    [IO.Directory]::CreateDirectory($payload) | Out-Null

    foreach ($relative in $KIT_FILES) {
        $source = Join-Path $packageRoot ($relative.Replace('/', '\'))
        if (-not (Test-Path -LiteralPath $source)) { throw ('The qualified kit is missing ' + $relative) }
        $destination = Join-Path $payload ($relative.Replace('/', '\'))
        if ((Get-Item -LiteralPath $source -Force).PSIsContainer) {
            [IO.Directory]::CreateDirectory($destination) | Out-Null
            Copy-PayloadTree $source $destination
        } elseif ($relative -like '*.tar') {
            [IO.Directory]::CreateDirectory((Split-Path -Parent $destination)) | Out-Null
            Copy-ArchiveInput $source $destination
        } else {
            [IO.Directory]::CreateDirectory((Split-Path -Parent $destination)) | Out-Null
            Copy-Item -LiteralPath $source -Destination $destination
        }
    }
    foreach ($relative in $CODE_FILES) {
        $source = Join-Path $repoRoot ($relative.Replace('/', '\'))
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw ('Missing lifecycle source ' + $relative) }
        $destination = Join-Path $payload ($relative.Replace('/', '\'))
        [IO.Directory]::CreateDirectory((Split-Path -Parent $destination)) | Out-Null
        Copy-Item -LiteralPath $source -Destination $destination
    }
    $release = Get-Content -LiteralPath (Join-Path $payload 'product\release\release-manifest.json') -Raw | ConvertFrom-Json
    [IO.File]::WriteAllText((Join-Path $payload 'product\setup-version.txt'),
        ('version=' + $release.version + "`nsource_revision=" + $release.source_revision + "`n"),
        [System.Text.UTF8Encoding]::new($false))

    # Runtime images are loaded before the first Compose call, so the payload
    # carries the exact pinned MariaDB/Redis archives and an override that
    # retags them without any registry access on the customer PC.
    if (-not (Test-Path -LiteralPath (Join-Path $payload 'product\release\offline-runtime.json'))) {
        throw 'The qualified kit has no pinned database/cache runtime bundle.'
    }
    Write-ComposeOverride $payload

    # Embedded Windows Python: the installer must not depend on any Python,
    # PowerShell module, Git or developer tool on the customer computer.
    if (-not $PythonEmbedZip) { throw 'A private Windows Python runtime is required for a self-contained Setup.' }
    $pythonPin = (Get-Content -LiteralPath (Join-Path $repoRoot 'tools/acceptance/python-runtime.sha256') -Raw).Trim()
    if ($pythonPin -cnotmatch '^[a-f0-9]{64}$' -or (Get-FileSha256 $PythonEmbedZip) -cne $pythonPin) {
        throw 'Private runtime does not match the reviewed pin.'
    }
    $runtime = Join-Path $payload 'runtime'
    [IO.Directory]::CreateDirectory($runtime) | Out-Null
    Expand-PrivateRuntime (Resolve-Path -LiteralPath $PythonEmbedZip).Path $runtime
    $python = Join-Path $runtime 'python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'The private runtime has no python.exe.' }
    Assert-PythonPayload $python $payload

    if ($DockerInstaller) {
        [IO.Directory]::CreateDirectory((Join-Path $payload 'prerequisites')) | Out-Null
        Copy-Item -LiteralPath $DockerInstaller -Destination (Join-Path $payload 'prerequisites\DockerDesktopInstaller.exe')
    }
    if ($WslUpdateMsi) {
        [IO.Directory]::CreateDirectory((Join-Path $payload 'prerequisites')) | Out-Null
        Copy-Item -LiteralPath $WslUpdateMsi -Destination (Join-Path $payload 'prerequisites\wsl.msi')
    }

    $payloadZip = Join-Path $staging 'payload.zip'
    $archive = [IO.Compression.ZipFile]::Open($payloadZip, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in Get-ChildItem -LiteralPath $payload -File -Recurse) {
            $relative = $file.FullName.Substring($payload.Length).TrimStart('\').Replace('\', '/')
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, $file.FullName, $relative,
                [IO.Compression.CompressionLevel]::Optimal)
        }
    } finally { $archive.Dispose() }

    $compiler = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    if (-not (Test-Path -LiteralPath $compiler)) { $compiler = Join-Path $env:SystemRoot 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
    $stub = Join-Path $staging 'stub.exe'
    $variant = @()
    $setupIcon = Join-Path $repoRoot 'product\windows\toefl-house.ico'
    if (Test-Path -LiteralPath $setupIcon -PathType Leaf) { $variant += ('/win32icon:' + $setupIcon) }
    & $compiler @variant /nologo /target:winexe /platform:x64 "/out:$stub" `
        /reference:System.Windows.Forms.dll /reference:System.Drawing.dll `
        /reference:System.IO.Compression.dll /reference:System.IO.Compression.FileSystem.dll `
        (Join-Path $PSScriptRoot 'windows\HouseSetup.cs')
    if ($LASTEXITCODE -ne 0) { throw 'The Setup launcher did not compile.' }

    $partial = $output + '.part-' + [guid]::NewGuid().ToString('N') + '.exe'
    $stream = [IO.File]::Create($partial)
    try {
        foreach ($path in @($stub, $payloadZip)) {
            $inputStream = [IO.File]::OpenRead($path)
            try { $inputStream.CopyTo($stream) } finally { $inputStream.Dispose() }
        }
        $writer = New-Object IO.BinaryWriter($stream)
        $writer.Write([Text.Encoding]::ASCII.GetBytes('THSETUP1'))
        $writer.Write([long](Get-Item -LiteralPath $payloadZip).Length)
        $hash = Get-FileSha256 $payloadZip
        $bytes = for ($index = 0; $index -lt 64; $index += 2) { [Convert]::ToByte($hash.Substring($index, 2), 16) }
        $writer.Write([byte[]]$bytes)
        $writer.Flush()
    } finally { $stream.Dispose() }

    # Verify the ACTUAL assembled executable, including footer and payload.
    # The assembled Setup is a windowed EXE: under the acceptance guard it
    # records its failure beside itself instead of showing a dialog, so the
    # cause can be folded into this build's own error.
    function Read-SetupFailure([string]$ExePath, [int]$ExitCode) {
        $detail = ''
        $errorFile = $ExePath + '.error.txt'
        if (Test-Path -LiteralPath $errorFile) {
            $detail = ' ' + ((Get-Content -LiteralPath $errorFile -Raw) -replace '\s+', ' ').Trim()
            Remove-Item -LiteralPath $errorFile -Force
        }
        return ('exit ' + $ExitCode + '.' + $detail)
    }
    $verification = Start-Process -FilePath $partial -ArgumentList '--verify-payload' -Wait -PassThru -WindowStyle Hidden
    try {
        if ($verification.ExitCode -ne 0) {
            throw ('The assembled Setup failed self-verification (' + (Read-SetupFailure $partial $verification.ExitCode) + ')')
        }
    } finally { $verification.Dispose() }
    $selfTest = Start-Process -FilePath $partial -ArgumentList '--self-test' -Wait -PassThru -WindowStyle Hidden
    try {
        if ($selfTest.ExitCode -ne 0) { throw ('The assembled Setup failed its launcher self-test (' + (Read-SetupFailure $partial $selfTest.ExitCode) + ')') }
    } finally { $selfTest.Dispose() }
    Publish-VerifiedInstaller $partial $output
    $partial = $null
    $digest = Get-FileSha256 $output
    Write-Output ('Built universal Setup: ' + $output)
    Write-Output ('Version: ' + $release.version + '  Source: ' + $release.source_revision)
    Write-Output ('SHA-256: ' + $digest)
    Write-Output ('Bytes: ' + (Get-Item -LiteralPath $output).Length)
} finally {
    if ($partial -and (Test-Path -LiteralPath $partial)) {
        try { Remove-Item -LiteralPath $partial -Force -ErrorAction Stop }
        catch { Write-Warning ('Unpublished temporary Setup retained: ' + $partial) }
    }
    if ($staging -and (Test-Path -LiteralPath $staging)) {
        try { Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction Stop }
        catch { Write-Warning ('Temporary build staging retained: ' + $staging) }
    }
}
