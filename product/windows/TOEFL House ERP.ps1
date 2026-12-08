param([switch]$SmokeTest, [switch]$AutoInstall, [switch]$DailyOpen, [switch]$Management)
# TOEFL House ERP - Windows graphical launcher.
# A customer uses the root .vbs shortcut; no console, Git or typed commands.
# Supports Windows PowerShell 5.1 and the existing guarded CMD lifecycle.
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$productRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$worker = Join-Path $PSScriptRoot "Run TOEFL House ERP.ps1"
$credentialFile = Join-Path $productRoot "data\sites\toeflhouse.localhost\private\first-run-credentials.txt"
$guideFile = Join-Path $PSScriptRoot "OWNER ACCEPTANCE GUIDE.txt"
$handbookFile = Join-Path $PSScriptRoot "OWNER HANDBOOK.txt"
$dailyGuideFile = Join-Path $PSScriptRoot "DAILY USE GUIDE.txt"
$updaterStrings = Join-Path $PSScriptRoot "updater-strings.json"
$updateResultFile = Join-Path $productRoot "data\updates\last-result.json"
$logDirectory = Join-Path $env:LOCALAPPDATA "TOEFL House ERP\Launcher"
$desktopExe = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
$dockerCli = Join-Path $env:ProgramFiles "Docker\Docker\resources\bin\docker.exe"
$powershellExe = Join-Path $PSHOME "powershell.exe"
$script:process = $null
$script:activeAction = ""
$script:stdoutPath = ""
$script:stderrPath = ""
$script:lastCheckPath = ""

$form = New-Object System.Windows.Forms.Form
$form.Text = "TOEFL House ERP"
$form.StartPosition = "CenterScreen"
$form.ClientSize = New-Object System.Drawing.Size(720, 659)
$form.MinimumSize = New-Object System.Drawing.Size(736, 651)
$form.MaximizeBox = $false
$form.FormBorderStyle = "FixedDialog"
$form.BackColor = [System.Drawing.Color]::FromArgb(247, 249, 252)

# The official TOEFL House logo and its red (#e40613). The logo is decoration
# only: a missing or unreadable file never stops the launcher.
$brandRed = [System.Drawing.Color]::FromArgb(228, 6, 19)
$brandIconFile = Join-Path $PSScriptRoot "toefl-house.ico"
$brandLogoFile = Join-Path $PSScriptRoot "toefl-house-logo.png"
$script:brandIconLoaded = $false
$script:brandLogoLoaded = $false
try {
    if (Test-Path -LiteralPath $brandIconFile -PathType Leaf) {
        $form.Icon = New-Object System.Drawing.Icon($brandIconFile)
        $script:brandIconLoaded = $true
    }
} catch { $script:brandIconLoaded = $false }

$heading = New-Object System.Windows.Forms.Label
$heading.Text = "TOEFL House ERP"
$heading.Font = New-Object System.Drawing.Font("Segoe UI", 20, [System.Drawing.FontStyle]::Bold)
$heading.ForeColor = $brandRed
$heading.Location = New-Object System.Drawing.Point(28, 22)
$heading.Size = New-Object System.Drawing.Size(500, 44)
$form.Controls.Add($heading)

try {
    if (Test-Path -LiteralPath $brandLogoFile -PathType Leaf) {
        # Read the bytes first so the file is never locked while the window is open.
        $logoStream = New-Object System.IO.MemoryStream(,[System.IO.File]::ReadAllBytes($brandLogoFile))
        $logoBox = New-Object System.Windows.Forms.PictureBox
        $logoBox.Image = [System.Drawing.Image]::FromStream($logoStream)
        # Zoom keeps the logo's own proportions inside the box.
        $logoBox.SizeMode = [System.Windows.Forms.PictureBoxSizeMode]::Zoom
        $logoBox.BackColor = [System.Drawing.Color]::White
        $logoBox.Location = New-Object System.Drawing.Point(540, 14)
        $logoBox.Size = New-Object System.Drawing.Size(150, 78)
        $form.Controls.Add($logoBox)
        $script:brandLogoLoaded = $true
    }
} catch { $script:brandLogoLoaded = $false }

$subheading = New-Object System.Windows.Forms.Label
$subheading.Text = "Install and manage your course system without a command window."
$subheading.Font = New-Object System.Drawing.Font("Segoe UI", 10)
$subheading.Location = New-Object System.Drawing.Point(30, 73)
$subheading.Size = New-Object System.Drawing.Size(500, 25)
$form.Controls.Add($subheading)

$status = New-Object System.Windows.Forms.Label
$status.Text = "Choose Install on a new computer, or Open on an existing installation."
$status.Font = New-Object System.Drawing.Font("Segoe UI", 10)
$status.Location = New-Object System.Drawing.Point(30, 122)
$status.Size = New-Object System.Drawing.Size(655, 60)
$status.AutoEllipsis = $true
$form.Controls.Add($status)

$progress = New-Object System.Windows.Forms.ProgressBar
$progress.Location = New-Object System.Drawing.Point(30, 190)
$progress.Size = New-Object System.Drawing.Size(656, 15)
$progress.Style = [System.Windows.Forms.ProgressBarStyle]::Continuous
$form.Controls.Add($progress)

function New-LauncherButton([string]$title, [int]$left, [int]$top, [int]$width) {
    $button = New-Object System.Windows.Forms.Button
    $button.Text = $title
    $button.Location = New-Object System.Drawing.Point($left, $top)
    $button.Size = New-Object System.Drawing.Size($width, 39)
    $button.Font = New-Object System.Drawing.Font("Segoe UI", 10)
    $button.FlatStyle = "System"
    $form.Controls.Add($button)
    return $button
}

$install = New-LauncherButton "Install" 30 229 145
$open = New-LauncherButton "Open / Start" 185 229 145
$repair = New-LauncherButton "Repair" 340 229 145
$stop = New-LauncherButton "Stop" 495 229 145
$dockerButton = New-LauncherButton "Prepare This Computer" 30 285 205
$credentials = New-LauncherButton "View Administrator Login" 248 285 222
$logButton = New-LauncherButton "View Details" 485 285 155
$checkButton = New-LauncherButton "Check This PC" 30 339 165
$guideButton = New-LauncherButton "Owner Readiness Guide" 205 339 235
$dailyGuideButton = New-LauncherButton "How to Use" 450 339 190
$copyStatusButton = New-LauncherButton "Copy Safe Support Status" 30 395 275
$handbookButton = New-LauncherButton "Owner Handbook" 315 395 220
# Updates are deliberately separate from Install and Repair: a customer can
# check for a signed release without any lifecycle action being reachable.
$updateButton = New-LauncherButton "Check for Updates" 30 451 269
$installUpdateButton = New-LauncherButton "Install Update" 309 451 220
$configureUpdatesButton = New-LauncherButton "Configure Updates" 539 451 143
$configureUpdatesButton.Visible = $false
$backupButton = New-LauncherButton "Back Up Now" 30 507 269
$verifyBackupButton = New-LauncherButton "Verify Backup" 309 507 220
$internalTools = Test-Path -LiteralPath (Join-Path $productRoot 'prerequisites\vendor-downloads.json') -PathType Leaf
# Visibility only. The application verifies the actual release signature and
# backup before assigning the first Owner or enabling real operations.
$customerDelivery = $internalTools -and
    (Test-Path -LiteralPath (Join-Path $productRoot 'release\customer-release.json') -PathType Leaf) -and
    (Test-Path -LiteralPath (Join-Path $productRoot 'release\customer-release.sig.json') -PathType Leaf)
# Local activation requires an authenticated Course Owner and verified backup.
$ownerActivation = New-LauncherButton "Activate for Daily Use" 30 559 318
$privateHttps = New-LauncherButton "Private HTTPS" 358 559 142
$dariGuide = New-LauncherButton "Owner Guide - Dari" 510 559 172
$onlineAccess = New-LauncherButton "Connect Online Access" 30 607 318
$onlineAccess.Visible = $internalTools -and (-not $customerDelivery)
$powerButton = New-LauncherButton "Server power settings" 358 607 324
$healthButton = New-LauncherButton "System health" 30 287 318
$healthButton.Visible = $internalTools -and (-not $customerDelivery)
$advancedButton = New-LauncherButton "Advanced settings" 30 705 318
$powerButton.Visible = $internalTools -and (-not $customerDelivery)
$advancedButton.Visible = $internalTools -and (-not $customerDelivery)
$script:advancedView = $false
foreach ($button in @($ownerActivation, $privateHttps, $dariGuide)) {
    $button.Visible = $internalTools
}
if ($customerDelivery) {
    $ownerActivation.Visible = $false
}
$script:outputTask = $null
$script:errorTask = $null
if ($internalTools) { $form.ClientSize = New-Object System.Drawing.Size(720, 768) }

$disclaimer = New-Object System.Windows.Forms.Label
$disclaimer.Text = "Windows setup uses the included installers. Real business use requires owner configuration and release approval."
$disclaimer.Font = New-Object System.Drawing.Font("Segoe UI", 9)
$disclaimer.ForeColor = [System.Drawing.Color]::FromArgb(96, 105, 119)
$disclaimer.Location = if ($internalTools) {
    New-Object System.Drawing.Point(30, 660)
} else { New-Object System.Drawing.Point(30, 583) }
if ($internalTools) {
    $disclaimer.Text = "Setup verifies Windows prerequisites. Use practice records only until the Course Owner selects Activate for Daily Use."
}
$disclaimer.Size = New-Object System.Drawing.Size(655, 47)
$form.Controls.Add($disclaimer)

# A compact owner view reuses the same guarded actions; advanced controls
# are not duplicated or reimplemented. Provider/signed delivery is unchanged.
$advancedOnly = @($repair, $stop, $dockerButton, $credentials, $logButton,
    $guideButton, $dailyGuideButton, $copyStatusButton, $handbookButton,
    $updateButton, $installUpdateButton, $verifyBackupButton, $privateHttps, $dariGuide, $configureUpdatesButton)
$allOwnerButtons = @($install, $open, $backupButton, $checkButton, $ownerActivation,
    $onlineAccess, $powerButton, $healthButton) + $advancedOnly
