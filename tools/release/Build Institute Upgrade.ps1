# Provider/owner workstation only. Build the manual, existing-install upgrade
# from ALREADY authorized, signed inputs. No customer data or private key is
# included. This is not the unsigned factory build and never creates a site.
param(
    [Parameter(Mandatory=$true)][string]$Bootstrap,
    [Parameter(Mandatory=$true)][string]$Release,
    [Parameter(Mandatory=$true)][string]$OutputExe,
    [Parameter(Mandatory=$true)][string]$TimestampServer,
    # Optional exact, already authorized factory Setup for the same target
    # image. Including it yields one installer for new and existing PCs.
    [string]$FactorySetup = '',
    [string]$FactorySetupSHA256 = ''
)
$ErrorActionPreference = 'Stop'
$publisher = 'C7A6E773E0F6FA66C8CA0F4EC2E9A0C1931D1722'
$cert = Get-Item -LiteralPath ('Cert:\CurrentUser\My\' + $publisher)
if (-not $cert.HasPrivateKey -or $cert.NotAfter -le (Get-Date)) {
    throw 'The actual enrolled Owner signing certificate is unavailable.'
}
$bootstrapRoot = (Get-Item -LiteralPath $Bootstrap).FullName
$releaseRoot = (Get-Item -LiteralPath $Release).FullName
$output = [IO.Path]::GetFullPath($OutputExe)
if ([IO.Path]::GetExtension($output) -ine '.exe' -or (Test-Path -LiteralPath $output) -or
    (Test-Path -LiteralPath ($output + '.sha256'))) { throw 'Choose a new EXE output path.' }
foreach ($root in @($bootstrapRoot,$releaseRoot)) {
    $item = Get-Item -LiteralPath $root -Force
    if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $output.StartsWith($root.TrimEnd('\') + '\',[StringComparison]::OrdinalIgnoreCase)) {
        throw 'Use separate ordinary input and output folders.'
    }
}
function Get-OrdinaryInput([string]$Root,[string]$Name,[long]$Limit) {
    $file = Get-Item -LiteralPath (Join-Path $Root $Name) -Force
    if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $file.Length -lt 1 -or $file.Length -gt $Limit) { throw 'Invalid signed upgrade input.' }
    $cursor = $file.Directory
    while ($cursor -and $cursor.FullName -ine $Root) {
        if ($cursor.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked upgrade input.' }
        $cursor = $cursor.Parent
    }
    if (-not $cursor) { throw 'Upgrade input leaves its root.' }
    return $file
}
function Assert-Publisher([string]$Path) {
    $sig = Get-AuthenticodeSignature -LiteralPath $Path
    if ($sig.Status -ne 'Valid' -or $null -eq $sig.SignerCertificate -or
        $sig.SignerCertificate.Thumbprint -cne $publisher) { throw 'Upgrade script has no valid enrolled publisher signature.' }
}
function Assert-SignedDocument([string]$Path,[string]$Signature,[string]$Type) {
    $envelope = Get-Content -LiteralPath $Signature -Raw | ConvertFrom-Json
    if ($envelope.schema_version -ne 1 -or $envelope.document_type -cne $Type -or
        $envelope.algorithm -cne 'rsa-pkcs1v15-sha256' -or $envelope.key_id -cne 'th-owner-c7-20261121') {
        throw 'Unexpected upgrade document authority.'
    }
    $rsa = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($cert)
    try {
        if (-not $rsa.VerifyData([IO.File]::ReadAllBytes($Path),[Convert]::FromBase64String($envelope.signature_b64),
            [Security.Cryptography.HashAlgorithmName]::SHA256,[Security.Cryptography.RSASignaturePadding]::Pkcs1)) {
            throw 'Signed upgrade document verification failed.'
        }
    } finally { $rsa.Dispose() }
}
if ([bool]$FactorySetup -ne [bool]$FactorySetupSHA256 -or
    ($FactorySetupSHA256 -and $FactorySetupSHA256 -cnotmatch '^[a-f0-9]{64}$')) {
    throw 'Supply both the exact factory Setup and its independently recorded SHA-256, or neither.'
}
$stage = Join-Path (Split-Path -Parent $output) ('.th-upgrade-build-' + [guid]::NewGuid().ToString('N'))
$partial = $output + '.part-' + [guid]::NewGuid().ToString('N') + '.exe'
[void][IO.Directory]::CreateDirectory($stage)
try {
    $kit = Join-Path $stage 'kit'
    $boot = Join-Path $kit 'product/updates/bootstrap'
    $rel = Join-Path $kit 'product/release'
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    $source = Join-Path $PSScriptRoot 'windows/CustomerSetup.cs'
    if ($FactorySetup) {
        # Verify the original signed factory EXE and copy its bounded archive
        # using the same path-safe extractor as the actual Windows installer.
        $factory = Get-Item -LiteralPath $FactorySetup -Force
        if ($factory.PSIsContainer -or ($factory.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            (Get-FileHash -LiteralPath $factory.FullName).Hash.ToLowerInvariant() -cne $FactorySetupSHA256) {
            throw 'The independently identified factory installer differs.'
        }
        Assert-Publisher $factory.FullName
        $extractor = Join-Path $stage 'factory-extractor.dll'
        & $compiler /nologo /target:library /platform:x64 ("/out:"+$extractor) /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll $source
        if ($LASTEXITCODE -ne 0) { throw 'Factory extractor compilation failed.' }
        # Load bytes rather than locking a temporary DLL for the lifetime of
        # this PowerShell process.
        $factoryType = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes($extractor)).GetType('CustomerSetup')
        $factoryZip = Join-Path $stage 'factory.zip'
        $locked = [IO.File]::Open($factory.FullName,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        try {
            $algorithm = [Security.Cryptography.SHA256]::Create()
            try {
                if ([BitConverter]::ToString($algorithm.ComputeHash($locked)).Replace('-','').ToLowerInvariant() -cne $FactorySetupSHA256) {
                    throw 'Factory installer bytes changed.'
                }
            } finally { $algorithm.Dispose() }
            $footer = [long]$factoryType.GetMethod('FindFooter').Invoke($null,@($locked))
            $locked.Position = $footer
            $reader = [IO.BinaryReader]::new($locked,[Text.Encoding]::UTF8,$true)
            try {
                if ([Text.Encoding]::ASCII.GetString($reader.ReadBytes(8)) -cne 'THSETUP1') { throw 'Invalid factory payload.' }
                $length = $reader.ReadInt64()
                $expected = [BitConverter]::ToString($reader.ReadBytes(32)).Replace('-','').ToLowerInvariant()
            } finally { $reader.Dispose() }
            if ($length -lt 1 -or $length -gt $footer) { throw 'Invalid factory payload length.' }
            $locked.Position = $footer - $length
            $target = [IO.File]::Create($factoryZip)
            try {
                $buffer = New-Object byte[] 1048576
                $left = $length
                while ($left -gt 0) {
                    $read = $locked.Read($buffer,0,[int][Math]::Min($buffer.Length,$left))
                    if ($read -le 0) { throw 'Truncated factory payload.' }
                    $target.Write($buffer,0,$read)
                    $left -= $read
                }
            } finally { $target.Dispose() }
            if ((Get-FileHash -LiteralPath $factoryZip).Hash.ToLowerInvariant() -cne $expected) {
                throw 'Factory payload integrity failed.'
            }
        } finally { $locked.Dispose() }
        [void][IO.Directory]::CreateDirectory($kit)
        $null = $factoryType.GetMethod('ExtractPayload').Invoke($null,@($factoryZip,$kit))
        [IO.File]::Delete($factoryZip)
        if (Test-Path -LiteralPath (Join-Path $kit 'product/data')) { throw 'Factory package must not contain institute data.' }
        if (Test-Path -LiteralPath $boot) { throw 'Factory package already contains owner-specific servicing material.' }
        foreach ($name in @('product/windows/TOEFL House ERP.ps1','product/release/customer-release.json','product/release/customer-release.sig.json')) {
            $null = Get-OrdinaryInput $kit $name 1048576
        }
    }
    [void][IO.Directory]::CreateDirectory($boot)
    [void][IO.Directory]::CreateDirectory($rel)
    $bootFiles = @('Service Existing TOEFL House ERP.ps1','Update TOEFL House ERP.ps1','Owner Host Servicing.ps1',
        'update_engine.py','update_host.py','update_entrypoint.sh','bootstrap.json','bootstrap.sig.json',
        'enrollment.json','enrollment.sig.json',
        'enrollment/trust-store.json','enrollment/owner-policy.json','enrollment/owner-policy.json.sig',
        'enrollment/recovery-authorization.json','enrollment/recovery-authorization.sig',
        'enrollment/prior-restore-evidence.json','enrollment/owner-policy-decision.json','enrollment/owner-channel.json')
    foreach ($name in $bootFiles) {
        $file = Get-OrdinaryInput $bootstrapRoot $name 1048576
        if ($name.EndsWith('.ps1')) { Assert-Publisher $file.FullName }
        $dest = Join-Path $boot $name
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $dest))
        [IO.File]::Copy($file.FullName,$dest,$false)
    }
    foreach ($name in @('index.json','update.json','update.json.sig','toefl-house-erp-app.tar','toefl-house-erp-host.zip')) {
        $limit = if ($name.EndsWith('.tar')) { 32GB } elseif ($name.EndsWith('.zip')) { 16MB } else { 262144 }
        $file = Get-OrdinaryInput $releaseRoot $name $limit
        $destination = Join-Path $rel $name
        if (Test-Path -LiteralPath $destination) {
            # One exact image, never two conflicting fresh/update copies.
            if ($name -cne 'toefl-house-erp-app.tar' -or
                (Get-Item -LiteralPath $destination).Length -ne $file.Length -or
                (Get-FileHash -LiteralPath $destination).Hash -cne (Get-FileHash -LiteralPath $file.FullName).Hash) {
                throw 'Factory and upgrade payloads are not the same target.'
            }
        } else { [IO.File]::Copy($file.FullName,$destination,$false) }
    }
    Assert-SignedDocument (Join-Path $boot 'bootstrap.json') (Join-Path $boot 'bootstrap.sig.json') 'toefl-house-erp-host-servicing-bootstrap-signature'
    Assert-SignedDocument (Join-Path $boot 'enrollment.json') (Join-Path $boot 'enrollment.sig.json') 'toefl-house-erp-owner-update-enrollment-signature'
    Assert-SignedDocument (Join-Path $rel 'update.json') (Join-Path $rel 'update.json.sig') 'toefl-house-erp-update-signature'
    foreach ($pair in @(@('bootstrap.json',''),@('enrollment.json','enrollment'))) {
        $document = Get-Content -LiteralPath (Join-Path $boot $pair[0]) -Raw | ConvertFrom-Json
        $directory = if ($pair[1]) { Join-Path $boot $pair[1] } else { $boot }
        foreach ($entry in $document.files) {
            $name = [string]$entry.path
            if ($name -cnotmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$' -or $name.Contains('..')) { throw 'Unexpected signed input path.' }
            $file = Get-OrdinaryInput $directory $name 1048576
            if ($file.Length -ne [long]$entry.size_bytes -or
                (Get-FileHash -LiteralPath $file.FullName).Hash.ToLowerInvariant() -cne $entry.sha256) {
                throw 'Signed bootstrap or enrollment input differs.'
            }
        }
    }
    $manifest = Get-Content -LiteralPath (Join-Path $rel 'update.json') -Raw | ConvertFrom-Json
    if ($manifest.product -cne 'TOEFL House ERP' -or $manifest.release_status -cne 'PRODUCTION RELEASE' -or
        $manifest.production_authorization -cne 'AUTHORIZED' -or $null -eq $manifest.host_service) {
        throw 'No authorized existing-site upgrade release.'
    }
    foreach ($pair in @(@('toefl-house-erp-app.tar',$manifest.image),@('toefl-house-erp-host.zip',$manifest.host_service))) {
        $file = Get-Item -LiteralPath (Join-Path $rel $pair[0])
        if ($file.Length -ne [long]$pair[1].size_bytes -or
            (Get-FileHash -LiteralPath $file.FullName).Hash.ToLowerInvariant() -cne $pair[1].sha256) {
            throw 'Signed upgrade archive differs.'
        }
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $payload = Join-Path $stage 'payload.zip'
    # Use explicit portable ZIP paths accepted by the existing extractor.
    $zip = [IO.Compression.ZipFile]::Open($payload,[IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in Get-ChildItem -LiteralPath $kit -File -Recurse) {
            $relative = $file.FullName.Substring($kit.Length).TrimStart('\').Replace('\','/')
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip,$file.FullName,$relative,[IO.Compression.CompressionLevel]::Optimal)
        }
    } finally { $zip.Dispose() }
    $stub = Join-Path $stage 'stub.exe'
    $variant = if ($FactorySetup) { '/define:OWNER_UNIFIED_SETUP' } else { '/define:OWNER_UPGRADE_ONLY' }
    & $compiler /nologo /target:winexe /platform:x64 $variant ("/out:"+$stub) /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll (Join-Path $PSScriptRoot 'windows/CustomerSetup.cs')
    if ($LASTEXITCODE -ne 0) { throw 'Upgrade installer compilation failed.' }
    $stream = [IO.File]::Create($partial)
    try {
        foreach ($path in @($stub,$payload)) {
            $sourceStream = [IO.File]::OpenRead($path)
            try { $sourceStream.CopyTo($stream) } finally { $sourceStream.Dispose() }
        }
        $writer = New-Object IO.BinaryWriter($stream)
        $writer.Write([Text.Encoding]::ASCII.GetBytes('THSETUP1'))
        $writer.Write([long](Get-Item -LiteralPath $payload).Length)
        $hash = (Get-FileHash -LiteralPath $payload).Hash
        $writer.Write([byte[]]@(for ($i=0;$i -lt 64;$i+=2) { [Convert]::ToByte($hash.Substring($i,2),16) }))
        $writer.Flush()
    } finally { $stream.Dispose() }
    if ((Get-Item -LiteralPath $partial).Length -ge 4294960000) { throw 'Upgrade exceeds supported PE signing limit.' }
    $signed = Set-AuthenticodeSignature -LiteralPath $partial -Certificate $cert -HashAlgorithm SHA256 -TimestampServer $TimestampServer
    Assert-Publisher $partial
    if ($null -eq (Get-AuthenticodeSignature -LiteralPath $partial).TimeStamperCertificate) { throw 'Missing trusted timestamp.' }
    $check = Start-Process -FilePath $partial -ArgumentList '--verify-payload' -Wait -PassThru
    if ($check.ExitCode -ne 0) { throw 'Final upgrade EXE verification failed.' }
    $checksum = (Get-FileHash -LiteralPath $partial).Hash.ToLowerInvariant()
    [IO.File]::Move($partial,$output)
    [IO.File]::WriteAllText(($output+'.sha256'),($checksum+'  '+[IO.Path]::GetFileName($output)+[Environment]::NewLine))
    if ($FactorySetup) {
        Write-Output 'One private institute Setup built: fresh install and authenticated manual upgrade. Existing-site acceptance is still required.'
    } else {
        Write-Output 'Manual upgrade EXE built from authenticated inputs. Existing-site acceptance is still required.'
    }
} finally {
    if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force }
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
