# Execute the real C# extractor on Windows without installing any prerequisites.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$temp = Join-Path $env:TEMP ('customer-exe-test-' + [guid]::NewGuid().ToString('N'))
[IO.Directory]::CreateDirectory($temp) | Out-Null
try {
    $compiler = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    $assembly = Join-Path $temp 'extractor.dll'
    & $compiler /nologo /target:library /platform:x64 /define:INTERNAL_UNSIGNED_SETUP "/out:$assembly" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.IO.Compression.dll /reference:System.IO.Compression.FileSystem.dll (Join-Path $root 'tools\release\windows\CustomerSetup.cs')
    if ($LASTEXITCODE -ne 0) { throw 'Actual customer setup code did not compile.' }
    Add-Type -Path $assembly
    $savedModulePath = $env:PSModulePath
    $savedProcessPolicy = $env:PSExecutionPolicyPreference
    try {
        $env:PSModulePath = 'C:\IncompatiblePowerShellModules'
        $env:PSExecutionPolicyPreference = 'Bypass'
        $launch = [CustomerSetup]::CreateLauncherStartInfo($temp, $false)
        $fresh = [CustomerSetup]::CreateLauncherStartInfo($temp, $true)
        if ($launch.Arguments -match '(?i)\s-AutoInstall(?:\s|$)' -or
            -not $fresh.Arguments.EndsWith(' -AutoInstall', [StringComparison]::Ordinal)) {
            throw 'Only a freshly published installer payload should start first-run setup.'
        }
        # Owner decision 2026-11-28: the hash-verified payload opens without
        # any manual Windows policy or Unblock step.
        if ($fresh.Arguments -notmatch '(?i)\s-ExecutionPolicy Bypass\s') {
            throw 'Automatic setup must open the verified launcher without a manual policy step.'
        }
        if ($launch.EnvironmentVariables.ContainsKey('PSModulePath')) {
            throw 'Setup passed its caller module path to Windows PowerShell.'
        }
        if ($env:PSModulePath -cne 'C:\IncompatiblePowerShellModules') {
            throw 'Setup changed its caller module path.'
        }
        if ($env:PSExecutionPolicyPreference -cne 'Bypass') {
            throw 'Internal Setup changed its caller policy.'
        }
    } finally {
        $env:PSModulePath = $savedModulePath
        $env:PSExecutionPolicyPreference = $savedProcessPolicy
    }

    # The actual internal factory build must never offer embedded servicing.
    if ([CustomerSetup]::SupportsEmbeddedServicing()) {
        throw 'Unsigned internal Setup incorrectly enables embedded servicing.'
    }

    # The actual compiled welcome wizard exposes a non-destructive review step.
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $wizard = [CustomerSetup]::CreateInstallationWizard()
    try {
        $next = $wizard.Controls.Find('NextSetup', $true)[0]
        $back = $wizard.Controls.Find('BackSetup', $true)[0]
        $centralRole = $wizard.Controls.Find('CentralRole', $true)[0]
        $staffRole = $wizard.Controls.Find('StaffRole', $true)[0]
        if ($next.Text -ne 'Next >' -or $back.Enabled -or -not $centralRole.Checked -or $staffRole.Checked -or
            $wizard.DialogResult -ne [System.Windows.Forms.DialogResult]::None -or
            $wizard.CancelButton.Name -ne 'CancelSetup') {
            throw 'The wizard must begin at role selection without committing any installation.'
        }
        # Invoke button events without showing or accepting the form.
        $click = [System.Windows.Forms.Control].GetMethod('OnClick', [Reflection.BindingFlags]'Instance,NonPublic')
        [void]$click.Invoke($next, @([EventArgs]::Empty))
        if ($next.Text -ne 'Install' -or -not $back.Enabled -or
            $wizard.DialogResult -ne [System.Windows.Forms.DialogResult]::None) {
            throw 'Next must show review without beginning central installation.'
        }
        [void]$click.Invoke($back, @([EventArgs]::Empty))
        $staffRole.Checked = $true
        [void]$click.Invoke($next, @([EventArgs]::Empty))
        if ($next.Text -ne 'Create shortcut' -or -not $back.Enabled -or
            $wizard.DialogResult -ne [System.Windows.Forms.DialogResult]::None) {
            throw 'Staff review must not start local installation.'
        }
    } finally { $wizard.Dispose() }

    # Fresh installation capacity is rejected before writing a payload.
    [CustomerSetup]::RequireFreshInstallDisk([long](30GB))
    $capacityRefused = $false
    try { [CustomerSetup]::RequireFreshInstallDisk([long](30GB - 1)) } catch { $capacityRefused = $true }
    if (-not $capacityRefused) { throw 'Insufficient installation capacity was accepted.' }

    # Staff setup creates only a URL shortcut, never a local ERP payload.
    $staffDesktop = Join-Path $temp 'staff-desktop'
    [void][IO.Directory]::CreateDirectory($staffDesktop)
    [CustomerSetup]::CreateStaffShortcut($staffDesktop)
    $staffLink = Join-Path $staffDesktop 'TOEFL House ERP Online.url'
    $expectedStaff = "[InternetShortcut]" + [Environment]::NewLine + "URL=https://erp.toeflhouse.com/" + [Environment]::NewLine
    if ([IO.File]::ReadAllText($staffLink) -cne $expectedStaff) { throw 'Wrong staff shortcut destination.' }
    [CustomerSetup]::CreateStaffShortcut($staffDesktop)
    [IO.File]::WriteAllText($staffLink, 'user-owned shortcut')
    $refusedStaff = $false
    try { [CustomerSetup]::CreateStaffShortcut($staffDesktop) } catch { $refusedStaff = $true }
    if (-not $refusedStaff -or [IO.File]::ReadAllText($staffLink) -cne 'user-owned shortcut') {
        throw 'Staff setup overwrote a conflicting shortcut.'
    }

    # Reopening the identical factory payload may resume only before any
    # local data exists. These are real .NET filesystem tests on Windows.
    $resumeTarget = Join-Path $temp 'resume'
    $resumeData = Join-Path $resumeTarget 'product/data'
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $resumeData))
    if (-not [CustomerSetup]::CanResumeUnclaimedSetup($resumeTarget)) {
        throw 'A published payload without data must be resumable.'
    }
    [void][IO.Directory]::CreateDirectory($resumeData)
    if (-not [CustomerSetup]::CanResumeUnclaimedSetup($resumeTarget)) {
        throw 'An empty data folder must be resumable.'
    }
    foreach ($state in @('.installation-claim', 'secrets', 'sites', 'updates')) {
        $marker = Join-Path $resumeData $state
        [IO.File]::WriteAllText($marker, 'synthetic')
        if ([CustomerSetup]::CanResumeUnclaimedSetup($resumeTarget)) {
            throw "Automatic installation must refuse existing state: $state"
        }
        Remove-Item -LiteralPath $marker -Force
    }

    function Make-Zip([string]$path, [string[]]$names) {
        $zip = [IO.Compression.ZipFile]::Open($path, [IO.Compression.ZipArchiveMode]::Create)
        try {
            foreach ($name in $names) {
                $entry = $zip.CreateEntry($name)
                $writer = New-Object IO.StreamWriter($entry.Open())
                try { $writer.Write('synthetic') } finally { $writer.Dispose() }
            }
        } finally { $zip.Dispose() }
    }
    $good = Join-Path $temp 'good.zip'
    Make-Zip $good @('product/windows/test.txt')
    $destination = Join-Path $temp 'good'
    [CustomerSetup]::ExtractPayload($good, $destination)
    if ((Get-Content -LiteralPath (Join-Path $destination 'product/windows/test.txt') -Raw) -cne 'synthetic') {
        throw 'Valid customer payload was not extracted.'
    }
    # Use the entry and path depth that triggered the actual .NET Framework failure.
    $profile = Join-Path $temp ('profile-' + ('x' * [Math]::Max(1, 152 - $temp.Length)))
    $product = Join-Path $profile 'TOEFL House ERP'
    $null = [IO.Directory]::CreateDirectory($product)
    $entry = 'product/release/ci-gates.json.sha256'
    $old = Join-Path $product ('.setup-' + ('a' * 32) + '\files')
    if ((Join-Path $old $entry).Length -lt 260) {
        throw 'The long profile fixture does not reproduce the old path length.'
    }
    $longProfileZip = Join-Path $temp 'deep-profile.zip'
    $longest = 'product/release/toefl-house-erp-app.tar.sha256'
    Make-Zip $longProfileZip @($entry, $longest)
    $staging = [CustomerSetup]::CreateStagingDirectory($profile)
    $stagedFiles = Join-Path $staging 'p'
    if ((Split-Path -Parent $staging) -ine [IO.Path]::GetFullPath($profile)) {
        throw 'Setup did not place staging directly in the per-user profile.'
    }
    if ((Join-Path $stagedFiles $longest).Length -ge 260) {
        throw 'Setup did not leave enough Windows path space for the payload.'
    }
    [CustomerSetup]::ExtractPayload($longProfileZip, $stagedFiles)
    $published = Join-Path $product 'Customer'
    [IO.Directory]::Move($stagedFiles, $published)
    if ([IO.File]::ReadAllText((Join-Path $published $longest)) -cne 'synthetic') {
        throw 'The short-path extraction did not publish the complete payload.'
    }
    foreach ($names in @(
        @('good.txt', '../escape.txt'), @('good.txt', '/absolute.txt'),
        @('good.txt', 'C:\escape.txt'), @('good.txt', 'file:stream'),
        @('same.txt', 'SAME.txt'),
        @('good.txt', 'level./child.txt'),
        @('good.txt', 'level /child.txt'),
        @('good.txt', 'CON.txt'),
        @('good.txt', 'AUX'),
        @('good.txt', 'COM1/child.txt'),
        @('good.txt', 'LPT9.txt'),
        @('good.txt', 'folder\child.txt')
    )) {
        $id = [guid]::NewGuid().ToString('N')
        $bad = Join-Path $temp ($id + '.zip')
        Make-Zip $bad $names
        $destination = Join-Path $temp $id
        $refused = $false
        try { [CustomerSetup]::ExtractPayload($bad, $destination) } catch { $refused = $true }
        if (-not $refused) { throw 'Unsafe installer payload was accepted.' }
        if (Test-Path -LiteralPath (Join-Path $destination 'good.txt')) { throw 'Extractor wrote files before validating the archive.' }
    }
    # A high file-count archive must fail before creating even the first file.
    $many = Join-Path $temp 'many.zip'
    $manyNames = @(1..4097 | ForEach-Object { ('entry-{0:d4}.txt' -f $_) })
    Make-Zip $many $manyNames
    $manyTarget = Join-Path $temp 'many'
    $manyRejected = $false
    try { [CustomerSetup]::ExtractPayload($many, $manyTarget) } catch { $manyRejected = $true }
    if (-not $manyRejected -or (Test-Path -LiteralPath (Join-Path $manyTarget 'entry-0001.txt'))) {
        throw 'Excessive archive entries were not refused before extraction.'
    }
    $footer = Join-Path $temp 'footer.bin'
    $bytes = New-Object byte[] 148
    [Array]::Copy([Text.Encoding]::ASCII.GetBytes('THSETUP1'), 0, $bytes, 100, 8)
    [IO.File]::WriteAllBytes($footer, $bytes)
    $stream = [IO.File]::OpenRead($footer)
    try { if ([CustomerSetup]::FindFooter($stream) -ne 100) { throw 'Unsigned payload footer was not found.' } }
    finally { $stream.Dispose() }
    # A PE32+ certificate table follows a padded payload after Authenticode signing.
    $bytes = New-Object byte[] 1112
    [Array]::Copy([BitConverter]::GetBytes([int]128), 0, $bytes, 60, 4)
    [Array]::Copy([BitConverter]::GetBytes([uint32]0x4550), 0, $bytes, 128, 4)
    [Array]::Copy([BitConverter]::GetBytes([uint16]0x20b), 0, $bytes, 152, 2)
    [Array]::Copy([BitConverter]::GetBytes([uint32]1048), 0, $bytes, 296, 4)
    [Array]::Copy([BitConverter]::GetBytes([uint32]64), 0, $bytes, 300, 4)
    [Array]::Copy([Text.Encoding]::ASCII.GetBytes('THSETUP1'), 0, $bytes, 997, 8)
    [IO.File]::WriteAllBytes($footer, $bytes)
    $stream = [IO.File]::OpenRead($footer)
    try { if ([CustomerSetup]::FindFooter($stream) -ne 997) { throw 'Signed payload footer was not found.' } }
    finally { $stream.Dispose() }
    # Exercise the actual provider publication function without running the builder.
    $builder = Join-Path $root 'tools/release/Build Customer Installer.ps1'
    $tokens = $null
    $parseErrors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile($builder, [ref]$tokens, [ref]$parseErrors)
    if ($parseErrors.Count) { throw 'Provider builder has syntax errors.' }
    $publish = $ast.Find({
        param($node)
        $node -is [Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'Publish-VerifiedInstaller'
    }, $false)
    if (-not $publish) { throw 'Missing verified publication function.' }
    . ([scriptblock]::Create($publish.Extent.Text))
    $candidate = Join-Path $temp 'candidate.part.exe'
    $final = Join-Path $temp 'published.exe'
    [IO.File]::WriteAllText($candidate, 'synthetic verified payload')
    $lock = [IO.File]::Open($candidate, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::None)
    try {
        $refused = $false
        try { Publish-VerifiedInstaller $candidate $final 1 } catch { $refused = $true }
        if (-not $refused -or (Test-Path -LiteralPath $final) -or
            -not (Test-Path -LiteralPath $candidate)) { throw 'Locked publication must fail closed.' }
    } finally { $lock.Dispose() }
    [IO.File]::WriteAllText($final, 'existing installer')
    $refused = $false
    try { Publish-VerifiedInstaller $candidate $final 1 } catch { $refused = $true }
    if (-not $refused -or [IO.File]::ReadAllText($final) -cne 'existing installer') {
        throw 'Verified publication overwrote an existing installer.'
    }
    Remove-Item -LiteralPath $final
    Publish-VerifiedInstaller $candidate $final 1
    if ((Test-Path -LiteralPath $candidate) -or [IO.File]::ReadAllText($final) -cne 'synthetic verified payload') {
        throw 'Verified publication did not preserve the payload.'
    }
    Write-Output 'Real Windows setup code compiled; deep-profile publication, safe extraction, download-marker preservation, ZIP traversal refusal, duplicate refusal, prevalidation and unsigned/signed footer layout passed.'
} finally {
    # The loaded test DLL can stay locked until this process exits; clean what can be removed.
    Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
}
