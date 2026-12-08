# Synthetic Windows-only online installer test: no database, Docker or real site.
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot '../../tools/release/windows/OnlineSetup.cs'
$csc = Join-Path $env:SystemRoot 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$fixture = Join-Path $PSScriptRoot 'online_installer_http_fixture.py'
$work = Join-Path $env:RUNNER_TEMP ('online-test-' + [Guid]::NewGuid().ToString('N'))
$server = $null
try {
    [IO.Directory]::CreateDirectory($work) | Out-Null
    $data = New-Object byte[] 262144
    (New-Object Random 12345).NextBytes($data)
    $payload = Join-Path $work 'payload.bin'
    [IO.File]::WriteAllBytes($payload, $data)
    $portFile = Join-Path $work 'port.txt'
    $logFile = Join-Path $work 'requests.log'
    $fixtureArgs = @('"' + $fixture + '"', '"' + $payload + '"', '"' + $portFile + '"', '"' + $logFile + '"')
    $python = (Get-Command python -CommandType Application -ErrorAction Stop).Source
    $fixtureError = Join-Path $work 'fixture-stderr.txt'
    $fixtureOutput = Join-Path $work 'fixture-stdout.txt'
    $server = Start-Process -FilePath $python -ArgumentList $fixtureArgs -PassThru -WindowStyle Hidden -RedirectStandardError $fixtureError -RedirectStandardOutput $fixtureOutput
    # The fixture publishes the port atomically after binding. Allow cold
    # process startup on hosted Windows runners; never retry download assertions.
    $startup = [Diagnostics.Stopwatch]::StartNew()
    $port = ''
    while ($startup.Elapsed.TotalSeconds -lt 30) {
        if (Test-Path -LiteralPath $portFile -PathType Leaf) {
            try { $port = [IO.File]::ReadAllText($portFile).Trim() }
            catch { $port = '' }
            if ($port -match '^[0-9]{1,5}$' -and [int]$port -ge 1 -and [int]$port -le 65535) { break }
        }
        if ($server.HasExited) {
            $details = if (Test-Path -LiteralPath $fixtureError) { [IO.File]::ReadAllText($fixtureError) } else { '' }
            throw ('Local synthetic HTTP fixture exited (' + $server.ExitCode + '): ' + $details)
        }
        Start-Sleep -Milliseconds 200
    }
    if ($port -notmatch '^[0-9]{1,5}$' -or [int]$port -lt 1 -or [int]$port -gt 65535) {
        $details = if (Test-Path -LiteralPath $fixtureError) {
            try { [IO.File]::ReadAllText($fixtureError) } catch { 'stderr not yet readable' }
        } else { 'stderr unavailable' }
        throw ('Local synthetic HTTP fixture did not publish a valid port within 30 seconds: ' + $details)
    }
    $url = 'http://127.0.0.1:' + $port + '/setup'
    $hash = (Get-FileHash $payload -Algorithm SHA256).Hash.ToLowerInvariant()
    # Exercise only the actual transfer function, never the elevated installer.
    $prepareSource = Join-Path $PSScriptRoot '../../product/windows/Prepare This PC.ps1'
    $tokens = $null
    $parseErrors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($prepareSource, [ref]$tokens, [ref]$parseErrors)
    if ($parseErrors.Count) { throw 'Prerequisite script has syntax errors.' }
    foreach ($functionName in @('Get-PrerequisiteRedirect','Receive-PrerequisiteFile')) {
        $transfer = @($ast.FindAll({
            param($node)
            $node -is [System.Management.Automation.Language.FunctionDefinitionAst]
        }, $true) | Where-Object { $_.Name -ceq $functionName })
        if ($transfer.Count -ne 1) { throw 'Prerequisite transfer function missing.' }
        . ([scriptblock]::Create($transfer[0].Extent.Text))
    }
    $vendorPath = Join-Path $work 'vendor-fixture.bin'
    Receive-PrerequisiteFile ([Uri]$url) $vendorPath
    if ((Get-FileHash $vendorPath).Hash -ine $hash) { throw 'Prerequisite full transfer failed.' }
    [IO.File]::WriteAllBytes($vendorPath, [byte[]]($data[0..65535]))
    $beforeRange = @([IO.File]::ReadAllLines($logFile)).Count
    Receive-PrerequisiteFile ([Uri]$url) $vendorPath
    $afterRange = @([IO.File]::ReadAllLines($logFile))
    if ((Get-FileHash $vendorPath).Hash -ine $hash -or
        $afterRange.Count -ne ($beforeRange + 1) -or $afterRange[-1] -cne 'bytes=65536-') {
        throw 'Prerequisite partial transfer did not resume correctly.'
    }
    $refused = $false
    try { Receive-PrerequisiteFile ([Uri]$url) $vendorPath }
    catch { $refused = $true }
    if (-not $refused -or (Test-Path -LiteralPath $vendorPath)) {
        throw 'Stale prerequisite partial was not discarded.'
    }
    Receive-PrerequisiteFile ([Uri]$url) $vendorPath
    if ((Get-FileHash $vendorPath).Hash -ine $hash) { throw 'Prerequisite retry failed.' }
    # Test a real broken response, then resume its saved bytes through a redirect.
    [IO.File]::Delete($vendorPath)
    $refused = $false
    try { Receive-PrerequisiteFile ([Uri]($url -replace '/setup$','/interrupt')) $vendorPath }
    catch { $refused = $true }
    if (-not $refused -or -not (Test-Path -LiteralPath $vendorPath) -or
        (Get-Item -LiteralPath $vendorPath).Length -le 0 -or
        (Get-Item -LiteralPath $vendorPath).Length -ge $data.Length) {
        throw 'Interrupted prerequisite download did not retain partial bytes.'
    }
    $saved = (Get-Item -LiteralPath $vendorPath).Length
    Receive-PrerequisiteFile ([Uri]($url -replace '/setup$','/redirect')) $vendorPath
    if ((Get-FileHash $vendorPath).Hash -ine $hash -or
        @([IO.File]::ReadAllLines($logFile))[-1] -cne ('bytes=' + $saved + '-')) {
        throw 'Redirect lost the prerequisite resume range.'
    }
    # If the server ignores Range, overwrite rather than append.
    [IO.File]::WriteAllBytes($vendorPath, [byte[]]($data[0..65535]))
    Receive-PrerequisiteFile ([Uri]($url -replace '/setup$','/ignore-range')) $vendorPath
    if ((Get-FileHash $vendorPath).Hash -ine $hash) { throw 'Ignored range corrupted prerequisite file.' }
    $secureOrigin = [Uri]'https://github.com/microsoft/WSL/releases/download/v1/wsl.msi'
    foreach ($bad in @('http://github.com/unsafe','https://user@github.com/unsafe','https://github.com:8443/unsafe')) {
        $refused = $false
        try { $null = Get-PrerequisiteRedirect $secureOrigin $secureOrigin $bad }
        catch { $refused = $true }
        if (-not $refused) { throw 'Unsafe prerequisite redirect accepted.' }
    }
    Write-Host 'Prerequisite download: full, interruption, redirect, range resume and stale partial recovery PASS.'
    # GitHub update transport policy: no actual network, trusted keys or updates.
    $updateSource = Join-Path $PSScriptRoot '../../product/windows/Update TOEFL House ERP.ps1'
    $updateErrors = $null
    $updateAst = [System.Management.Automation.Language.Parser]::ParseFile($updateSource, [ref]$null, [ref]$updateErrors)
    if ($updateErrors.Count) { throw 'Update script has syntax errors.' }
    foreach ($functionName in @('Assert-SafeAssetName','Get-InstituteReleaseRedirect','Get-PinnedInstituteIndexUrl','Test-AllowedUrl','Resolve-ChannelUrl')) {
        $found = @($updateAst.FindAll({
            param($node)
            $node -is [System.Management.Automation.Language.FunctionDefinitionAst]
        }, $true) | Where-Object { $_.Name -ceq $functionName })
        if ($found.Count -ne 1) { throw 'Expected one update transport function.' }
        . ([scriptblock]::Create($found[0].Extent.Text))
    }
    $origin = [Uri]'https://github.com/Frotan2/TOFEL-House-ERP/releases/latest/download/index.json'
    $tag = Get-InstituteReleaseRedirect $origin $origin '/Frotan2/TOFEL-House-ERP/releases/download/v1.0.0/index.json'
    $storage = Get-InstituteReleaseRedirect $origin $tag 'https://release-assets.githubusercontent.com/fixture?token=synthetic'
    if ($storage.Host -cne 'release-assets.githubusercontent.com') { throw 'Official asset storage was refused.' }
    foreach ($bad in @(
        'http://release-assets.githubusercontent.com/fixture',
        'https://example.org/fixture',
        'https://github.com/other/project/releases/download/v1/index.json',
        'https://github.com/Frotan2/TOFEL-House-ERP/releases/download/v1/other.json',
        'https://release-assets.githubusercontent.com:8443/fixture',
        'https://user@release-assets.githubusercontent.com/fixture'
    )) {
        $refused = $false
        try { $null = Get-InstituteReleaseRedirect $origin $origin $bad }
        catch { $refused = $true }
        if (-not $refused) { throw ('Unsafe release redirect accepted: ' + $bad) }
    }
    $refused = $false
    try { $null = Get-InstituteReleaseRedirect $origin $storage 'https://objects.githubusercontent.com/other' }
    catch { $refused = $true }
    if (-not $refused) { throw 'Asset storage was permitted to redirect again.' }
    $refused = $false
    try { $null = Get-InstituteReleaseRedirect $tag $tag '/Frotan2/TOFEL-House-ERP/releases/download/v2.0.0/index.json' }
    catch { $refused = $true }
    if (-not $refused) { throw 'Pinned release redirected to a different tag.' }
    $pinned = Get-PinnedInstituteIndexUrl $origin $tag
    $channel = [pscustomobject]@{metadata_url=$pinned;allowed_hosts=@('github.com')}
    $archiveUrl = Resolve-ChannelUrl $channel 'toefl-house-erp-app.tar'
    if ($archiveUrl -cne 'https://github.com/Frotan2/TOFEL-House-ERP/releases/download/v1.0.0/toefl-house-erp-app.tar') {
        throw 'Update assets did not use the same immutable tag as the index.'
    }
    foreach ($unresolved in @($origin, $storage)) {
        $refused = $false
        try { $null = Get-PinnedInstituteIndexUrl $origin $unresolved }
        catch { $refused = $true }
        if (-not $refused) { throw 'Unpinned index accepted.' }
    }
    $refused = $false
    try { $null = Get-InstituteReleaseRedirect $origin $origin $storage.AbsoluteUri }
    catch { $refused = $true }
    if (-not $refused) { throw 'Latest redirected to asset storage without an immutable tag.' }
    Write-Host 'Institute GitHub release redirect and immutable asset selection PASS.'
    # Enrollment byte validation and atomic publishing against synthetic files.
    foreach ($functionName in @('Get-InstitutePublicTrustBytes','Publish-InstituteConfigurationFile')) {
        $found = @($updateAst.FindAll({
            param($node)
            $node -is [System.Management.Automation.Language.FunctionDefinitionAst]
        }, $true) | Where-Object { $_.Name -ceq $functionName })
        if ($found.Count -ne 1) { throw 'Expected one enrollment function.' }
        . ([scriptblock]::Create($found[0].Extent.Text))
    }
    $maxJsonBytes = 262144
    $publicFixture = Join-Path $work 'public-trust-fixture.json'
    [IO.File]::WriteAllText($publicFixture,'{"fixture":true}')
    $publicHash = (Get-FileHash $publicFixture).Hash
    $publicBytes = Get-InstitutePublicTrustBytes $publicFixture $publicHash
    $refused = $false
    try { $null = Get-InstitutePublicTrustBytes $publicFixture ('0'*64) }
    catch { $refused = $true }
    if (-not $refused) { throw 'An incorrect public trust fingerprint was accepted.' }
    $configFixture = Join-Path $work 'configuration-fixture.json'
    Publish-InstituteConfigurationFile $configFixture $publicBytes
    if ((Get-FileHash $configFixture).Hash -cne $publicHash) { throw 'Enrollment bytes changed.' }
    Publish-InstituteConfigurationFile $configFixture $publicBytes
    if ((Get-FileHash $configFixture).Hash -cne $publicHash) { throw 'Enrollment retry changed bytes.' }
    Write-Host 'Institute enrollment fingerprint and atomic file publication PASS.'
    function Build([string]$name, [string]$sha) {
        $plan = Join-Path $work ($name + '.txt')
        [IO.File]::WriteAllText($plan, ((@('TH_ONLINE_PLAN_V1', $url, $sha,
            [string]$data.Length, ('A' * 40)) -join [Environment]::NewLine) +
            [Environment]::NewLine), (New-Object Text.UTF8Encoding($false)))
        $exe = Join-Path $work ($name + '.exe')
        $diagnostics = @(& $csc /nologo /target:exe /platform:x64 /define:TEST_BUILD ("/out:" + $exe) /reference:System.Windows.Forms.dll /reference:System.Drawing.dll ('/resource:' + $plan + ',TOEFLHouse.OnlinePlan') $source 2>&1)
        if ($LASTEXITCODE -ne 0) { throw ('Online C# compilation failed: ' + ($diagnostics -join ' ')) }
        return $exe
    }
    function Probe([string]$exe, [string]$dest, [bool]$success) {
        $prior = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $output = @(& $exe --probe-download $dest 2>&1)
            $exit = $LASTEXITCODE
        } finally { $ErrorActionPreference = $prior }
        if (($exit -eq 0) -ne $success) {
            throw ('Unexpected online probe exit ' + $exit + ': ' + ($output -join ' '))
        }
    }
    $exe = Build 'valid' $hash
    # The space budget must account for the download in addition to the
    # factory's 30 GiB requirement, with an exact one-byte boundary.
    $minimum = [long](30GB + $data.Length)
    & $exe --probe-capacity ([string]$minimum)
    if ($LASTEXITCODE -ne 0) { throw 'Exact capacity boundary refused.' }
    & $exe --probe-capacity ([string]($minimum - 1))
    if ($LASTEXITCODE -eq 0) { throw 'Insufficient capacity accepted.' }
    # Also compile the ACTUAL production symbol set, not only TEST_BUILD.
    # No untrusted offline EXE is launched; signing belongs to the provider.
    $productionSource = Join-Path $work 'valid.txt'
    $productionExe = Join-Path $work 'production-unsigned-compile-probe.exe'
    $prodOutput = @(& $csc /nologo /target:winexe /platform:x64 ("/out:" + $productionExe) /reference:System.Windows.Forms.dll /reference:System.Drawing.dll ('/resource:' + $productionSource + ',TOEFLHouse.OnlinePlan') $source 2>&1)
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $productionExe)) {
        throw ('Production C# bootstrap did not compile: ' + ($prodOutput -join ' '))
    }
    if ((Get-Item $productionExe).Length -gt 20MB) { throw 'Online bootstrap exceeds 20 MB.' }
    Write-Host ('Unsigned compile-only production bootstrap bytes=' + (Get-Item $productionExe).Length)
    $destRoot = Join-Path $work 'good'
    Probe $exe $destRoot $true
    $dest = Join-Path $destRoot ('Downloads/TOEFL-House-ERP-Setup-' + $hash.Substring(0,16) + '.exe')
    if ((Get-FileHash $dest).Hash.ToLowerInvariant() -ne $hash) { throw 'Bad initial download.' }
    $oldCount = @([IO.File]::ReadAllLines($logFile)).Count
    Probe $exe $destRoot $true
    if (@([IO.File]::ReadAllLines($logFile)).Count -ne $oldCount) { throw 'Cache missed.' }
    # Corrupt completed cache must be discarded, not trap users in endless retries.
    [IO.File]::WriteAllText($dest, 'CORRUPTED-SYNTHETIC-CACHE')
    Probe $exe $destRoot $false
    if (Test-Path -LiteralPath $dest) { throw 'Corrupted completed cache was not removed.' }
    Probe $exe $destRoot $true
    if ((Get-FileHash $dest).Hash.ToLowerInvariant() -ne $hash) { throw 'Cache retry did not recover.' }
    Remove-Item $dest -Force
    # An impossible oversized partial must also be recoverable.
    $tooLarge = New-Object byte[] ($data.Length + 1)
    [IO.File]::WriteAllBytes(($dest + '.part'), $tooLarge)
    Probe $exe $destRoot $false
    if (Test-Path -LiteralPath ($dest + '.part')) { throw 'Oversized partial was not removed.' }
    Probe $exe $destRoot $true
    if ((Get-FileHash $dest).Hash.ToLowerInvariant() -ne $hash) { throw 'Oversized-part retry did not recover.' }
    Remove-Item $dest -Force
    $prefix = New-Object byte[] 65536
    [Array]::Copy($data, 0, $prefix, 0, $prefix.Length)
    [IO.File]::WriteAllBytes(($dest + '.part'), $prefix)
    Probe $exe $destRoot $true
    if ((Get-FileHash $dest).Hash.ToLowerInvariant() -ne $hash -or
        -not (@([IO.File]::ReadAllLines($logFile)) -contains 'bytes=65536-')) {
        throw 'HTTP Range resume failed.'
    }
    $badHash = 'b' * 64
    if ($badHash -eq $hash) { $badHash = 'c' * 64 }
    $bad = Build 'bad' $badHash
    $badRoot = Join-Path $work 'bad'
    Probe $bad $badRoot $false
    $forbidden = Join-Path $badRoot ('Downloads/TOEFL-House-ERP-Setup-' + $badHash.Substring(0,16) + '.exe')
    if (Test-Path $forbidden) { throw 'Tampered download was published.' }
    $existingRoot = Join-Path $work 'existing'
    [IO.Directory]::CreateDirectory((Join-Path $existingRoot 'Customer')) | Out-Null
    $previousPreference = $ErrorActionPreference
    try {
        # Windows PowerShell 5.1 converts expected native stderr into a
        # terminating NativeCommandError while ErrorActionPreference is Stop.
        $ErrorActionPreference = 'Continue'
        $existingOutput = @(& $exe --probe-installation $existingRoot 2>&1)
        $existingExit = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previousPreference }
    if ($existingExit -eq 0 -or ($existingOutput -join ' ') -notmatch 'Existing TOEFL House installation') {
        throw 'Bootstrap did not refuse a known existing customer installation.'
    }
    $freshRoot = Join-Path $work 'no-customer'
    & $exe --probe-installation $freshRoot | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Bootstrap refused an empty customer location.' }
    # The signed route may hand off a managed installation, never portable
    # data. This probe classifies only; it cannot launch any executable.
    $syntheticDesktop = Join-Path $work 'synthetic-desktop'
    [IO.Directory]::CreateDirectory($syntheticDesktop) | Out-Null
    $launcherFolder = Join-Path $existingRoot 'Customer/product/windows'
    [IO.Directory]::CreateDirectory($launcherFolder) | Out-Null
    $launcher = Join-Path $launcherFolder 'TOEFL House ERP.ps1'
    [IO.File]::WriteAllText($launcher, 'throw "Probe must not execute this fixture"')
    $probe = @(& $exe --probe-existing-launcher $existingRoot $syntheticDesktop)
    if ($LASTEXITCODE -ne 0 -or ($probe -join ' ').Trim() -ne $launcher) {
        throw 'Internal existing-site launcher handoff did not resolve the installed launcher.'
    }
    [IO.File]::Delete($launcher)
    $prior = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $probe = @(& $exe --probe-existing-launcher $existingRoot $syntheticDesktop 2>&1)
        $probeExit = $LASTEXITCODE
    } finally { $ErrorActionPreference = $prior }
    if ($probeExit -eq 0 -or ($probe -join ' ') -notmatch 'launcher is missing') {
        throw 'Missing existing launcher must be refused without installing.'
    }
    $route = @(& $exe --probe-managed-route $existingRoot $syntheticDesktop)
    if ($LASTEXITCODE -ne 0 -or $route -notcontains 'TEST_ONLY_UPDATE_ROUTE') {
        throw 'Managed existing installation was not classified for protected handoff.'
    }
    $route = @(& $exe --probe-managed-route $freshRoot $syntheticDesktop)
    if ($LASTEXITCODE -ne 0 -or $route -notcontains 'TEST_ONLY_FRESH_ROUTE') {
        throw 'Fresh installation route was not classified.'
    }
    [IO.Directory]::CreateDirectory((Join-Path $syntheticDesktop 'TOEFL-House-ERP/product/data/sites')) | Out-Null
    $previousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $route = @(& $exe --probe-managed-route $existingRoot $syntheticDesktop 2>&1)
        $routeExit = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previousPreference }
    if ($routeExit -eq 0 -or ($route -join ' ') -notmatch 'Existing portable ERP data') {
        throw 'Managed route failed to refuse conflicting portable data.'
    }
    $builder = [IO.File]::ReadAllText((Join-Path $PSScriptRoot '../../tools/release/Build Online Installer.ps1'))
    if ($builder.Contains('/define:TEST_BUILD') -or -not $builder.Contains('Set-AuthenticodeSignature') -or
        -not $builder.Contains("(Test-Path -LiteralPath (" + '$output' + " + '.sha256'))")) {
        throw 'Provider signing or checksum collision boundary absent.'
    }
    $internal = Join-Path $work 'internal-online.exe'
    & (Join-Path $PSScriptRoot '../../tools/release/Build Internal Online Installer.ps1') -FactorySetup $payload -SourceRevision ('a' * 40) -OutputExe $internal
    if (-not (Test-Path -LiteralPath $internal -PathType Leaf) -or
        (Get-Item -LiteralPath $internal).Length -gt 20MB -or
        (Get-Content -LiteralPath ($internal + '.sha256') -Raw).Split(' ')[0] -ine (Get-FileHash -LiteralPath $internal).Hash) {
        throw 'Internal online installer output or checksum invalid.'
    }
    . (Join-Path $PSScriptRoot '../../product/windows/Test Official Manual Setup.ps1')
    $manualTag = 'internal-setup-' + ('a' * 12)
    $manualHash = (Get-FileHash -LiteralPath $payload).Hash.ToLowerInvariant()
    $manualAsset = [pscustomobject]@{name='TOEFL-House-ERP-Setup.exe';state='uploaded';
        browser_download_url=('https://github.com/Frotan2/TOFEL-House-ERP/releases/download/'+$manualTag+'/TOEFL-House-ERP-Setup.exe');
        digest=('sha256:'+$manualHash);size=(Get-Item -LiteralPath $payload).Length}
    $manualRelease = [pscustomobject]@{tag_name=$manualTag;draft=$false;published_at='2026-12-08T00:00:00Z';prerelease=$true;assets=@($manualAsset)}
    $manualIdentity = Get-OfficialManualSetupIdentity $manualRelease $manualTag
    Assert-OfficialManualSetupBytes $payload $manualIdentity
    $manualAsset.digest = 'sha256:' + ('0'*64)
    $badIdentity = Get-OfficialManualSetupIdentity $manualRelease $manualTag
    $manualRefused = $false
    try { Assert-OfficialManualSetupBytes $payload $badIdentity } catch { $manualRefused = $true }
    if (-not $manualRefused) { throw 'Manual Setup accepted a differing official asset digest.' }
    $manualAsset.digest = 'sha256:' + $manualHash
    $manualAsset.browser_download_url = 'https://example.com/TOEFL-House-ERP-Setup.exe'
    $manualRefused = $false
    try { $null = Get-OfficialManualSetupIdentity $manualRelease $manualTag } catch { $manualRefused = $true }
    if (-not $manualRefused) { throw 'Manual Setup accepted an unrelated release host.' }
    Write-Host 'Manual Setup independent official metadata and SHA contract PASS (synthetic, no install).'
    Write-Host 'Smart online setup: download, cache, range resume, SHA refusal PASS.'
} finally {
    if ($server -and -not $server.HasExited) { Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue }
    if (Test-Path $work) { Remove-Item $work -Recurse -Force }
}