$originalBounds = @{}
foreach ($b in $allOwnerButtons) { $originalBounds[$b] = $b.Bounds }
function Set-OwnerView([switch]$LayoutSmokeTest, [switch]$InstallationSmokeTest) {
    if (-not $LayoutSmokeTest -and (-not $internalTools -or $customerDelivery -or $SmokeTest)) { return }
    $site = Test-Path -LiteralPath (Join-Path $productRoot 'data\sites\toeflhouse.localhost\site_config.json') -PathType Leaf
    $hasClaim = (Test-Path -LiteralPath (Join-Path $productRoot 'data\.installation-claim')) -or
        (Test-Path -LiteralPath (Join-Path $productRoot 'data\secrets\db.env')) -or $site
    if ($LayoutSmokeTest) { $site = $true; $hasClaim = $true }
    $form.AutoScroll = $true
    $availableHeight = [Math]::Max(350, [System.Windows.Forms.Screen]::FromControl($form).WorkingArea.Height - 90)
    # First installation is not an administration session. Keep the same
    # guarded worker, but show only its status and progress until it exits.
    if ($InstallationSmokeTest -or ($AutoInstall -and $script:process -and $script:activeAction -eq "Install")) {
        foreach ($b in $allOwnerButtons) { $b.Visible = $false }
        $advancedButton.Visible = $false
        $subheading.Text = "Installing your institute system"
        $disclaimer.Text = "Setup manages required components. Windows may ask for approval or a restart."
        $disclaimer.Location = New-Object System.Drawing.Point(30, 238)
        $form.MinimumSize = New-Object System.Drawing.Size(680, 340)
        $form.AutoScrollMinSize = New-Object System.Drawing.Size(0, 300)
        $form.ClientSize = New-Object System.Drawing.Size(720, 300)
        return
    }
    $subheading.Text = "Install and manage your course system without a command window."
    $disclaimer.Text = "Setup verifies Windows prerequisites. Use practice records only until the Course Owner selects Activate for Daily Use."
    $advancedButton.Visible = $true
    $form.MinimumSize = New-Object System.Drawing.Size(680, 440)
    if ($script:advancedView) {
        foreach ($b in $allOwnerButtons) { $b.Bounds = $originalBounds[$b]; $b.Visible = $true }
        $healthButton.Visible = $false
        $configureUpdatesButton.Visible = $site -and $internalTools -and (-not $customerDelivery)
        $advancedButton.Text = 'Back to simple view'
        $advancedButton.Location = New-Object System.Drawing.Point(30, 717)
        $disclaimer.Location = New-Object System.Drawing.Point(30, 660)
        $form.AutoScrollMinSize = New-Object System.Drawing.Size(0, 768)
        $form.ClientSize = New-Object System.Drawing.Size(720, ([Math]::Min(768, $availableHeight)))
        return
    }
    foreach ($b in $allOwnerButtons) { $b.Visible = $false }
    $primary = if ($hasClaim) { $open } else { $install }
    $primary.Bounds = New-Object System.Drawing.Rectangle(30, 229, 652, 46)
    $primary.Visible = $true
    $healthButton.Bounds = New-Object System.Drawing.Rectangle(30, 287, 318, 39)
    $healthButton.Visible = $true
    $powerButton.Bounds = New-Object System.Drawing.Rectangle(364, 287, 318, 39)
    $powerButton.Visible = $true
    if ($site) {
        $backupButton.Bounds = New-Object System.Drawing.Rectangle(30, 337, 318, 39)
        $backupButton.Visible = $true
        $onlineAccess.Bounds = New-Object System.Drawing.Rectangle(364, 337, 318, 39)
        $onlineAccess.Visible = $true
        $ownerActivation.Bounds = New-Object System.Drawing.Rectangle(30, 387, 652, 39)
        $ownerActivation.Visible = (Test-FirstRunPending)
    }
    $advancedButton.Text = 'Advanced settings and support'
    $advancedButton.Location = New-Object System.Drawing.Point(30, 437)
    $disclaimer.Location = New-Object System.Drawing.Point(30, 491)
    $form.AutoScrollMinSize = New-Object System.Drawing.Size(0, 552)
    $form.ClientSize = New-Object System.Drawing.Size(720, ([Math]::Min(552, $availableHeight)))
}

# The read-only check can finish writing its complete report before the
# wrapper process has exited. Do not make safe copying depend on ExitCode,
# a second button refresh or a working Docker engine. Every candidate is still
# fully validated against literal allowed fields when the user clicks Copy.
function Get-CompletedCheckPath {
    if ($script:activeAction -ne "Check") { return "" }
    $candidate = if ($script:lastCheckPath) { $script:lastCheckPath } else { $script:stdoutPath }
    if (-not $candidate -or -not (Test-Path -LiteralPath $candidate -PathType Leaf)) { return "" }
    try {
        $firstLines = @(Get-Content -LiteralPath $candidate -TotalCount 2 -ErrorAction Stop)
        $lastLine = @(Get-Content -LiteralPath $candidate -Tail 1 -ErrorAction Stop)
        if ($firstLines -cnotcontains "TOEFL HOUSE ERP - READ-ONLY TECHNICAL CHECK" -or
            $lastLine.Count -ne 1 -or
            $lastLine[0] -cne "End of read-only PC check.") {
            return ""
        }
        return $candidate
    } catch {
        return ""
    }
}

# Update results are rendered only from fixed catalogue text. The result file
# can never inject a free-text message, URL or command into this window.
function Get-UpdaterCatalog {
    if (-not (Test-Path -LiteralPath $updaterStrings -PathType Leaf)) { return $null }
    try {
        $encoding = New-Object System.Text.UTF8Encoding($false, $true)
        $catalog = [System.IO.File]::ReadAllText($updaterStrings, $encoding) | ConvertFrom-Json -ErrorAction Stop
    } catch {
        return $null
    }
    if ($null -eq $catalog -or $catalog.schema_version -ne 1 -or
        $catalog.document_type -cne "toefl-house-erp-updater-strings" -or
        $catalog.language -cne "en" -or $catalog.fallback -cne "en") {
        return $null
    }
    return $catalog
}

function Get-UpdaterText([string]$Section, [string]$Key) {
    $catalog = Get-UpdaterCatalog
    if ($null -eq $catalog) { return $null }
    $entries = $catalog.$Section
    if ($null -eq $entries) { return $null }
    $entry = $entries.$Key
    if ($null -eq $entry) { return $null }
    if (-not ($entry.en -is [string]) -or [string]::IsNullOrWhiteSpace($entry.en)) { return $null }
    return $entry
}

function Get-UpdateResult {
    if (-not (Test-Path -LiteralPath $updateResultFile -PathType Leaf)) { return $null }
    try {
        $item = Get-Item -LiteralPath $updateResultFile -Force
        if ($item.Length -gt 65536) { return $null }
        $encoding = New-Object System.Text.UTF8Encoding($false, $true)
        $result = [System.IO.File]::ReadAllText($updateResultFile, $encoding) | ConvertFrom-Json -ErrorAction Stop
    } catch {
        return $null
    }
    if ($null -eq $result -or $result.document_type -cne "toefl-house-erp-updater-result") { return $null }
    $statuses = @("update-available", "up-to-date", "refused", "failed", "completed",
                  "recovery-required", "cancelled", "busy", "not-configured")
    if ($statuses -cnotcontains ([string]$result.status)) { return $null }
    $section = [string]$result.message_section
    if (@("messages", "launcher") -cnotcontains $section) { return $null }
    $entry = Get-UpdaterText $section ([string]$result.message_key)
    if ($null -eq $entry) { return $null }
    $version = ""
    if ([string]$result.version -match '^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$') { $version = [string]$result.version }
    return [pscustomobject]@{ en = $entry.en; version = $version; status = [string]$result.status }
}

function Show-UpdateResult {
    $result = Get-UpdateResult
    if ($null -eq $result) { return "" }
    $body = $result.en
    if ($result.version) {
        $body = $body + [Environment]::NewLine + [Environment]::NewLine + "Version: " + $result.version
    }
    $icon = [System.Windows.Forms.MessageBoxIcon]::Information
    if ($result.status -eq "refused" -or $result.status -eq "failed" -or $result.status -eq "recovery-required") {
        $icon = [System.Windows.Forms.MessageBoxIcon]::Warning
    }
    [System.Windows.Forms.MessageBox]::Show($body, "TOEFL House ERP update",
        [System.Windows.Forms.MessageBoxButtons]::OK, $icon) | Out-Null
    return $result.en
}

function Set-Busy([bool]$busy) {
    foreach ($button in @($install, $open, $repair, $stop, $dockerButton, $checkButton, $guideButton, $handbookButton, $dailyGuideButton, $copyStatusButton, $updateButton, $installUpdateButton, $backupButton, $verifyBackupButton)) {
        $button.Enabled = -not $busy
    }
    $siteConfigured = Test-Path -LiteralPath (Join-Path $productRoot 'data\sites\toeflhouse.localhost\site_config.json') -PathType Leaf
    $receiptPresent = Test-Path -LiteralPath (Join-Path $productRoot 'data\activation\backup-receipt.json') -PathType Leaf
    $backupButton.Enabled = (-not $busy) -and $siteConfigured
    $verifyBackupButton.Enabled = (-not $busy) -and $siteConfigured -and $receiptPresent
    # The first-run wizard behind this button resumes at the first unfinished step.
    $ownerActivation.Enabled = (-not $customerDelivery) -and (-not $busy) -and $siteConfigured
    $privateHttps.Enabled = (-not $busy) -and $siteConfigured
    $onlineAccess.Enabled = (-not $busy) -and $siteConfigured -and $internalTools -and (-not $customerDelivery)
    $powerButton.Enabled = (-not $busy) -and $internalTools -and (-not $customerDelivery)
    $healthButton.Enabled = (-not $busy) -and $internalTools -and (-not $customerDelivery)
    $configureUpdatesButton.Enabled = (-not $busy) -and $siteConfigured -and $internalTools -and (-not $customerDelivery)
    $advancedButton.Enabled = -not $busy
    $dariGuide.Enabled = -not $busy
    $credentials.Enabled = (-not $busy) -and (Test-Path -LiteralPath $credentialFile -PathType Leaf)
    $guideButton.Enabled = (-not $busy) -and (Test-Path -LiteralPath $guideFile -PathType Leaf)
    $handbookButton.Enabled = (-not $busy) -and (Test-Path -LiteralPath $handbookFile -PathType Leaf)
    $dailyGuideButton.Enabled = (-not $busy) -and (Test-Path -LiteralPath $dailyGuideFile -PathType Leaf)
    # A finished, read-only status is safe to copy even if the child process
    # is still closing, and even if Docker cannot be reached on this PC.
    $copyStatusButton.Enabled = [bool](Get-CompletedCheckPath)
    $logButton.Enabled = ((-not $busy) -and [bool]$script:stdoutPath -and (Test-Path -LiteralPath $script:stdoutPath -PathType Leaf))
    if ($busy) {
        $progress.Style = [System.Windows.Forms.ProgressBarStyle]::Marquee
    } else {
        $progress.Style = [System.Windows.Forms.ProgressBarStyle]::Continuous
    }
    Set-OwnerView
}

function Test-DockerClient {
    if (Get-Command docker -ErrorAction SilentlyContinue) { return $true }
    foreach ($bin in @("$env:ProgramFiles\Docker\Docker\resources\bin",
                       "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin")) {
        if (Test-Path -LiteralPath (Join-Path $bin 'docker.exe') -PathType Leaf) {
            $env:PATH = $bin + ';' + $env:PATH
            return $true
        }
    }
    return $false
}

