param(
    [Parameter(Mandatory=$true)]
    [ValidateSet("Install", "Start", "Repair", "Stop", "Check", "UpdateCheck", "UpdateInstall", "Prepare", "Backup", "VerifyBackup", "OwnerActivate", "Setup")]
    [string]$Action,
    [ValidatePattern("^[A-Za-z]:$")][string]$BackupDrive,
    [ValidateSet("Status", "Institute", "RecoveryKit", "Backup")][string]$SetupStep
)
$ErrorActionPreference = "Stop"
$scriptNames = @{
    Install = "Install TOEFL House ERP.cmd"
    Start = "Start TOEFL House ERP.cmd"
    Repair = "Repair TOEFL House ERP.cmd"
    Stop = "Stop TOEFL House ERP.cmd"
}
if ($Action -eq "Check") {
    # This self-check is intentionally independent of Docker availability and
    # never invokes any lifecycle, backup, restore or activation command.
    $checkPath = Join-Path $PSScriptRoot "Check This PC.ps1"
    if (-not (Test-Path -LiteralPath $checkPath -PathType Leaf)) {
        [Console]::Error.WriteLine("The read-only computer check is missing.")
        exit 1
    }
    & powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $checkPath
    if ($LASTEXITCODE -eq 0) { exit 0 }
    exit 1
}
if ($Action -eq "UpdateCheck" -or $Action -eq "UpdateInstall") {
    # Updates are their own workflow. This branch never installs a new site,
    # repairs, stops or starts anything by itself; the signed update script and
    # its engine make every decision and report a documented exit code.
    $updatePath = Join-Path $PSScriptRoot "Update TOEFL House ERP.ps1"
    if (-not (Test-Path -LiteralPath $updatePath -PathType Leaf)) {
        [Console]::Error.WriteLine("The verified update workflow is missing from this package.")
        exit 1
    }
    # Run in this process instead of re-quoting a path that contains spaces
    # into a child command line. The update script always ends with its own
    # documented exit code, which becomes this process's exit code.
    try {
        if ($Action -eq "UpdateCheck") {
            & $updatePath -Action Check
        } else {
            & $updatePath -Action Install -ConfirmationAccepted
        }
    } catch {
        [Console]::Error.WriteLine("The update workflow stopped safely: " + $_.Exception.Message)
        exit 5
    }
    # The update script exits on every path; this line only runs if it ever
    # returns normally without a decision.
    exit 5
}
# Discover both supported Docker Desktop installation layouts in every new worker.
foreach ($bin in @("$env:ProgramFiles\Docker\Docker\resources\bin",
                   "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin")) {
    if (Test-Path -LiteralPath (Join-Path $bin 'docker.exe')) { $env:PATH = $bin + ';' + $env:PATH }
}
if ($Action -eq 'Install') {
    $productRoot = Join-Path $PSScriptRoot '..'
    foreach ($relative in @('data\secrets\db.env', 'data\sites\toeflhouse.localhost\site_config.json', 'data\.installation-claim')) {
        if (Test-Path -LiteralPath (Join-Path $productRoot $relative)) {
            [Console]::Error.WriteLine('Existing or partial ERP installation preserved. Use Open / Start or contact support.')
            exit 1
        }
    }
    # Alternate Frappe site names and partial common_site_config are equally
    # protected. Inspect names only, without reading private files or data.
    $sitesRoot = Join-Path $productRoot 'data\sites'
    if (Test-Path -LiteralPath $sitesRoot) {
        try {
            if (@(Get-ChildItem -LiteralPath $sitesRoot -Force -ErrorAction Stop |
                    Select-Object -First 1).Count -gt 0) {
                [Console]::Error.WriteLine('Previous or partial ERP site files exist. No installation or Windows prerequisites were changed.')
                exit 1
            }
        } catch {
            [Console]::Error.WriteLine('Existing ERP site storage cannot be inventoried. Installation refused.')
            exit 1
        }
    }
}
if ($Action -eq 'Install') {
    & powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'Verify Package Image.ps1')
    if ($LASTEXITCODE -ne 0) { exit 1 }
}
if ($Action -eq 'Install' -or $Action -eq 'Prepare') {
    $preparePath = Join-Path $PSScriptRoot 'Prepare This PC.ps1'
    . (Join-Path $PSScriptRoot 'Test Local Docker.ps1')
    try {
        Assert-NoDockerOverrides
        if (Get-Command docker.exe -CommandType Application -ErrorAction SilentlyContinue) {
            Assert-LocalDockerEngine -AllowStopped
        }
    } catch {
        [Console]::Error.WriteLine($_.Exception.Message)
        exit 1
    }
    if (Test-Path -LiteralPath (Join-Path $PSScriptRoot '..\prerequisites\vendor-downloads.json') -PathType Leaf) {
        & powershell.exe -NoLogo -NoProfile -NonInteractive -File $preparePath -Preflight
        if ($LASTEXITCODE -ne 0) { exit 1 }
    }
    $engineReady = $false
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        & docker info *> $null
        $engineReady = $LASTEXITCODE -eq 0
    }
    # An installed but stopped Docker Desktop is not a missing prerequisite.
    # The Install CMD launcher starts it and waits for a responding engine.
    # Do not request Windows administrator privileges just to open Docker.
    $desktopInstalled = [bool](@(
        @("$env:ProgramFiles\Docker\Docker\Docker Desktop.exe",
          "$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe") |
            Where-Object { Test-Path -LiteralPath $_ -PathType Leaf }
    ).Count -gt 0)
    $wslReady = $false
    $wsl = Get-Command wsl.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($wsl) {
        $version = @(& $wsl.Source --version 2>$null)
        if ($LASTEXITCODE -eq 0 -and $version.Count -and
            (($version[0] -replace '\x00', '') -match '\b(\d+\.\d+\.\d+(?:\.\d+)?)\b')) {
            $wslReady = [version]$Matches[1] -ge [version]'2.1.5'
        }
    }
    if ($Action -eq 'Install' -and -not $engineReady -and $desktopInstalled -and $wslReady) {
        Write-Output '[TH_STAGE] Docker Desktop is installed; checking its engine without changing Windows prerequisites...'
    } elseif (-not $engineReady) {
        try {
            Write-Output '[TH_STAGE] Preparing Windows with verified Microsoft WSL and Docker Desktop installers...'
            $preparation = Start-Process -FilePath "$PSHOME\powershell.exe" -Verb RunAs -Wait -PassThru -ArgumentList @(
                '-NoLogo', '-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass',
                '-File', ('"' + $preparePath + '"')
            )
            if ($preparation.ExitCode -ne 0) { exit $preparation.ExitCode }
        } catch {
            [Console]::Error.WriteLine('Computer setup cancelled or could not start. No ERP installation was attempted.')
            exit 1
        }
        # A newly installed CLI is not in this process's inherited PATH yet.
        foreach ($bin in @("$env:ProgramFiles\Docker\Docker\resources\bin",
                           "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin")) {
            if (Test-Path -LiteralPath (Join-Path $bin 'docker.exe')) { $env:PATH = $bin + ';' + $env:PATH }
        }
    }
    if ($Action -eq 'Prepare') { exit 0 }
}
if ($Action -eq 'Setup') {
    # First-run wizard steps (Owner directive 2026-11-29). Details arrive only
    # on the private input pipe; the ERP's own setup wizard, recovery-kit and
    # audited backup commands run inside the verified ERP service.
    $commands = @{ Status = 'setup-status'; Institute = 'setup-institute'
                   RecoveryKit = 'setup-recovery-kit'; Backup = 'setup-backup' }
    if (-not $SetupStep) { Write-Output '[TH_PROBLEM] Unknown setup step.'; exit 1 }
    $request = $null
    if ($SetupStep -ne 'Status') {
        $encoded = [Console]::In.ReadLine()
        try {
            if ($encoded -and $encoded.Length -le 90000) {
                $request = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded.Trim()))
            }
        } catch { $request = $null }
        $encoded = $null
        if (-not $request) { Write-Output '[TH_PROBLEM] Some setup details are missing. Go back and check them.'; exit 1 }
    }
    $setupLock = [System.Threading.Mutex]::new($false, 'Local\TOEFLHouseERP.InternalActivation')
    $held = $false
    try {
        if ($SetupStep -ne 'Status') {
            try { $held = $setupLock.WaitOne(0) }
            catch [System.Threading.AbandonedMutexException] { $held = $true }
            if (-not $held) { Write-Output '[TH_PROBLEM] Another setup step is still running. Wait for it to finish, then try again.'; exit 1 }
        }
        . (Join-Path $PSScriptRoot 'Test Local Docker.ps1')
        Assert-LocalDockerEngine
        $identityVerifier = Join-Path $PSScriptRoot 'Verify Package Image.ps1'
        $web = @(& (Join-Path $PSHOME 'powershell.exe') -NoLogo -NoProfile -NonInteractive -File $identityVerifier -VerifyLoadedImage -GetVerifiedWebContainer)
        if ($LASTEXITCODE -ne 0 -or $web.Count -ne 1 -or $web[0] -cnotmatch '^[a-f0-9]{64}$') {
            Write-Output '[TH_PROBLEM] TOEFL House ERP is not running yet. Select Open / Start, wait until it opens, then continue.'
            exit 1
        }
        Assert-LocalDockerEngine
        $OutputEncoding = New-Object System.Text.UTF8Encoding($false)
        if ($SetupStep -eq 'Status') {
            $result = @(& docker.exe exec --user frappe $web[0] /product/activate.py setup-status)
        } else {
            $result = @($request | & docker.exe exec -i --user frappe $web[0] /product/activate.py $commands[$SetupStep] --confirm toeflhouse.localhost)
        }
        $code = $LASTEXITCODE
        $request = $null
        $json = @($result | Where-Object { $_ -like '{*}' } | Select-Object -Last 1)
        if ($code -eq 0 -and $json.Count) {
            Write-Output ('[TH_RESULT] ' + $json[0])
            exit 0
        }
        $refusal = @($result | Where-Object { $_ -like 'REFUSED: *' } | Select-Object -Last 1)
        if ($refusal.Count) {
            $reason = $refusal[0].Substring(9).Trim()
            if ($reason -and $reason.Substring(0, 1) -cmatch '[a-z]') { $reason = $reason.Substring(0, 1).ToUpperInvariant() + $reason.Substring(1) }
            if ($reason -notmatch '[.!?]$') { $reason += '.' }
            Write-Output ('[TH_PROBLEM] ' + $reason)
        } else {
            Write-Output '[TH_PROBLEM] This step did not finish. Nothing was activated. Select Try Again.'
        }
        exit 1
    } catch {
        Write-Output '[TH_PROBLEM] This step stopped safely. Nothing was activated. Select Try Again.'
        [Console]::Error.WriteLine($_.Exception.Message)
        exit 1
    } finally {
        if ($held) { $setupLock.ReleaseMutex() }
        $setupLock.Dispose()
    }
}
if ($Action -eq 'OwnerActivate') {
    # Owner decision (2026-11-28): single-Owner activation of the institute's
    # own Setup EXE installation. The Course Owner sign-in arrives only on the
    # private input pipe. The application checks the password, the verified
    # installation identity and today's verified encrypted backup, writes the
    # audit record and runs every activation gate with automatic rollback.
    $encoded = [Console]::In.ReadLine()
    $request = $null
    try {
        if ($encoded -and $encoded.Length -le 12000) {
            $request = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded.Trim()))
        }
    } catch { $request = $null }
    $encoded = $null
    if (-not $request) {
        Write-Output '[TH_STAGE] Enter the Course Owner email and password, then try again.'
        exit 1
    }
    . (Join-Path $PSScriptRoot 'Test Local Docker.ps1')
    $activationLock = [System.Threading.Mutex]::new($false, 'Local\TOEFLHouseERP.InternalActivation')
    $held = $false
    try {
        try { $held = $activationLock.WaitOne(0) }
        catch [System.Threading.AbandonedMutexException] { $held = $true }
        if (-not $held) {
            Write-Output '[TH_STAGE] Another setup step is still running. Wait for it to finish, then try again.'
            exit 1
        }
        Assert-LocalDockerEngine
        $identityVerifier = Join-Path $PSScriptRoot 'Verify Package Image.ps1'
        $web = @(& (Join-Path $PSHOME 'powershell.exe') -NoLogo -NoProfile -NonInteractive -File $identityVerifier -VerifyLoadedImage -GetVerifiedWebContainer)
        if ($LASTEXITCODE -ne 0 -or $web.Count -ne 1 -or $web[0] -cnotmatch '^[a-f0-9]{64}$') {
            Write-Output '[TH_STAGE] TOEFL House ERP is not running or its installation could not be verified. Select Open / Start, then try again.'
            exit 1
        }
        Assert-LocalDockerEngine
        $siteStatus = @(& docker.exe exec --user frappe $web[0] /product/activate.py status)
        if ($LASTEXITCODE -ne 0) {
            Write-Output '[TH_STAGE] The ERP status could not be checked. Select Open / Start, then try again.'
            exit 1
        }
        if ($siteStatus -ccontains 'Site operational mode: PRODUCTION') {
            Write-Output '[TH_STAGE] TOEFL House ERP is already activated for daily use. Nothing was changed.'
            exit 0
        }
        $OutputEncoding = New-Object System.Text.UTF8Encoding($false)
        Write-Output '[TH_STAGE] Checking the Course Owner sign-in, the installation and today''s backup...'
        $result = @($request | & docker.exe exec -i --user frappe $web[0] /product/activate.py owner-activate --confirm toeflhouse.localhost)
        $code = $LASTEXITCODE
        $request = $null
        $result | Where-Object { $_ -notmatch '^\[TH_STAGE\]' } | ForEach-Object { Write-Output $_ }
        if ($code -eq 0) {
            Write-Output '[TH_STAGE] TOEFL House ERP is activated for daily use on this computer.'
            exit 0
        }
        $refusal = @($result | Where-Object { $_ -like 'REFUSED: *' } | Select-Object -Last 1)
        $reason = if (-not $refusal.Count) {
            'Activation did not finish. Nothing was changed. Select View Details for support.'
        } elseif ($refusal[0] -match 'email or password') {
            'The email or password is not correct, or the account is not the Course Owner. Nothing was changed.'
        } elseif ($refusal[0] -match '(?i)backup') {
            'A verified backup from today is needed first. Select Back Up Now, then Activate for Daily Use again. Nothing was changed.'
        } elseif ($refusal[0] -match '(?i)install|identity') {
            'This installation could not be verified. Install with the TOEFL House ERP Setup program, then try again. Nothing was changed.'
        } else {
            'Activation stopped safely: ' + $refusal[0].Substring(9) + ' Nothing was changed.'
        }
        Write-Output ('[TH_STAGE] ' + $reason)
        exit 1
    } catch {
        Write-Output '[TH_STAGE] Activation stopped safely. Nothing was changed. Select View Details for support.'
        [Console]::Error.WriteLine($_.Exception.Message)
        exit 1
    } finally {
        if ($held) { $activationLock.ReleaseMutex() }
        $activationLock.Dispose()
    }
}
if ($Action -in @('Backup', 'VerifyBackup')) {
    $backupPath = Join-Path $PSScriptRoot 'Backup TOEFL House ERP.ps1'
    $backupArgs = @()
    if ($Action -eq 'VerifyBackup') { $backupArgs += '-VerifyExisting' }
    if ($Action -eq 'Backup' -and $BackupDrive) { $backupArgs += @('-BackupDrive', $BackupDrive) }
    & (Join-Path $PSHOME 'powershell.exe') -NoLogo -NoProfile -NonInteractive -File $backupPath @backupArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $grant = Join-Path $PSScriptRoot '..\data\activation\customer-release.json'
    if ($Action -eq 'Backup' -and (Test-Path -LiteralPath $grant -PathType Leaf)) {
        . (Join-Path $PSScriptRoot 'Test Local Docker.ps1')
        $activationLock = [System.Threading.Mutex]::new($false, 'Local\TOEFLHouseERP.InternalActivation')
        $held = $false
        try {
            try { $held = $activationLock.WaitOne(0) }
            catch [System.Threading.AbandonedMutexException] { $held = $true }
            if (-not $held) { throw 'The ERP is completing another first-use operation.' }
            Assert-LocalDockerEngine
            $identityVerifier = Join-Path $PSScriptRoot 'Verify Package Image.ps1'
            $web = @(& (Join-Path $PSHOME 'powershell.exe') -NoLogo -NoProfile -NonInteractive -File $identityVerifier -VerifyLoadedImage -GetVerifiedWebContainer)
            if ($LASTEXITCODE -ne 0 -or $web.Count -ne 1 -or $web[0] -cnotmatch '^[a-f0-9]{64}$') {
                throw 'The verified ERP service is unavailable.'
            }
            Assert-LocalDockerEngine
            $arguments = @('exec', '--user', 'frappe', $web[0],
                '/product/activate.py')
            $siteStatus = @(& docker.exe @arguments status)
            if ($LASTEXITCODE -ne 0) { throw 'The first-use status could not be verified.' }
            # A routine backup on a site already in use is not an activation.
            if ($siteStatus -ccontains 'Site operational mode: PRODUCTION') { exit 0 }
            if ($siteStatus -cnotcontains 'Site operational mode: REFUSED') {
                throw 'The current site mode cannot use first-use authorization.'
            }
            & docker.exe @arguments customer-activate --confirm toeflhouse.localhost
            exit $LASTEXITCODE
        } catch {
            [Console]::Error.WriteLine('The backup succeeded. ERP first-use authorization could not finish: ' + $_.Exception.Message)
            exit 1
        } finally {
            if ($held) { $activationLock.ReleaseMutex() }
            $activationLock.Dispose()
        }
    }
    exit 0
}
$scriptPath = Join-Path $PSScriptRoot $scriptNames[$Action]
if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
    [Console]::Error.WriteLine("The selected product launcher is missing.")
    exit 1
}
# This is inherited only by the child process. It disables CMD pause and
# printing initial Administrator credentials to redirectable console output.
$env:TH_GUI_MODE = "1"
try {
    & $scriptPath
    if ($LASTEXITCODE -ne 0) { exit 1 }
    if ($Action -eq 'Install') {
        & powershell.exe -NoLogo -NoProfile -NonInteractive -STA -File (Join-Path $PSScriptRoot 'Create ERP Desktop Shortcut.ps1')
        if ($LASTEXITCODE -ne 0) {
            Write-Output '[TH_SHORTCUT] The desktop shortcut needs attention. Open View Details.'
        }
    }
    exit 0
} catch {
    [Console]::Error.WriteLine("The operation failed; see product service status.")
    exit 1
}