# Daily access is read-only. Do not use a generic HTTP response as evidence
# of ERP identity, and do not start or reconfigure an already running site.
function Get-DailyOpenState {
    try {
        if (-not (Test-DockerClient)) { return 'unavailable' }
        . (Join-Path $PSScriptRoot 'Test Local Docker.ps1')
        Assert-LocalDockerEngine
        . (Join-Path $PSScriptRoot 'Test Existing Installation.ps1')
        Test-ExistingInstallation -ProductRoot $productRoot
        $web = @(& $powershellExe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'Verify Package Image.ps1') -VerifyLoadedImage -GetVerifiedWebContainer 2>$null)
        if ($LASTEXITCODE -ne 0 -or $web.Count -ne 1 -or $web[0] -cnotmatch '^[0-9a-f]{64}$') { return 'unavailable' }
        $binding = @(& docker port $web[0] '8000/tcp' 2>$null)
        if ($LASTEXITCODE -ne 0 -or $binding.Count -ne 1 -or $binding[0].Trim() -cne '127.0.0.1:8000') { return 'unavailable' }
        $page = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/' -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
        if ([int]$page.StatusCode -ne 200 -or $page.BaseResponse.ResponseUri.Host -cne '127.0.0.1' -or
            $page.BaseResponse.ResponseUri.Port -ne 8000 -or $page.BaseResponse.ResponseUri.Scheme -cne 'http') { return 'unavailable' }
        try { Test-ProductServicesReady; return 'ready' }
        catch { return 'web-only' }
    } catch { return 'unavailable' }
}

function Start-LauncherAction([string]$action, [string]$backupDrive = "") {
    if ($null -ne $script:process) { return }
    # Any attempted lifecycle action invalidates the previous PC check.
    $script:lastCheckPath = ""
    Set-Busy $false
    if ($action -notin @("Check", "Install", "Prepare", "VerifyBackup") -and -not (Test-DockerClient)) {
        $status.Text = "Docker Desktop is missing. Use Prepare This Computer, or Check This PC for details."
        return
    }
    if ($action -eq "Install" -and -not (Test-Path -LiteralPath (Join-Path $productRoot "release\toefl-house-erp-app.tar"))) {
        # The customer installer has no source-build path.  Never present
        # a developer checkout as a usable one-click customer installer:
        # even an affirmative prompt cannot manufacture the signed package.
        $status.Text = "This customer package is incomplete. Ask your provider for a complete TOEFL House ERP installer."
        [System.Windows.Forms.MessageBox]::Show(
            "The prebuilt application image is missing. No installation was started, and your existing ERP data was not changed. Request a complete package from your provider.",
            "Incomplete customer package", [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
        return
    }
    try {
        [System.IO.Directory]::CreateDirectory($logDirectory) | Out-Null
        $runId = [guid]::NewGuid().ToString("N")
        $script:stdoutPath = Join-Path $logDirectory "$runId.out.txt"
        $script:stderrPath = Join-Path $logDirectory "$runId.err.txt"
        $script:activeAction = $action
        $args = @("-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                  "-WindowStyle", "Hidden", "-File", ('"' + $worker + '"'),
                  "-Action", $action)
        if ($backupDrive) { $args += @("-BackupDrive", $backupDrive) }
        $launch = @{
            FilePath = $powershellExe
            ArgumentList = $args
            WorkingDirectory = $productRoot
            WindowStyle = "Hidden"
            PassThru = $true
            RedirectStandardOutput = $script:stdoutPath
            RedirectStandardError = $script:stderrPath
        }
        $script:process = Start-Process @launch
        if ($action -eq "UpdateCheck" -or $action -eq "UpdateInstall") {
            # Updates may take several minutes but change nothing until every
            # check passes; the first installation message would be misleading.
            $status.Text = "The update workflow is running. Keep this window open. Your records are only touched after every check passes."
        } else {
            $status.Text = if ($action -eq "Install") { "Installing TOEFL House ERP. Setup manages the required components automatically." } else { "$action is running. Keep this window open." }
        }
        Set-Busy $true
    } catch {
        $script:process = $null
        Set-Busy $false
        $status.Text = "Could not start $action. Verify the package files and Windows permissions."
    }
}

function Start-InternalSetupForm([string]$FileName) {
    if (-not $internalTools -or $script:process) { return }
    $tool = Join-Path $PSScriptRoot $FileName
    if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) {
        $status.Text = "A required setup form is missing. Verify this installer."
        return
    }
    try {
        $child = Start-Process -FilePath $powershellExe -WindowStyle Hidden -PassThru -ArgumentList @(
            '-NoLogo', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $tool + '"')
        )
        if ($child -and $child.WaitForExit(1500) -and $child.ExitCode -ne 0) {
            $status.Text = "Could not open $FileName. Check Windows permissions or run View Details."
            [System.Windows.Forms.MessageBox]::Show(
                "Windows did not allow the setup window ($FileName) to stay open. No ERP data was changed.",
                "TOEFL House ERP", [System.Windows.Forms.MessageBoxButtons]::OK,
                [System.Windows.Forms.MessageBoxIcon]::Warning) | Out-Null
        }
    } catch {
        $status.Text = "Could not open $FileName. No ERP data was changed."
    }
}

function Invoke-InternalSetupDialog([string]$FileName, [string]$FriendlyName) {
    if (-not $internalTools -or $customerDelivery -or $script:process) { return }
    $tool = Join-Path $PSScriptRoot $FileName
    if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) {
        $status.Text = "$FriendlyName tool is missing. Use the verified installer."
        [System.Windows.Forms.MessageBox]::Show(
            "$FriendlyName could not be found in this installation folder. No ERP data was changed.",
            "TOEFL House ERP", [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Warning) | Out-Null
        return
    }
    try {
        $status.Text = "Opened $FriendlyName..."
        & $tool
        $status.Text = "$FriendlyName closed. ERP data remains protected."
    } catch {
        $status.Text = "$FriendlyName stopped safely. ERP data was not changed."
        [System.Windows.Forms.MessageBox]::Show(
            "$FriendlyName could not complete safely. No ERP data was changed.",
            "TOEFL House ERP", [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Warning) | Out-Null
    }
}

function Show-OwnerActivationDialog([string]$PrefillUser = "") {
    $dialog = New-Object System.Windows.Forms.Form
    $dialog.Text = "Activate TOEFL House ERP for daily use"
    $dialog.StartPosition = "CenterParent"
    $dialog.ClientSize = New-Object System.Drawing.Size(520, 330)
    $dialog.FormBorderStyle = "FixedDialog"
    $dialog.MaximizeBox = $false
    $dialog.MinimizeBox = $false
    if ($script:brandIconLoaded) { $dialog.Icon = $form.Icon }
    $intro = New-Object System.Windows.Forms.Label
    $intro.Text = "After activation this computer holds the institute's real records. Using the ERP on this one computer is fully supported; other computers are optional. A verified backup from today is required. Sign in with the Course Owner account."
    $intro.Font = New-Object System.Drawing.Font("Segoe UI", 10)
    $intro.Location = New-Object System.Drawing.Point(20, 16)
    $intro.Size = New-Object System.Drawing.Size(480, 82)
    $dialog.Controls.Add($intro)
    $userLabel = New-Object System.Windows.Forms.Label
    $userLabel.Text = "Course Owner email"
    $userLabel.Location = New-Object System.Drawing.Point(20, 108)
    $userLabel.Size = New-Object System.Drawing.Size(480, 20)
    $dialog.Controls.Add($userLabel)
    $userBox = New-Object System.Windows.Forms.TextBox
    $userBox.Location = New-Object System.Drawing.Point(20, 130)
    $userBox.Size = New-Object System.Drawing.Size(480, 24)
    $userBox.MaxLength = 140
    $userBox.Text = $PrefillUser
    $dialog.Controls.Add($userBox)
    $passwordLabel = New-Object System.Windows.Forms.Label
    $passwordLabel.Text = "Password"
    $passwordLabel.Location = New-Object System.Drawing.Point(20, 164)
    $passwordLabel.Size = New-Object System.Drawing.Size(480, 20)
    $dialog.Controls.Add($passwordLabel)
    $passwordBox = New-Object System.Windows.Forms.TextBox
    $passwordBox.Location = New-Object System.Drawing.Point(20, 186)
    $passwordBox.Size = New-Object System.Drawing.Size(480, 24)
    $passwordBox.UseSystemPasswordChar = $true
    $passwordBox.MaxLength = 256
    $dialog.Controls.Add($passwordBox)
    $confirm = New-Object System.Windows.Forms.CheckBox
    $confirm.Text = "I am the Course Owner and I approve real use of this ERP."
    $confirm.Location = New-Object System.Drawing.Point(20, 224)
    $confirm.Size = New-Object System.Drawing.Size(480, 24)
    $dialog.Controls.Add($confirm)
    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = "Activate"
    $ok.Location = New-Object System.Drawing.Point(290, 276)
    $ok.Size = New-Object System.Drawing.Size(100, 34)
    $ok.Enabled = $false
    $ok.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $dialog.Controls.Add($ok)
    $cancel = New-Object System.Windows.Forms.Button
    $cancel.Text = "Cancel"
    $cancel.Location = New-Object System.Drawing.Point(400, 276)
    $cancel.Size = New-Object System.Drawing.Size(100, 34)
    $cancel.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $dialog.Controls.Add($cancel)
    $dialog.AcceptButton = $ok
    $dialog.CancelButton = $cancel
    $refresh = { $ok.Enabled = $confirm.Checked -and $userBox.Text.Trim() -and $passwordBox.Text }
    $confirm.Add_CheckedChanged($refresh)
    $userBox.Add_TextChanged($refresh)
    $passwordBox.Add_TextChanged($refresh)
    try {
        if ($dialog.ShowDialog($form) -ne [System.Windows.Forms.DialogResult]::OK) { return $null }
        if (-not ($confirm.Checked -and $userBox.Text.Trim() -and $passwordBox.Text)) { return $null }
        return (@{ user = $userBox.Text.Trim(); password = $passwordBox.Text } | ConvertTo-Json -Compress)
    } finally {
        $passwordBox.Text = ""
        $dialog.Dispose()
    }
}

function Start-OwnerActivation([string]$PrefillUser = "") {
    if ($null -ne $script:process -or $customerDelivery) { return }
    if (-not (Test-DockerClient)) {
        $status.Text = "TOEFL House ERP is not running yet. Select Open / Start first."
        return
    }
    $request = Show-OwnerActivationDialog $PrefillUser
    if (-not $request) {
        $status.Text = "Activation cancelled. Nothing was changed."
        return
    }
    try {
        [System.IO.Directory]::CreateDirectory($logDirectory) | Out-Null
        $runId = [guid]::NewGuid().ToString("N")
        $script:stdoutPath = Join-Path $logDirectory "$runId.out.txt"
        $script:stderrPath = Join-Path $logDirectory "$runId.err.txt"
        $script:lastCheckPath = ""
        $script:activeAction = "OwnerActivate"
        $start = New-Object System.Diagnostics.ProcessStartInfo
        $start.FileName = $powershellExe
        $start.Arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $worker + '" -Action OwnerActivate'
        $start.WorkingDirectory = $productRoot
        $start.UseShellExecute = $false
        $start.CreateNoWindow = $true
        $start.RedirectStandardInput = $true
        $start.RedirectStandardOutput = $true
        $start.RedirectStandardError = $true
        $script:process = [System.Diagnostics.Process]::Start($start)
        $script:outputTask = $script:process.StandardOutput.ReadToEndAsync()
        $script:errorTask = $script:process.StandardError.ReadToEndAsync()
        # The sign-in travels only through the private input pipe, as base64
        # of UTF-8 text, and is never written to disk or a command line.
        $script:process.StandardInput.WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($request)))
        $script:process.StandardInput.Close()
        $request = $null
        $status.Text = "Checking the Course Owner sign-in, the installation and today's backup. Please wait..."
        Set-Busy $true
    } catch {
        $script:process = $null
        Set-Busy $false
        $status.Text = "Activation could not start. Nothing was changed."
    }
}

# ---- First-run wizard ----
# One branded sequence after installation: institute and Owner account,
# recovery kit, backup disk with an automatic verified first backup, then
# single-Owner activation. Each step runs the ERP's own native setup wizard,
# recovery-kit and audited backup code inside the verified ERP service. The
# Owner sees no commands, JSON, configuration or database passwords.
$script:wizardBusy = $false
$script:wizardPending = $false
$script:wizardOpenBrowser = $false
$script:wizardKitDrive = ""
$script:wizardOwner = ""
$script:wizardPassword = ""

function Test-FirstRunPending {
    # Only a hint for opening the wizard; the wizard itself asks the ERP.
    if ($customerDelivery -or -not $internalTools) { return $false }
    $privateFolder = Join-Path $productRoot 'data\sites\toeflhouse.localhost\private'
    try {
        return (@(Get-ChildItem -LiteralPath $privateFolder -Filter 'owner-activation-*.json' -File -ErrorAction Stop).Count -eq 0)
    } catch {
        return $true
    }
}

function New-WizardWindow([string]$title, [string]$intro, [int]$height) {
    $dialog = New-Object System.Windows.Forms.Form
    $dialog.Text = "TOEFL House ERP - " + $title
    $dialog.StartPosition = "CenterScreen"
    $dialog.ClientSize = New-Object System.Drawing.Size(580, $height)
    $dialog.FormBorderStyle = "FixedDialog"
    $dialog.MaximizeBox = $false
    $dialog.MinimizeBox = $false
    $dialog.ShowInTaskbar = $false
    $dialog.BackColor = [System.Drawing.Color]::White
    $dialog.Font = New-Object System.Drawing.Font("Segoe UI", 10)
    if ($script:brandIconLoaded) { $dialog.Icon = $form.Icon }
    $titleLabel = New-Object System.Windows.Forms.Label
    $titleLabel.Text = $title
    $titleLabel.Font = New-Object System.Drawing.Font("Segoe UI", 15, [System.Drawing.FontStyle]::Bold)
    $titleLabel.ForeColor = $brandRed
    $titleLabel.Location = New-Object System.Drawing.Point(20, 16)
    $titleLabel.Size = New-Object System.Drawing.Size(420, 36)
    $dialog.Controls.Add($titleLabel)
    if ($script:brandLogoLoaded) {
        $logo = New-Object System.Windows.Forms.PictureBox
        $logo.Image = $logoBox.Image
        $logo.SizeMode = [System.Windows.Forms.PictureBoxSizeMode]::Zoom
        $logo.Location = New-Object System.Drawing.Point(450, 10)
        $logo.Size = New-Object System.Drawing.Size(110, 56)
        $dialog.Controls.Add($logo)
    }
    $introLabel = New-Object System.Windows.Forms.Label
    $introLabel.Text = $intro
    $introLabel.Location = New-Object System.Drawing.Point(20, 72)
    $introLabel.Size = New-Object System.Drawing.Size(540, 66)
    $dialog.Controls.Add($introLabel)
    return $dialog
}

function Add-WizardField($dialog, [string]$label, [int]$top, [bool]$secret, [int]$maximum) {
    $caption = New-Object System.Windows.Forms.Label
    $caption.Text = $label
    $caption.Location = New-Object System.Drawing.Point(20, $top)
    $caption.Size = New-Object System.Drawing.Size(540, 20)
    $dialog.Controls.Add($caption)
    $box = New-Object System.Windows.Forms.TextBox
    $box.Location = New-Object System.Drawing.Point(20, ($top + 22))
    $box.Size = New-Object System.Drawing.Size(540, 24)
    $box.MaxLength = $maximum
    $box.UseSystemPasswordChar = $secret
    $dialog.Controls.Add($box)
    return $box
}

function Add-WizardProblem($dialog, [string]$message, [int]$top) {
    $problemLabel = New-Object System.Windows.Forms.Label
    $problemLabel.Text = $message
    $problemLabel.ForeColor = $brandRed
    $problemLabel.Location = New-Object System.Drawing.Point(20, $top)
    $problemLabel.Size = New-Object System.Drawing.Size(540, 42)
    $dialog.Controls.Add($problemLabel)
}

function Add-WizardButtons($dialog, [string]$okText) {
    $height = $dialog.ClientSize.Height
    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = $okText
    $ok.Location = New-Object System.Drawing.Point(330, ($height - 52))
    $ok.Size = New-Object System.Drawing.Size(120, 36)
    $ok.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $dialog.Controls.Add($ok)
    $later = New-Object System.Windows.Forms.Button
    $later.Text = "Later"
    $later.Location = New-Object System.Drawing.Point(460, ($height - 52))
    $later.Size = New-Object System.Drawing.Size(100, 36)
    $later.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $dialog.Controls.Add($later)
    $dialog.AcceptButton = $ok
    $dialog.CancelButton = $later
}

function Show-WizardMessage([string]$text, [string]$title, [bool]$warning) {
    $icon = if ($warning) { [System.Windows.Forms.MessageBoxIcon]::Warning } else { [System.Windows.Forms.MessageBoxIcon]::Information }
    [System.Windows.Forms.MessageBox]::Show($form, $text, $title,
        [System.Windows.Forms.MessageBoxButtons]::OK, $icon) | Out-Null
}

function Invoke-WizardWorker([string]$arguments, [string]$inputText, [bool]$keepLog) {
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $powershellExe
    $start.Arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $worker + '" ' + $arguments
    $start.WorkingDirectory = $productRoot
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $child = [System.Diagnostics.Process]::Start($start)
    try {
        $outputTask = $child.StandardOutput.ReadToEndAsync()
        $errorTask = $child.StandardError.ReadToEndAsync()
        # Private details travel only through the input pipe, as base64 of
        # UTF-8 text; they are never written to disk or a command line.
        if ($inputText) {
            $child.StandardInput.WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($inputText)))
        }
        $child.StandardInput.Close()
        $inputText = $null
        while (-not $child.HasExited) {
            [System.Windows.Forms.Application]::DoEvents()
            Start-Sleep -Milliseconds 150
        }
        $child.WaitForExit()
        $output = [string]$outputTask.Result
        if ($keepLog) {
            # Only non-secret operations (the backup) are kept for View Details.
            try {
                [System.IO.Directory]::CreateDirectory($logDirectory) | Out-Null
                $runId = [guid]::NewGuid().ToString("N")
                $script:stdoutPath = Join-Path $logDirectory "$runId.out.txt"
                $script:stderrPath = Join-Path $logDirectory "$runId.err.txt"
                [System.IO.File]::WriteAllText($script:stdoutPath, $output)
                [System.IO.File]::WriteAllText($script:stderrPath, [string]$errorTask.Result)
            } catch { }
        }
        return @{ Code = $child.ExitCode; Lines = @($output -split "`r?`n") }
    } finally {
        $child.Dispose()
    }
}

function Invoke-WizardTask([string]$arguments, [string]$inputText, [string]$waitText, [bool]$keepLog) {
    $wait = New-WizardWindow "Please wait" $waitText 170
    $wait.ControlBox = $false
    $wait.Add_FormClosing({ param($sender, $eventArgs) if ($script:wizardBusy) { $eventArgs.Cancel = $true } })
    $bar = New-Object System.Windows.Forms.ProgressBar
    $bar.Style = [System.Windows.Forms.ProgressBarStyle]::Marquee
    $bar.Location = New-Object System.Drawing.Point(20, 140)
    $bar.Size = New-Object System.Drawing.Size(540, 16)
    $wait.Controls.Add($bar)
    $script:wizardBusy = $true
    $form.Enabled = $false
    try {
        $wait.Show($form)
        [System.Windows.Forms.Application]::DoEvents()
        return (Invoke-WizardWorker $arguments $inputText $keepLog)
    } catch {
        return @{ Code = 1; Lines = @('[TH_PROBLEM] This step could not start. Nothing was activated. Try again.') }
    } finally {
        $script:wizardBusy = $false
        $wait.Close()
        $wait.Dispose()
        $form.Enabled = $true
    }
}

function Invoke-SetupStep([string]$step, [string]$request, [string]$waitText) {
    $outcome = Invoke-WizardTask ('-Action Setup -SetupStep ' + $step) $request $waitText $false
    $request = $null
    $resultLine = @($outcome.Lines | Where-Object { $_.StartsWith('[TH_RESULT] ') } | Select-Object -Last 1)
    if ($outcome.Code -eq 0 -and $resultLine.Count) {
        try { return @{ Ok = $true; Value = ($resultLine[0].Substring(12) | ConvertFrom-Json) } } catch { }
    }
    $problemLine = @($outcome.Lines | Where-Object { $_.StartsWith('[TH_PROBLEM] ') } | Select-Object -Last 1)
    $message = if ($problemLine.Count) { $problemLine[0].Substring(13) } else { 'This step did not finish. Nothing was activated. Try again.' }
    return @{ Ok = $false; Message = $message }
}

function Complete-InstituteStep {
    $message = ""
    while ($true) {
        $dialog = New-WizardWindow "Step 1 of 4: Institute and Owner" "Enter the institute's name and create the Owner account. The Owner signs in to TOEFL House ERP with this email and password and can later add staff accounts." 470
        $instituteBox = Add-WizardField $dialog "Institute name" 140 $false 100
        $instituteBox.Text = "The TOEFL House"
        $nameBox = Add-WizardField $dialog "Owner's full name" 192 $false 100
        $emailBox = Add-WizardField $dialog "Owner's email (used to sign in)" 244 $false 140
        $passwordBox = Add-WizardField $dialog "Password (at least 10 characters, letters and numbers)" 296 $true 128
        $repeatBox = Add-WizardField $dialog "Type the password again" 348 $true 128
        if ($message) { Add-WizardProblem $dialog $message 400 }
        Add-WizardButtons $dialog "Next"
        try {
            if ($dialog.ShowDialog($form) -ne [System.Windows.Forms.DialogResult]::OK) { return $false }
            $details = @{ institute = $instituteBox.Text.Trim(); full_name = $nameBox.Text.Trim()
                          email = $emailBox.Text.Trim(); password = $passwordBox.Text }
            $repeat = $repeatBox.Text
        } finally {
            $passwordBox.Text = ""
            $repeatBox.Text = ""
            $dialog.Dispose()
        }
        if (-not $details.institute -or -not $details.full_name -or -not $details.email) {
            $message = "Fill in every box."
            continue
        }
        if ($details.password -cne $repeat) {
            $message = "The two passwords are not the same. Type them again."
            continue
        }
        $repeat = $null
        $result = Invoke-SetupStep 'Institute' ($details | ConvertTo-Json -Compress) "Setting up the institute and the Owner account. This can take a few minutes..."
        if ($result.Ok) {
            $script:wizardOwner = $details.email
            $script:wizardPassword = $details.password
            return $true
        }
        $message = $result.Message
    }
}

# Drive letters are not physical disks: C: and D: may be partitions of
# the same device. Resolve the disk without writing anything. The backup
# worker independently enforces its own separate-disk check.
function Get-WizardPhysicalDisk([string]$letter) {
    if ($letter -notmatch '^[A-Za-z]:$') { return $null }
    try {
        $partition = @(Get-Partition -DriveLetter $letter.Substring(0, 1) -ErrorAction Stop)
        if ($partition.Count -ne 1 -or $null -eq $partition[0].DiskNumber) { return $null }
        $disk = Get-Disk -Number $partition[0].DiskNumber -ErrorAction Stop
        if ([string]$disk.BusType -in @("Unknown", "Virtual", "File Backed Virtual", "FileBackedVirtual", "Storage Spaces", "Spaces", "iSCSI")) { return $null }
        return $disk
    } catch { return $null }
}

function Save-RecoveryKit([byte[]]$kit) {
    $systemDrive = [System.IO.Path]::GetPathRoot($productRoot).TrimEnd('\')
    while ($true) {
        Show-WizardMessage "Insert a USB flash drive now, then save the recovery kit on it. Keep that USB drive in a safe place, away from this computer and the backup disk." "Save the recovery kit" $false
        $save = New-Object System.Windows.Forms.SaveFileDialog
        $save.Title = "Save the TOEFL House recovery kit"
        $save.FileName = "TOEFL-House-Recovery-Kit.gpg"
        $save.Filter = "TOEFL House recovery kit (*.gpg)|*.gpg"
        $save.OverwritePrompt = $true
        try {
            if ($save.ShowDialog($form) -ne [System.Windows.Forms.DialogResult]::OK) {
                $answer = [System.Windows.Forms.MessageBox]::Show($form,
                    "The recovery kit is not saved yet. Without it, backups can never be restored. Try again?",
                    "Recovery kit not saved", [System.Windows.Forms.MessageBoxButtons]::YesNo,
                    [System.Windows.Forms.MessageBoxIcon]::Warning)
                if ($answer -ne [System.Windows.Forms.DialogResult]::Yes) { return "" }
                continue
            }
            $drive = [System.IO.Path]::GetPathRoot($save.FileName).TrimEnd('\')
            $sourceDisk = Get-WizardPhysicalDisk $systemDrive
            $kitDisk = Get-WizardPhysicalDisk $drive
            if ($null -eq $sourceDisk -or $null -eq $kitDisk -or
                $kitDisk.Number -eq $sourceDisk.Number -or [string]$kitDisk.BusType -ne 'USB') {
                Show-WizardMessage "Choose a USB flash drive on a different physical disk from the ERP. A second partition or a network folder is not a safe recovery location." "Choose the USB flash drive" $true
                continue
            }
            # Never replace an earlier recovery kit, even if the dialog
            # permits the filename. It may be the only key to older backups.
            if (Test-Path -LiteralPath $save.FileName) {
                Show-WizardMessage "A file with this name already exists. Keep the earlier recovery kit and choose a new filename." "Choose a new filename" $true
                continue
            }
            $stream = [System.IO.File]::Open($save.FileName, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
            try { $stream.Write($kit, 0, $kit.Length); $stream.Flush($true) } finally { $stream.Dispose() }
            $written = [System.IO.File]::ReadAllBytes($save.FileName)
            if ([Convert]::ToBase64String($written) -cne [Convert]::ToBase64String($kit)) { throw "The saved copy does not match." }
            return $drive.ToUpperInvariant()
        } catch {
            Show-WizardMessage "The recovery kit could not be saved there. Choose another place on the USB flash drive." "Recovery kit not saved" $true
        } finally {
            $save.Dispose()
        }
    }
}

function Complete-RecoveryStep([bool]$recoveryConfigured) {
    $message = ""
    $publicKey = ""
    while ($true) {
        $needSignIn = -not ($script:wizardOwner -and $script:wizardPassword)
        $height = 300
        if ($needSignIn) { $height += 104 }
        $askPassphrase = -not $recoveryConfigured -and -not $publicKey
        if ($askPassphrase) { $height += 104 }
        $intro = if (-not $askPassphrase) {
            "The recovery kit is ready. Sign in as the Owner to switch on the nightly encrypted backup."
        } else {
            "Backups are encrypted. Only the recovery kit together with a recovery passphrase can open them. Choose a passphrase of at least 16 characters (for example four or five words), write it on paper and keep it safe."
        }
        $dialog = New-WizardWindow "Step 2 of 4: Recovery kit" $intro $height
        $top = 140
        $userBox = $null; $passwordBox = $null; $passphraseBox = $null; $repeatBox = $null
        if ($needSignIn) {
            $userBox = Add-WizardField $dialog "Owner's email" $top $false 140
            $userBox.Text = $script:wizardOwner
            $passwordBox = Add-WizardField $dialog "Owner's password" ($top + 52) $true 256
            $top += 104
        }
        if ($askPassphrase) {
            $passphraseBox = Add-WizardField $dialog "Recovery passphrase" $top $true 128
            $repeatBox = Add-WizardField $dialog "Type the recovery passphrase again" ($top + 52) $true 128
            $top += 104
        }
        if ($message) { Add-WizardProblem $dialog $message ($top + 4) }
        Add-WizardButtons $dialog "Next"
        try {
            if ($dialog.ShowDialog($form) -ne [System.Windows.Forms.DialogResult]::OK) { return $false }
            if ($needSignIn) {
                $script:wizardOwner = $userBox.Text.Trim()
                $script:wizardPassword = $passwordBox.Text
            }
            $passphrase = if ($passphraseBox) { $passphraseBox.Text } else { "" }
            $repeat = if ($repeatBox) { $repeatBox.Text } else { "" }
        } finally {
            foreach ($box in @($passwordBox, $passphraseBox, $repeatBox)) { if ($box) { $box.Text = "" } }
            $dialog.Dispose()
        }
        if (-not $script:wizardOwner -or -not $script:wizardPassword) {
            $message = "Enter the Owner's email and password."
            continue
        }
        if ($askPassphrase) {
            if ($passphrase -cne $repeat) {
                $message = "The two recovery passphrases are not the same. Type them again."
                continue
            }
            if ($passphrase.Length -lt 16) {
                $message = "Use a recovery passphrase of at least 16 characters."
                continue
            }
            $request = @{ user = $script:wizardOwner; password = $script:wizardPassword; passphrase = $passphrase } | ConvertTo-Json -Compress
            $passphrase = $null; $repeat = $null
            $created = Invoke-SetupStep 'RecoveryKit' $request "Creating and testing the encrypted recovery kit..."
            $request = $null
            if (-not $created.Ok) {
                if ($created.Message -like "*password is not correct*") { $script:wizardPassword = "" }
                $message = $created.Message
                continue
            }
            if ($created.Value.status -eq "created") {
                $drive = Save-RecoveryKit ([Convert]::FromBase64String([string]$created.Value.kit_b64))
                if (-not $drive) { return $false }
                $script:wizardKitDrive = $drive
                $publicKey = [string]$created.Value.public_key
            }
        }
        $request = @{ user = $script:wizardOwner; password = $script:wizardPassword; public_key = $publicKey } | ConvertTo-Json -Compress
        $configured = Invoke-SetupStep 'Backup' $request "Saving the nightly encrypted backup settings..."
        $request = $null
        if ($configured.Ok) { return $true }
        if ($configured.Message -like "*password is not correct*") { $script:wizardPassword = "" }
        # A saved kit stays valid: the retry keeps the same recovery key.
        $message = $configured.Message
    }
}

function Get-BackupDriveChoices {
    $systemDrive = [System.IO.Path]::GetPathRoot($productRoot).TrimEnd('\')
    $choices = @()
    $sourceDisk = Get-WizardPhysicalDisk $systemDrive
    $kitDisk = if ($script:wizardKitDrive) { Get-WizardPhysicalDisk $script:wizardKitDrive } else { $null }
    if ($null -eq $sourceDisk) { return ,$choices }
    foreach ($drive in [System.IO.DriveInfo]::GetDrives()) {
        try {
            if (-not $drive.IsReady) { continue }
            # Match the backup worker: fixed local disks only, including
            # USB hard disks/SSDs reported by Windows as fixed.
            if ($drive.DriveType -ne [System.IO.DriveType]::Fixed -or $drive.AvailableFreeSpace -le 1GB) { continue }
            $letter = $drive.Name.TrimEnd('\').ToUpperInvariant()
            if ($letter -ieq $systemDrive -or $letter -notmatch '^[A-Z]:$') { continue }
            $candidateDisk = Get-WizardPhysicalDisk $letter
            if ($null -eq $candidateDisk -or $candidateDisk.Number -eq $sourceDisk.Number) { continue }
            if ($null -ne $kitDisk -and $candidateDisk.Number -eq $kitDisk.Number) { continue }
            $label = if ($drive.VolumeLabel) { $drive.VolumeLabel } else { "Disk" }
            $free = [math]::Floor($drive.AvailableFreeSpace / 1GB)
            $choices += ("{0}  {1} ({2} GB free)" -f $letter, $label, $free)
        } catch { }
    }
    return ,$choices
}

function Complete-BackupStep {
    $message = ""
    while ($true) {
        $dialog = New-WizardWindow "Step 3 of 4: Backup disk" "Connect the backup disk (for example an external USB hard drive) and keep it connected. TOEFL House ERP makes an encrypted backup on it every night at 2:30 and checks it. The first backup starts now." 330
        $caption = New-Object System.Windows.Forms.Label
        $caption.Text = "Backup disk"
        $caption.Location = New-Object System.Drawing.Point(20, 144)
        $caption.Size = New-Object System.Drawing.Size(540, 20)
        $dialog.Controls.Add($caption)
        $list = New-Object System.Windows.Forms.ComboBox
        $list.DropDownStyle = [System.Windows.Forms.ComboBoxStyle]::DropDownList
        $list.Location = New-Object System.Drawing.Point(20, 166)
        $list.Size = New-Object System.Drawing.Size(420, 28)
        $dialog.Controls.Add($list)
        $refresh = New-Object System.Windows.Forms.Button
        $refresh.Text = "Refresh"
        $refresh.Location = New-Object System.Drawing.Point(450, 164)
        $refresh.Size = New-Object System.Drawing.Size(110, 30)
        $dialog.Controls.Add($refresh)
        $fill = {
            $list.Items.Clear()
            foreach ($choice in (Get-BackupDriveChoices)) { [void]$list.Items.Add($choice) }
            if ($list.Items.Count) { $list.SelectedIndex = 0 }
        }
        & $fill
        $refresh.Add_Click($fill)
        if (-not $message -and -not $list.Items.Count) {
            $message = "No separate disk is connected. Connect the backup disk, then select Refresh."
        }
        if ($message) { Add-WizardProblem $dialog $message 210 }
        Add-WizardButtons $dialog "Back Up Now"
        try {
            if ($dialog.ShowDialog($form) -ne [System.Windows.Forms.DialogResult]::OK) { return $false }
            $selected = [string]$list.SelectedItem
        } finally {
            $dialog.Dispose()
        }
        if (-not $selected) {
            $message = "Connect the backup disk, select Refresh, then choose it."
            continue
        }
        $drive = $selected.Substring(0, 2)
        # Refresh the disk identities after the dialog closes; a USB device
        # might have been unplugged or assigned another letter.
        $sourceDisk = Get-WizardPhysicalDisk ([System.IO.Path]::GetPathRoot($productRoot).TrimEnd('\'))
        $destinationDisk = Get-WizardPhysicalDisk $drive
        $kitDisk = if ($script:wizardKitDrive) { Get-WizardPhysicalDisk $script:wizardKitDrive } else { $null }
        if ($null -eq $sourceDisk -or $null -eq $destinationDisk -or
            $destinationDisk.Number -eq $sourceDisk.Number) {
            $message = "Choose a connected backup disk separate from the ERP's physical disk."
            continue
        }
        if ($script:wizardKitDrive -and ($drive -ieq $script:wizardKitDrive -or
            ($null -ne $kitDisk -and $destinationDisk.Number -eq $kitDisk.Number))) {
            $message = "Use a different disk from the USB flash drive that holds the recovery kit."
            continue
        }
        $outcome = Invoke-WizardTask ('-Action Backup -BackupDrive ' + $drive) "" "Making the first encrypted backup on $drive and checking it. This can take 5 to 30 minutes. Keep this computer on." $true
        if ($outcome.Code -eq 0) { return $true }
        $failure = @($outcome.Lines | Where-Object { $_.StartsWith('Backup/verification failed: ') } | Select-Object -Last 1)
        $message = if ($failure.Count) {
            $failure[0].Substring(28) + " Nothing was activated."
        } else {
            "The backup did not finish. Nothing was activated. Check the disk and try again."
        }
    }
}

function Start-FirstRunWizard {
    if ($null -ne $script:process -or $script:wizardBusy -or $customerDelivery -or -not $internalTools) { return }
    if (-not (Test-DockerClient)) {
        $status.Text = "TOEFL House ERP is not running yet. Select Open / Start first."
        return
    }
    $paused = "Setup is paused. Your progress is kept. Select Activate for Daily Use to continue."
    try {
        $state = Invoke-SetupStep 'Status' '' "Checking TOEFL House ERP..."
        if (-not $state.Ok) {
            $status.Text = $state.Message
            Show-WizardMessage $state.Message "TOEFL House ERP" $true
            return
        }
        $current = $state.Value
        if ($current.mode -eq "PRODUCTION") {
            $status.Text = "TOEFL House ERP is activated for daily use."
            return
        }
        if (-not $current.guided) {
            $status.Text = "This computer was not installed with the TOEFL House ERP Setup program. Contact support."
            return
        }
        if (-not $current.setup_complete) {
            if (-not (Complete-InstituteStep)) { $status.Text = $paused; return }
        }
        if (-not $current.recovery_configured -or -not $current.backup_on) {
            if (-not (Complete-RecoveryStep ([bool]$current.recovery_configured))) { $status.Text = $paused; return }
        }
        $receipt = Join-Path $productRoot 'data\activation\backup-receipt.json'
        $verifiedBackup = $false
        if (Test-Path -LiteralPath $receipt -PathType Leaf) {
            # A file timestamp does not establish backup freshness, integrity,
            # current policy, or the presence of the external backup disk.
            $verification = Invoke-WizardTask '-Action VerifyBackup' "" "Checking the existing encrypted backup..." $true
            $verifiedBackup = $verification.Code -eq 0
        }
        if (-not $verifiedBackup) {
            if (-not (Complete-BackupStep)) { $status.Text = $paused; return }
        }
        Set-Busy $false
        # The activation dialog already requires explicit Owner sign-in and
        # approval. Do not insert another acknowledgement before that step.
        $status.Text = "Step 4 of 4: Confirm Owner activation."
        Start-OwnerActivation $script:wizardOwner
    } finally {
        $script:wizardPassword = ""
        Set-Busy ($null -ne $script:process)
        # Open / Start still opens the ERP when the Owner chose Later.
        if ($script:wizardOpenBrowser -and $null -eq $script:process) {
            [System.Diagnostics.Process]::Start("http://127.0.0.1:8000/") | Out-Null
        }
        $script:wizardOpenBrowser = $false
    }
}

$advancedButton.Add_Click({
    $script:advancedView = -not $script:advancedView
    Set-OwnerView
})
$healthButton.Add_Click({
    Invoke-InternalSetupDialog 'Central PC Health.ps1' 'System health'
})
$powerButton.Add_Click({
    Invoke-InternalSetupDialog 'Central PC Power Setup.ps1' 'Server power settings'
})
$ownerActivation.Add_Click({ Start-FirstRunWizard })
$privateHttps.Add_Click({ Start-InternalSetupForm 'Private HTTPS Setup.ps1' })
$onlineAccess.Add_Click({
    Invoke-InternalSetupDialog 'Online Access Setup.ps1' 'Online access setup'
})
$dariGuide.Add_Click({
    $guide = Join-Path $PSScriptRoot 'Owner Guide - Dari.md'
    if (Test-Path -LiteralPath $guide -PathType Leaf) {
        Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\notepad.exe') -ArgumentList ('"' + $guide + '"')
    }
})
$install.Add_Click({ Start-LauncherAction "Install" })
$open.Add_Click({
    if ($script:process) { return }
    $dailyState = Get-DailyOpenState
    if ($dailyState -cin @('ready','web-only')) {
        if ($dailyState -ceq 'ready' -and (Test-FirstRunPending)) {
            $script:wizardPending = $true
            $script:wizardOpenBrowser = $true
            return
        }
        [System.Diagnostics.Process]::Start('http://127.0.0.1:8000/') | Out-Null
        $status.Text = if ($dailyState -ceq 'ready') { 'ERP is already running. Opened in your browser.' } else { 'ERP opened. Some background services are not ready. Check System health before operational use.' }
        return
    }
    Start-LauncherAction "Start"
})
$repair.Add_Click({
    # Repair is not a routine daily action. Prevent accidental one-click
    # mutation on a machine with an existing site; default is "No".
    $answer = [System.Windows.Forms.MessageBox]::Show(
        "Repair is for a problem with an installation and should be done only with TOEFL House support. It may update application files. It is NOT a backup or data recovery. Do not use it to fix missing student records. Continue with Repair?",
        "Confirm repair with support",
        [System.Windows.Forms.MessageBoxButtons]::YesNo,
        [System.Windows.Forms.MessageBoxIcon]::Warning,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button2)
    if ($answer -eq [System.Windows.Forms.DialogResult]::Yes) {
        Start-LauncherAction "Repair"
    } else {
        $status.Text = "Repair cancelled. Your installed data was not changed."
    }
})
$stop.Add_Click({ Start-LauncherAction "Stop" })
$checkButton.Add_Click({ Start-LauncherAction "Check" })
$backupButton.Add_Click({
    $receipt = Join-Path $productRoot 'data\activation\backup-receipt.json'
    if (Test-Path -LiteralPath $receipt -PathType Leaf) {
        $answer = [System.Windows.Forms.MessageBox]::Show(
            'Create a verified encrypted backup on the existing approved disk?',
            'Back Up Now', [System.Windows.Forms.MessageBoxButtons]::OKCancel)
        if ($answer -eq [System.Windows.Forms.DialogResult]::OK) { Start-LauncherAction 'Backup' }
        return
    }
    $picker = New-Object System.Windows.Forms.FolderBrowserDialog
    try {
        $picker.ShowNewFolderButton = $false
        $picker.Description = 'Select the approved fixed backup disk. ERP saves backups in its own folder on this disk.'
        if ($picker.ShowDialog($form) -ne [System.Windows.Forms.DialogResult]::OK) { return }
        $drive = [IO.Path]::GetPathRoot($picker.SelectedPath).TrimEnd('\')
        if ($drive -notmatch '^[A-Za-z]:$') {
            $status.Text = 'Choose a local Windows drive on a separate physical disk.'
            return
        }
        Start-LauncherAction 'Backup' $drive
    } finally {
        $picker.Dispose()
    }
})
$verifyBackupButton.Add_Click({ Start-LauncherAction "VerifyBackup" })
$guideButton.Add_Click({
    # No data mutation or production operation: only open the local text guide.
    if (Test-Path -LiteralPath $guideFile -PathType Leaf) {
        Start-Process -FilePath "notepad.exe" -ArgumentList ('"' + $guideFile + '"')
    } else {
        $status.Text = "Owner readiness guide missing; ask your provider for a complete package."
    }
})
$handbookButton.Add_Click({
    # Offline no-code Owner operating guide. Reading it changes no student,
    # payment, account, Docker volume, backup or operational release setting.
    if (Test-Path -LiteralPath $handbookFile -PathType Leaf) {
        Start-Process -FilePath "notepad.exe" -ArgumentList ('"' + $handbookFile + '"')
    } else {
        $status.Text = "Owner handbook is missing. Ask your provider for a complete installer."
    }
})
$dailyGuideButton.Add_Click({
    # Offline no-code user help. Reading a guide changes no student, payment,
    # account, Docker volume, backup or operational release setting.
    if (Test-Path -LiteralPath $dailyGuideFile -PathType Leaf) {
        Start-Process -FilePath "notepad.exe" -ArgumentList ('"' + $dailyGuideFile + '"')
    } else {
        $status.Text = "Daily use guide is missing. Ask your provider for a complete installer."
    }
})
$copyStatusButton.Add_Click({
    # Read-only checks shared using these fixed states alone.
    # Never copy stdout verbatim; other operations may include private logs.
    $completedCheck = Get-CompletedCheckPath
    if (-not $completedCheck) {
        $status.Text = "A complete read-only PC report is not available yet. Run Check This PC and let the report finish."
        return
    }
    # Whitelist exact status VALUES as well as names. An arbitrary diagnostic
    # or altered local log must never be sent to the owner's clipboard.
    $permitted = [ordered]@{
        "Windows" = @("Not detected", "64-bit detected", "Unsupported 32-bit system")
        "Docker Desktop" = @("Docker CLI not found (prerequisite missing)",
            "Docker engine responding", "Installed, but engine not responding",
            "Cannot verify engine")
        "Existing local site data" = @("Present - must be preserved",
            "No local site-data folder observed")
        "Database credential safety" = @(
            "BLOCKED: existing site/database but credential file missing. Do NOT reinstall, repair, delete or regenerate credentials.",
            "Local credential file present (contents not read; database match NOT VERIFIED)",
            "BLOCKED: credentials exist but site configuration is missing. Do NOT install, start or repair.",
            "NOT VERIFIED: credentials exist but the database volume could not be confirmed. Start Docker Desktop and check again; do NOT reinstall.",
            "No credential file; local site or database storage could not be ruled out. Do NOT assume a fresh installation.",
            "No credential file or existing site/database observed (informational, not permission to install)")
        "Local browser endpoint" = @("Responding; authenticated login not verified",
            "Not verified", "Not responding or not yet installed")
        "Owner backup/restore" = @("HOLD - not tested by this check")
        "Actual Tailscale staff access" = @("NOT VERIFIED")
        "Production authorization" = @("NOT VERIFIED")
    }
    try {
        $lines = @(Get-Content -LiteralPath $completedCheck -ErrorAction Stop)
        if ($lines -cnotcontains "TOEFL HOUSE ERP - READ-ONLY TECHNICAL CHECK" -or
            $lines -cnotcontains "End of read-only PC check.") {
            throw "Not a complete read-only check"
        }
        $seen = @{}
        foreach ($line in $lines) {
            foreach ($key in $permitted.Keys) {
                $prefix = $key + ": "
                if (-not $line.StartsWith($prefix, [System.StringComparison]::Ordinal)) { continue }
                $value = $line.Substring($prefix.Length)
                if ($permitted[$key] -cnotcontains $value -or $seen.ContainsKey($key)) {
                    throw ("Invalid or repeated category: " + $key)
                }
                $seen[$key] = $value
                break
            }
        }
        if ($seen.Count -ne $permitted.Count) { throw "Incomplete machine status" }
        $safe = @("TOEFL House ERP - Safe Support Status",
                  "Read-only observation. NOT approval to use real student or financial data.")
        foreach ($key in $permitted.Keys) { $safe += ($key + ": " + $seen[$key]) }
        [System.Windows.Forms.Clipboard]::SetText(($safe -join [Environment]::NewLine))
        $status.Text = "Safe status copied. Paste it to trusted support; no passwords or raw logs."
    } catch {
        $status.Text = "Cannot verify a safe summary. Run Check This PC again."
    }
})
$configureUpdatesButton.Add_Click({
    if ($script:process -or -not $internalTools -or $customerDelivery) { return }
    try {
        Set-Busy $true
        $tool = Join-Path $PSScriptRoot 'Update TOEFL House ERP.ps1'
        $child = Start-Process -FilePath $powershellExe -WindowStyle Hidden -PassThru -Wait -ArgumentList @(
            '-NoLogo','-NoProfile','-STA','-ExecutionPolicy','Bypass','-File',('"' + $tool + '"'),'-Action','Configure')
        if ($child.ExitCode -ne 0) { throw 'The configuration window did not complete.' }
        $status.Text = 'Update configuration window closed. Use Check for Updates to verify readiness.'
    } catch { $status.Text = 'Update configuration stopped. No update was installed.' }
    finally { Set-Busy $false }
})
$updateButton.Add_Click({ Start-LauncherAction "UpdateCheck" })
$installUpdateButton.Add_Click({
    # Explicit Owner authorization before any mutating step. The update script
    # still refuses unless the signed release, verified backup, recovery
    # authorization and every host precondition pass.
    $answer = [System.Windows.Forms.MessageBox]::Show(
        "Installing an update changes the application and may upgrade the database. It runs only when the provider's signed release and every safety check pass, including a verified backup. Continue?",
        "Confirm update",
        [System.Windows.Forms.MessageBoxButtons]::YesNo,
        [System.Windows.Forms.MessageBoxIcon]::Warning,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button2)
    if ($answer -eq [System.Windows.Forms.DialogResult]::Yes) {
        Start-LauncherAction "UpdateInstall"
    } else {
        $status.Text = "Update cancelled. Your system was not changed."
    }
})
$dockerButton.Add_Click({
    Start-LauncherAction "Prepare"
})
$credentials.Add_Click({
    if (Test-Path -LiteralPath $credentialFile -PathType Leaf) {
        Start-Process -FilePath "notepad.exe" -ArgumentList ('"' + $credentialFile + '"')
    }
})
$logButton.Add_Click({
    [System.Windows.Forms.MessageBox]::Show(
        "The diagnostics folder contains operation details that may be private. Share files only with trusted TOEFL House support.",
        "Private diagnostics", [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Information) | Out-Null
    # Docker, PowerShell and Compose can report failure only on stderr. Show
    # both output files rather than hiding the actual failure from support.
    if (Test-Path -LiteralPath $script:stdoutPath -PathType Leaf) {
        Start-Process -FilePath "notepad.exe" -ArgumentList ('"' + $script:stdoutPath + '"')
    }
    if (Test-Path -LiteralPath $script:stderrPath -PathType Leaf) {
        $errorLog = Get-Item -LiteralPath $script:stderrPath
        if ($errorLog.Length -gt 0) {
            Start-Process -FilePath "notepad.exe" -ArgumentList ('"' + $script:stderrPath + '"')
        }
    }
})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 1200
$timer.Add_Tick({
    if ($script:wizardPending -and $null -eq $script:process) {
        # Continue the first-run wizard outside the finished action, with the
        # timer paused so no status update can interleave with its steps.
        $script:wizardPending = $false
        $timer.Stop()
        try { Start-FirstRunWizard } finally { $timer.Start() }
        return
    }
    if ($null -eq $script:process) { return }
    try {
        if (Test-Path -LiteralPath $script:stdoutPath -PathType Leaf) {
            # Display the latest English stage from the controlled worker.
            $tail = @(Get-Content -LiteralPath $script:stdoutPath -Tail 100 -ErrorAction SilentlyContinue)
            $stages = @($tail | Where-Object { $_ -match '^\[TH_STAGE\]\s+(.+)$' })
            if ($stages.Count -gt 0) {
                $status.Text = $stages[-1] -replace '^\[TH_STAGE\]\s+', ''
            }
        }
        # Refresh the Copy button from the complete report itself, not only
        # from process-exit timing. The copy handler enforces field allowlists.
        if ($script:activeAction -eq "Check") {
            $copyStatusButton.Enabled = [bool](Get-CompletedCheckPath)
        }
        $script:process.Refresh()
        if (-not $script:process.HasExited) { return }
        if ($null -ne $script:outputTask) {
            [System.IO.File]::WriteAllText($script:stdoutPath, $script:outputTask.Result)
            [System.IO.File]::WriteAllText($script:stderrPath, $script:errorTask.Result)
            $tail = @(Get-Content -LiteralPath $script:stdoutPath -Tail 100 -ErrorAction SilentlyContinue)
            $script:outputTask = $null
            $script:errorTask = $null
        }
        $exitCode = $script:process.ExitCode
        $completedAction = $script:activeAction
        $script:process.Dispose()
        $script:process = $null
        Set-Busy $false
        if ($exitCode -eq 3010) {
            $status.Text = "Windows setup needs a restart. Save your work, restart Windows, then reopen TOEFL House ERP and click Install."
            if ($completedAction -eq "Install" -and
                -not (Test-Path -LiteralPath (Join-Path $productRoot 'data\.installation-claim')) -and
                (Test-Path -LiteralPath (Join-Path $productRoot '..\.setup-sha256') -PathType Leaf)) {
                # A prerequisite reboot happens before the database is
                # claimed. Resume once for this same user, automatically.
                $resumeKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce'
                $resumeName = 'TOEFLHouseERPSetup'
                $launcherPath = Join-Path $PSScriptRoot 'TOEFL House ERP.ps1'
                $resume = '"' + $powershellExe + '" -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $launcherPath + '" -AutoInstall'
                try {
                    if (-not (Test-Path -LiteralPath $resumeKey)) {
                        $null = New-Item -Path $resumeKey -Force
                    }
                    $old = (Get-ItemProperty -LiteralPath $resumeKey -ErrorAction Stop).$resumeName
                    if ($old -and $old -cne $resume) { throw 'Another installation has a pending restart.' }
                    New-ItemProperty -LiteralPath $resumeKey -Name $resumeName -Value $resume -PropertyType String -Force | Out-Null
                    $status.Text = "Save your work and restart Windows. ERP setup will continue when you sign in again."
                } catch {
                    # The existing graphical resume instruction is safe if
                    # the Windows profile disallows scheduling it.
                }
            }
            if ($status.Text -eq "Save your work and restart Windows. ERP setup will continue when you sign in again.") {
                $restartChoice = [System.Windows.Forms.MessageBox]::Show($form,
                    "Setup needs to restart Windows. Save and close your other work first. Restart now? Setup will resume after you sign in.",
                    "Restart required", [System.Windows.Forms.MessageBoxButtons]::YesNo,
                    [System.Windows.Forms.MessageBoxIcon]::Question, [System.Windows.Forms.MessageBoxDefaultButton]::Button2)
                if ($restartChoice -eq [System.Windows.Forms.DialogResult]::Yes) {
                    try {
                        Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\shutdown.exe') -ArgumentList @('/r','/t','0') -ErrorAction Stop
                    } catch { $status.Text = "Please restart Windows from the Start menu. Setup will resume when you sign in." }
                }
            } else {
                [System.Windows.Forms.MessageBox]::Show($form, $status.Text, "Restart required") | Out-Null
            }
        } elseif ($exitCode -eq 0) {
            if ($completedAction -eq "Prepare") {
                $status.Text = "Windows prerequisites are prepared. Select Install to continue."
            } elseif ($completedAction -eq "Stop") {
                $status.Text = "TOEFL House ERP has stopped safely. Your data remains stored."
            } elseif ($completedAction -eq "OwnerActivate") {
                $status.Text = "Local ERP activated. Online staff access is a separate step."
                if ($AutoInstall -and $internalTools -and -not $customerDelivery) {
                    $status.Text = "Local setup is complete. Opening ERP. Online staff access can be configured later."
                    [System.Diagnostics.Process]::Start("http://127.0.0.1:8000/") | Out-Null
                } elseif ($internalTools -and -not $customerDelivery) {
                    $next = [System.Windows.Forms.MessageBox]::Show(
                        "Local setup is complete. Connect online staff access now? You can also do this later. Staff access requires permission and testing. Keep the separate backup disk connected.",
                        "Next step: online access", [System.Windows.Forms.MessageBoxButtons]::YesNo,
                        [System.Windows.Forms.MessageBoxIcon]::Question, [System.Windows.Forms.MessageBoxDefaultButton]::Button2)
                    if ($next -eq [System.Windows.Forms.DialogResult]::Yes) { $onlineAccess.PerformClick() }
                    else { [System.Diagnostics.Process]::Start("http://127.0.0.1:8000/") | Out-Null }
                } else {
                    [System.Diagnostics.Process]::Start("http://127.0.0.1:8000/") | Out-Null
                }
            } elseif ($completedAction -in @("Backup", "VerifyBackup")) {
                $status.Text = "The current encrypted backup and its separate disk verified. Open View Details."
            } elseif ($completedAction -eq "Check") {
                $script:lastCheckPath = $script:stdoutPath
                Set-Busy $false
                $status.Text = "Read-only PC check completed. This is not release approval. See View Details."
                if (Test-Path -LiteralPath $script:stdoutPath -PathType Leaf) {
                    Start-Process -FilePath "notepad.exe" -ArgumentList ('"' + $script:stdoutPath + '"')
                }
            } elseif ($completedAction -eq "UpdateCheck" -or $completedAction -eq "UpdateInstall") {
                $summary = Show-UpdateResult
                if (-not $summary) {
                    $summary = "The update action finished. Select View Details for the recorded result."
                }
                $status.Text = $summary
                if ($completedAction -eq "UpdateInstall") {
                    [System.Diagnostics.Process]::Start("http://127.0.0.1:8000/") | Out-Null
                }
            } elseif ($completedAction -in @("Install", "Start") -and (Test-FirstRunPending)) {
                # A new installation continues straight into the first-run
                # wizard; an unfinished one resumes at its next step.
                $status.Text = "TOEFL House ERP is installed. Finish the setup steps to start working."
                $script:wizardPending = $true
                $script:wizardOpenBrowser = $completedAction -eq "Start"
            } else {
                $status.Text = "TOEFL House ERP is ready. Opening in your browser."
                if ($completedAction -eq "Install" -and @($tail -match '^\[TH_SHORTCUT\]').Count) {
                    $status.Text = "ERP is ready. The desktop shortcut needs attention. Open View Details."
                }
                [System.Diagnostics.Process]::Start("http://127.0.0.1:8000/") | Out-Null
            }
        } else {
            if ($completedAction -eq "UpdateCheck" -or $completedAction -eq "UpdateInstall") {
                $summary = Show-UpdateResult
                if ($summary) { $status.Text = $summary } else { $status.Text = "The update stopped safely. Select View Details, or contact your support provider." }
            } elseif ($completedAction -eq "OwnerActivate") {
                $reason = @($tail | Where-Object { $_ -match '^\[TH_STAGE\]\s+(.+)$' } | Select-Object -Last 1)
                $message = if ($reason.Count) { $reason[0] -replace '^\[TH_STAGE\]\s+', '' } else { "Activation did not finish. Nothing was changed." }
                $status.Text = $message
                [System.Windows.Forms.MessageBox]::Show($message, "Not activated",
                    [System.Windows.Forms.MessageBoxButtons]::OK,
                    [System.Windows.Forms.MessageBoxIcon]::Warning) | Out-Null
            } else {
                $status.Text = "$completedAction could not finish safely. Nothing has been reset. Select View Details, or contact your support provider."
            }
        }
    } catch {
        $status.Text = "The launcher could not read the operation status. Check View Details."
    }
})
$form.Add_FormClosing({
    param($sender, $eventArgs)
    if ($script:wizardBusy) {
        $eventArgs.Cancel = $true
        return
    }
    if ($null -ne $script:process) {
        $script:process.Refresh()
        if (-not $script:process.HasExited) {
            $eventArgs.Cancel = $true
            [System.Windows.Forms.MessageBox]::Show(
                "Setup is still running. Keep this window open until it finishes.",
                "TOEFL House ERP", [System.Windows.Forms.MessageBoxButtons]::OK,
                [System.Windows.Forms.MessageBoxIcon]::Information) | Out-Null
        }
    }
})
if ($SmokeTest) {
    if ($install.Text -ne "Install" -or $open.Text -ne "Open / Start" -or
        $repair.Text -ne "Repair" -or $stop.Text -ne "Stop" -or
        $backupButton.Text -ne "Back Up Now" -or $verifyBackupButton.Text -ne "Verify Backup" -or
        $ownerActivation.Text -ne "Activate for Daily Use" -or $privateHttps.Text -ne "Private HTTPS" -or
        $checkButton.Text -ne "Check This PC" -or
        $updateButton.Text -ne "Check for Updates" -or
        $installUpdateButton.Text -ne "Install Update" -or
        $guideButton.Text -ne "Owner Readiness Guide" -or
        $handbookButton.Text -ne "Owner Handbook" -or
        $dailyGuideButton.Text -ne "How to Use" -or
        $copyStatusButton.Text -ne "Copy Safe Support Status" -or
        -not (Test-Path -LiteralPath $guideFile -PathType Leaf) -or
        -not (Test-Path -LiteralPath $handbookFile -PathType Leaf) -or
        -not (Test-Path -LiteralPath $dailyGuideFile -PathType Leaf)) {
        throw "Graphical lifecycle actions were not initialized."
    }
    if (-not $script:brandIconLoaded -or -not $script:brandLogoLoaded) {
        throw "The TOEFL House logo did not load in the launcher."
    }
    # The first-run wizard pages and its read-only helpers load without
    # starting Docker, the ERP or any setup step.
    foreach ($page in @("Start-FirstRunWizard", "Complete-InstituteStep", "Complete-RecoveryStep",
                        "Save-RecoveryKit", "Complete-BackupStep", "Invoke-SetupStep", "Get-WizardPhysicalDisk")) {
        if (-not (Get-Command $page -CommandType Function -ErrorAction SilentlyContinue)) {
            throw "The first-run wizard is incomplete: $page"
        }
    }
    $null = Get-BackupDriveChoices
    $wizardProbe = New-WizardWindow "Step 1 of 4: Institute and Owner" "Smoke test" 200
    $wizardProbe.Dispose()
    # Simulate the exact Owner case: check writes a full report while the
    # wrapper still exists, then the GUI must allow safe copying. No real
    # clipboard access, Docker use, site change or credentials in this test.
    $syntheticCheck = [System.IO.Path]::GetTempFileName()
    try {
        $script:activeAction = "Check"
        $script:stdoutPath = $syntheticCheck
        $script:lastCheckPath = ""
        Set-Content -LiteralPath $syntheticCheck -Value @(
            "[TH_STAGE] Read-only PC check is running...",
            "TOEFL HOUSE ERP - READ-ONLY TECHNICAL CHECK",
            "Windows: 64-bit detected") -Encoding UTF8
        Set-Busy $true
        if ($copyStatusButton.Enabled) { throw "Copy activated before PC check completed." }
        Add-Content -LiteralPath $syntheticCheck -Value "End of read-only PC check."
        Set-Busy $true
        if (-not $copyStatusButton.Enabled) { throw "Complete read-only PC check cannot be copied while wrapper is closing." }
        Set-Busy $false
        if (-not $copyStatusButton.Enabled) { throw "Copy disabled after completed PC check." }
        $script:activeAction = "Start"
        $script:lastCheckPath = ""
        Set-Busy $false
        if ($copyStatusButton.Enabled) { throw "Previous PC check leaked into a different lifecycle action." }
    } finally {
        Remove-Item -LiteralPath $syntheticCheck -ErrorAction SilentlyContinue
    }
    $script:advancedView = $false
    Set-OwnerView -LayoutSmokeTest -InstallationSmokeTest
    if ($subheading.Text -ne 'Installing your institute system' -or
        $disclaimer.Location.Y -ne 238 -or $form.AutoScrollMinSize.Height -ne 300) {
        throw 'Installation-only progress layout failed.'
    }
    Set-OwnerView -LayoutSmokeTest
    if ($open.Bounds.Width -ne 652 -or $powerButton.Bounds.Top -ne 287 -or $advancedButton.Text -ne 'Advanced settings and support') {
        throw 'Compact owner layout failed.'
    }
    $script:advancedView = $true
    Set-OwnerView -LayoutSmokeTest
    if ($open.Bounds -ne $originalBounds[$open] -or $advancedButton.Text -ne 'Back to simple view') {
        throw 'Advanced owner layout did not restore guarded action positions.'
    }
    Write-Host "Windows GUI controls initialized; completed-report copy availability and owner layout verified."
    exit 0
}
Set-Busy $false
if ($internalTools -and -not (Test-DockerClient)) {
    $status.Text = "This computer needs preparation. Select Install to set up the required components automatically, or Check This PC for details."
}
if ($AutoInstall) {
    $form.Add_Shown({
        if (Test-Path -LiteralPath (Join-Path $productRoot 'data\secrets\db.env')) {
            Start-LauncherAction "Start"
        } else { Start-LauncherAction "Install" }
    })
}
# Legacy desktop shortcuts call this script with no arguments. New Setup
# explicitly selects management through an environment flag which older
# launchers safely ignore. No replacement of the legacy root VBS is needed.
if (-not $AutoInstall -and -not $Management -and ($DailyOpen -or $env:TH_MANAGEMENT_LAUNCH -cne '1')) {
    $dailyState = Get-DailyOpenState
    if ($dailyState -cin @('ready','web-only')) {
        # The signed host update can deliver the shortcut helper with the
        # launcher. Preserve existing shortcuts, and only create if missing.
        $desktopFolder = [Environment]::GetFolderPath('Desktop')
        if ($desktopFolder -and (Test-Path -LiteralPath $desktopFolder -PathType Container)) {
            $manageLink = Join-Path $desktopFolder 'TOEFL House ERP - Management.lnk'
            if (-not (Test-Path -LiteralPath $manageLink)) {
                try {
                    & $powershellExe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'Create ERP Desktop Shortcut.ps1') *> $null
                } catch { }
            }
        }
        [System.Diagnostics.Process]::Start('http://127.0.0.1:8000/') | Out-Null
        if ($dailyState -ceq 'ready') { $form.Dispose(); exit 0 }
        # The management window remains available when service health is
        # degraded. Never run Compose merely because a worker is unhealthy.
        $status.Text = 'ERP opened. Some background services are not ready. Check System health before operational use.'
    } else {
        $form.Add_Shown({
            if (Test-Path -LiteralPath (Join-Path $productRoot 'data\secrets\db.env') -PathType Leaf) {
                Start-LauncherAction "Start"
            } else {
                $status.Text = 'No complete existing installation was found. Review setup or support. No automatic installation was started.'
            }
        })
    }
}
$timer.Start()
[void]$form.ShowDialog()
$timer.Stop()
