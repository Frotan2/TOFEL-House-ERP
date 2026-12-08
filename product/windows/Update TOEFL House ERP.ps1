# TOEFL House ERP - signed, fail-closed update workflow for Windows.
#
# Check   verifies signed release metadata and current safety prerequisites.
#         It does not download the image archive. Configure enrolls only
#         independently confirmed public trust and a verified channel. It changes no
#         site file, no Docker volume and no service state.
# Install repeats Check and only when the engine allows it: stops the
#         application services, imports the verified prebuilt image, runs the
#         supported migration with a business-record census, starts the stack
#         and verifies health.  It never builds Frappe, never removes a Docker
#         volume or prunes Docker state, never resets Docker and never restores
#         over live data.
#
# The engine (product/update_engine.py, shipped inside the application image)
# owns every trust decision.  A SHA-256 sidecar alone is never accepted as
# publisher identity; only a manifest signed by a key in the provisioned trust
# store can authorize an update.  When any precondition cannot be verified the
# script stops before changing anything and explains why in English.
param(
    [ValidateSet("Check", "Install", "Configure")]
    [string]$Action = "Check",
    [switch]$ConfirmationAccepted,
    [switch]$SmokeTest,
    [string]$TargetProductRoot = "",
    [string]$OfflineBundleRoot = "",
    [string]$BootstrapRoot = ""
)
$ErrorActionPreference = "Stop"

function Get-ProductFileSha256 {
    param([string]$LiteralPath)
    $fullPath = [IO.Path]::GetFullPath($LiteralPath)
    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT -and -not $fullPath.StartsWith("\\?\")) {
        if ($fullPath.StartsWith("\\")) { $fullPath = "\\?\UNC\" + $fullPath.Substring(2) }
        else { $fullPath = "\\?\" + $fullPath }
    }
    $algorithm = [Security.Cryptography.SHA256]::Create()
    $stream = $null
    try {
        $stream = [IO.File]::OpenRead($fullPath)
        return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace("-", "").ToLowerInvariant()
    }
    finally {
        if ($stream) { $stream.Dispose() }
        $algorithm.Dispose()
    }
}

$script:HostUpdaterVersion = '2026.11.22'
$script:ExitAllowed = 0
$script:ExitRefused = 3
$script:ExitRequestInvalid = 4
$script:ExitFailed = 5
$script:ExitRecoveryRequired = 6

$productRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
if ($TargetProductRoot) {
    $productRoot = [IO.Path]::GetFullPath($TargetProductRoot).TrimEnd('\','/')
    $expectedProductRoot = [IO.Path]::GetFullPath((Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'TOEFL House ERP/Customer/product')).TrimEnd('\','/')
    if (-not $productRoot.Equals($expectedProductRoot,[StringComparison]::OrdinalIgnoreCase)) { throw 'The servicing target is not this existing Windows installation.' }
}
$windowsRoot = Join-Path $productRoot "windows"
$dataRoot = Join-Path $productRoot "data"
$updatesRoot = Join-Path $dataRoot "updates"
$runsRoot = Join-Path $updatesRoot "runs"
$sitesRoot = Join-Path $dataRoot "sites"
$logsRoot = Join-Path $dataRoot "logs"
$channelPath = Join-Path $productRoot "updates\channel.json"
$trustStorePath = Join-Path $updatesRoot "trust-store.json"
$offlineInbox = Join-Path $updatesRoot "offline-inbox"
$journalPath = Join-Path $updatesRoot "journal.json"
$resultPath = Join-Path $updatesRoot "last-result.json"
$lockPath = Join-Path $updatesRoot "update.lock"
$backupReceiptPath = Join-Path $dataRoot "activation\backup-receipt.json"
$recoveryAuthorizationPath = Join-Path $updatesRoot "recovery-authorization.json"
$recoverySignaturePath = Join-Path $updatesRoot "recovery-authorization.sig"
# Second approver's signature over the identical document bytes.  The engine
# refuses a migrating update unless both signatures are present and valid.
$recoverySignature2Path = Join-Path $updatesRoot "recovery-authorization-2.sig"
$composeFile = Join-Path $productRoot "docker-compose.yml"
$catalogPath = Join-Path $windowsRoot "updater-strings.json"
$siteName = "toeflhouse.localhost"
$imageTag = "toefl-house-erp-app:local"
$volumeName = "toefl-house-erp_db-data"
$composeProject = "toefl-house-erp"
$containerProductRoot = "/product-root"
$containerWorkRoot = "/update"
# Durable engine state: authorization records and one-use markers live here, so
# they survive every update run folder on this PC.
$engineStateRoot = Join-Path $updatesRoot "engine-state"
$containerEngineState = "/update-state"
$maxIndexBytes = 1048576
$maxJsonBytes = 262144
$maxArchiveBytes = [int64]17179869184
$minArchiveBytes = [int64]4096
$minFreeBytes = [int64]32212254720

$script:Catalog = $null
$script:WorkDir = ""
$script:BackupDirRelative = ""
$script:ActiveTransactionId = ""
$script:EngineImage = ""
$script:RecoveryCheckpoint = ""
$script:ServicingRuntime = $null
$script:HostTransaction = $null
$script:DatabaseIdentitySHA256 = ""
$script:ReportedUpdateWarnings = @{}
if ($OfflineBundleRoot) { $offlineInbox = [IO.Path]::GetFullPath($OfflineBundleRoot) }
# Explicit signed enrollment is the only opt-in; caller flags grant no authority.
$ownerPolicyPath = Join-Path $updatesRoot 'owner-policy.json'
$ownerChannelPath = Join-Path $updatesRoot 'owner-channel.json'
$runtimeRoot = if ($BootstrapRoot) { [IO.Path]::GetFullPath($BootstrapRoot) } else { Join-Path $productRoot 'updates/servicing' }
if (Test-Path -LiteralPath (Join-Path $runtimeRoot 'bootstrap.json') -PathType Leaf) {
    $helperPath = if ($BootstrapRoot) { Join-Path $runtimeRoot 'Owner Host Servicing.ps1' } else { Join-Path $windowsRoot 'Owner Host Servicing.ps1' }
    $helperSignature = Get-AuthenticodeSignature -LiteralPath $helperPath
    if ([string]$helperSignature.Status -cne 'Valid' -or $null -eq $helperSignature.SignerCertificate -or
        [string]$helperSignature.SignerCertificate.Thumbprint -cne 'C7A6E773E0F6FA66C8CA0F4EC2E9A0C1931D1722') {
        throw 'The enrolled host servicing helper has no valid publisher signature.'
    }
    . $helperPath
    $script:ServicingRuntime = Get-VerifiedOwnerServicingRuntime $runtimeRoot
    if (Test-Path -LiteralPath $ownerChannelPath -PathType Leaf) { $channelPath = $ownerChannelPath }
} elseif ($BootstrapRoot) { throw 'The explicit servicing runtime is missing.' }


# ---------------------------------------------------------------------------
# English message catalogue, result document and stage output
# ---------------------------------------------------------------------------

function Get-Catalog {
    if ($null -ne $script:Catalog) { return $script:Catalog }
    if (-not (Test-Path -LiteralPath $catalogPath -PathType Leaf)) {
        throw "The update message catalogue is missing from this package."
    }
    $encoding = New-Object System.Text.UTF8Encoding($false, $true)
    $text = [System.IO.File]::ReadAllText($catalogPath, $encoding)
    $catalog = $text | ConvertFrom-Json -ErrorAction Stop
    if ($catalog.schema_version -ne 1 -or
        $catalog.document_type -cne "toefl-house-erp-updater-strings" -or
        $catalog.language -cne "en" -or $catalog.fallback -cne "en") {
        throw "The update message catalogue is not supported."
    }
    $script:Catalog = $catalog
    return $catalog
}

function Get-Text([string]$Section, [string]$Key) {
    # The first new authorization occurs before the old host catalog is
    # transactionally replaced. This truthful new warning must still render.
    if ($Section -ceq 'messages' -and $Key -ceq 'warning.separate_key_custody_pending') {
        return [pscustomobject]@{en='The existing recovery key remains usable, but separate protected custody has not yet been verified.'}
    }
    $catalog = Get-Catalog
    $entries = $catalog.$Section
    if ($null -eq $entries) { return $null }
    $entry = $entries.$Key
    if ($null -eq $entry) { return $null }
    if (-not ($entry.en -is [string]) -or [string]::IsNullOrWhiteSpace($entry.en)) { return $null }
    return $entry
}

function Write-Stage([string]$Key) {
    $entry = Get-Text "launcher" $Key
    if ($null -eq $entry) {
        Write-Host ("[TH_STAGE] " + $Key)
        return
    }
    Write-Host ("[TH_STAGE] " + $entry.en)
}

function Write-Message([string]$Section, [string]$Key) {
    $entry = Get-Text $Section $Key
    if ($null -eq $entry) {
        Write-Host ("[" + $Section + "] " + $Key)
        return
    }
    Write-Host $entry.en
}

function Save-Result {
    param(
        [string]$Status,
        [string]$Section,
        [string]$Key,
        [string]$Version,
        [string[]]$Blockers = @()
    )
    try {
        if (-not (Test-Path -LiteralPath $updatesRoot -PathType Container)) {
            New-Item -ItemType Directory -Path $updatesRoot -Force | Out-Null
        }
        $document = [ordered]@{
            schema_version = 1
            document_type = "toefl-house-erp-updater-result"
            status = $Status
            message_section = $Section
            message_key = $Key
            version = $Version
            blockers = $Blockers
            generated_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        }
        $text = $document | ConvertTo-Json -Depth 6
        $encoding = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($resultPath, $text + [Environment]::NewLine, $encoding)
    } catch {
        # A result document is a convenience for the graphical launcher.  The
        # console output and exit code remain authoritative if it cannot be
        # written, so a failure here never changes the safety decision.
    }
}

function Stop-Update {
    param(
        [int]$Code,
        [string]$Status,
        [string]$Section,
        [string]$Key,
        [string]$Version = "",
        [string[]]$Blockers = @()
    )
    Save-Result -Status $Status -Section $Section -Key $Key -Version $Version -Blockers $Blockers
    Write-Host ""
    Write-Message $Section $Key
    if ($Blockers.Count -gt 0) {
        Write-Host ""
        foreach ($code in $Blockers) {
            Write-Message "messages" $code
        }
    }
    exit $Code
}

# ---------------------------------------------------------------------------
# Small validators (also exercised by -SmokeTest)
# ---------------------------------------------------------------------------

function Read-JsonFile([string]$Path, [string]$Label, [int64]$MaximumBytes) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw ($Label + " is missing.") }
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Length -gt $MaximumBytes) { throw ($Label + " is larger than allowed.") }
    $encoding = New-Object System.Text.UTF8Encoding($false, $true)
    $text = [System.IO.File]::ReadAllText($Path, $encoding)
    $value = $null
    try { $value = $text | ConvertFrom-Json -ErrorAction Stop } catch { throw ($Label + " is not valid JSON.") }
    if ($null -eq $value -or $value -isnot [pscustomobject]) { throw ($Label + " must be a JSON object.") }
    return $value
}

function Assert-SafeAssetName([string]$Name) {
    if ([string]::IsNullOrWhiteSpace($Name)) { return $false }
    if ($Name -cnotmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$') { return $false }
    if ($Name.Contains("..")) { return $false }
    return $true
}

function Test-AllowedUrl([string]$Url, $AllowedHosts) {
    if ([string]::IsNullOrWhiteSpace($Url)) { return $false }
    $uri = $null
    if (-not [System.Uri]::TryCreate($Url, [System.UriKind]::Absolute, [ref]$uri)) { return $false }
    if ($uri.Scheme -cne "https") { return $false }
    if ($uri.UserInfo) { return $false }
    if ($uri.Fragment) { return $false }
    if (-not $uri.IsDefaultPort) { return $false }
    $hostName = $uri.Host.ToLowerInvariant()
    foreach ($allowed in @($AllowedHosts)) {
        if ($hostName -ceq ([string]$allowed).ToLowerInvariant()) { return $true }
    }
    return $false
}

function ConvertTo-ReleaseSequence([string]$Version) {
    if ([string]::IsNullOrWhiteSpace($Version)) { throw "Version is empty." }
    $match = [regex]::Match($Version, '^([0-9]{1,4})(?:\.([0-9]{1,2}))?(?:\.([0-9]{1,2}))?(?:\.([0-9]{1,2}))?$')
    if (-not $match.Success) { throw "Version is not a plain numeric release." }
    $numbers = @(0, 0, 0, 0)
    for ($index = 1; $index -le 4; $index++) {
        $group = $match.Groups[$index]
        if ($group.Success) { $numbers[$index - 1] = [int]$group.Value }
    }
    if ($numbers[0] -lt 1 -or $numbers[0] -gt 2147) { throw "Version year is outside the supported range." }
    for ($index = 1; $index -le 3; $index++) {
        if ($numbers[$index] -gt 99) { throw "Version component is outside the supported range." }
    }
    $value = [int64]$numbers[0] * 1000000 + [int64]$numbers[1] * 10000 +
             [int64]$numbers[2] * 100 + [int64]$numbers[3]
    if ($value -lt 1 -or $value -gt 2147483647) { throw "Release sequence is outside the supported range." }
    return [int]$value
}

# ---------------------------------------------------------------------------
# Journal, lock and folder protection
# ---------------------------------------------------------------------------

function Get-JournalState {
    if (-not (Test-Path -LiteralPath $journalPath -PathType Leaf)) { return "idle" }
    try {
        $journal = Read-JsonFile $journalPath "The update journal" $maxJsonBytes
    } catch {
        return "unknown"
    }
    if ($journal.schema_version -ne 1 -or $journal.document_type -cne "toefl-house-erp-update-journal") {
        return "unknown"
    }
    $phase = [string]$journal.phase
    foreach ($allowed in @("idle", "prepared", "applying", "completed", "rolled-back", "recovery-required")) {
        if ($phase -ceq $allowed) { return $phase }
    }
    return "unknown"
}

function Set-JournalState([string]$Phase, [string]$Version) {
    try {
        if (-not (Test-Path -LiteralPath $updatesRoot -PathType Container)) {
            New-Item -ItemType Directory -Path $updatesRoot -Force | Out-Null
        }
        $document = [ordered]@{
            schema_version = 1
            document_type = "toefl-house-erp-update-journal"
            phase = $Phase
            version = $Version
            transaction_id = $script:ActiveTransactionId
            updated_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        }
        $checkpoint = $script:RecoveryCheckpoint
        if (-not $checkpoint -and $Phase -ceq "recovery-required" -and (Test-Path -LiteralPath $journalPath -PathType Leaf)) {
            $previous = Read-JsonFile $journalPath "The update journal" $maxJsonBytes
            $checkpoint = [string]$previous.recovery_checkpoint
            if (-not $Version) { $document.version = [string]$previous.version }
            if (-not $document.transaction_id) { $document.transaction_id = [string]$previous.transaction_id }
        }
        if ($checkpoint -cmatch '^data/updates/runs/[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}/recovery-checkpoint\.json$') {
            $document.recovery_checkpoint = $checkpoint
        }
        $text = $document | ConvertTo-Json -Depth 4
        $temporary = $journalPath + ".tmp"
        $encoding = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($temporary, $text + [Environment]::NewLine, $encoding)
        Move-Item -LiteralPath $temporary -Destination $journalPath -Force
    } catch {
        # The journal protects the next run from resuming over a half-finished
        # update.  If it cannot be written the caller treats the run as failed
        # and never starts a migration.
        throw "The update journal could not be written. No update was started."
    }
}

function Enter-UpdateLock {
    if (-not (Test-Path -LiteralPath $updatesRoot -PathType Container)) {
        New-Item -ItemType Directory -Path $updatesRoot -Force | Out-Null
    }
    if (Test-Path -LiteralPath $lockPath -PathType Leaf) {
        $age = (Get-Date) - (Get-Item -LiteralPath $lockPath).LastWriteTime
        if ($age.TotalHours -lt 6) { return $false }
        Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue
    }
    try {
        $stream = [System.IO.File]::Open($lockPath, [System.IO.FileMode]::CreateNew,
                                         [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        try {
            $bytes = [System.Text.Encoding]::UTF8.GetBytes(
                (Get-Date).ToUniversalTime().ToString("o") + " pid=" + $PID)
            $stream.Write($bytes, 0, $bytes.Length)
        } finally {
            $stream.Dispose()
        }
        return $true
    } catch {
        return $false
    }
}

function Exit-UpdateLock {
    try { Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue } catch { }
}

function Protect-UpdateFolder {
    try {
        if (-not (Test-Path -LiteralPath $updatesRoot -PathType Container)) {
            New-Item -ItemType Directory -Path $updatesRoot -Force | Out-Null
            # Best-effort: the folder holds the trust anchor and downloaded
            # release bytes.  Its contents are never readable by other local
            # users on a default NTFS profile; a non-NTFS drive keeps its own
            # inherited rights and the engine still fails closed.
            & icacls $updatesRoot /inheritance:r /grant:r "$env:USERDOMAIN\$env:USERNAME:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" /T *> $null
        }
    } catch { }
}

# ---------------------------------------------------------------------------
# Docker access
# ---------------------------------------------------------------------------

function Invoke-Docker([string[]]$DockerArguments) {
    $previousPreference = $ErrorActionPreference
    try {
        # Windows PowerShell 5.1 represents native stderr progress as
        # ErrorRecords. Capture it as text and retain the actual exit code.
        $ErrorActionPreference = 'Continue'
        $global:LASTEXITCODE = $null
        $output = @(& docker @DockerArguments 2>&1)
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previousPreference }
    if ($null -eq $code) { throw 'Docker did not report a native exit code.' }
    return [pscustomobject]@{ Code = [int]$code; Output = @($output | ForEach-Object { [string]$_ }) }
}

function Invoke-DockerVerbose([string[]]$DockerArguments) {
    $result = Invoke-Docker $DockerArguments
    foreach ($line in @($result.Output)) { Write-Host ([string]$line) }
    return $result.Code
}

function Get-DockerCommand {
    if (Get-Command docker -ErrorAction SilentlyContinue) { return "docker" }
    $candidate = Join-Path $env:ProgramFiles "Docker\Docker\resources\bin\docker.exe"
    if (Test-Path -LiteralPath $candidate -PathType Leaf) {
        $env:PATH = (Split-Path -Parent $candidate) + ";" + $env:PATH
        return "docker"
    }
    return ""
}

function Test-DockerEngine {
    $result = Invoke-Docker @("info")
    return ($result.Code -eq 0)
}

function Get-ContainerStatus([string]$Name) {
    $result = Invoke-Docker @("inspect", "--format", "{{.State.Status}}", $Name)
    if ($result.Code -ne 0) { return $null }
    $text = (($result.Output | ForEach-Object { [string]$_ }) -join "`n").Trim()
    if (-not $text) { return $null }
    return ($text -ceq "running")
}

function Get-InstalledImage {
    $result = Invoke-Docker @("image", "inspect", $imageTag, "--format", "{{json .}}")
    if ($result.Code -ne 0) { return $null }
    $text = (($result.Output | ForEach-Object { [string]$_ }) -join "`n").Trim()
    if (-not $text) { return $null }
    try { $image = $text | ConvertFrom-Json -ErrorAction Stop } catch { return $null }
    if ($null -eq $image -or $image -isnot [pscustomobject]) { return $null }
    return $image
}

function Get-DriveFreeBytes([string]$Path) {
    $root = [System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($Path))
    $name = $root.Substring(0, 1)
    $drive = Get-PSDrive -Name $name -ErrorAction Stop
    return [int64]$drive.Free
}

function Invoke-Compose([string[]]$ComposeArguments) {
    $all = @("compose", "--file", $composeFile)
    # Keep the accepted deployment overlay used by daily Start.
    foreach ($overlay in @('docker-compose.override.yml','docker-compose.override.yaml','docker-compose.hp-local.yml','docker-compose.hp-local.yaml')) {
        $overlayPath = Join-Path $productRoot $overlay
        if (Test-Path -LiteralPath $overlayPath -PathType Leaf) { $all += @('--file',$overlayPath) }
    }
    $all += $ComposeArguments
    return (Invoke-DockerVerbose $all)
}

# ---------------------------------------------------------------------------
# Host facts and installed identity
# ---------------------------------------------------------------------------

function Get-HostFacts($Image) {
    $imageId = ""
    $labelMap = [ordered]@{}
    if ($null -ne $Image) {
        if ($null -ne $Image.Id) { $imageId = [string]$Image.Id }
        if ($null -ne $Image.Config.Labels) {
            foreach ($property in $Image.Config.Labels.PSObject.Properties) {
                $labelMap[[string]$property.Name] = [string]$property.Value
            }
        }
    }
    $labelObject = $null
    if ($labelMap.Count -gt 0) { $labelObject = [pscustomobject]$labelMap }

    $volumeList = Invoke-Docker @("volume", "ls", "--filter", ("name=" + $volumeName), "--format", "{{.Name}}")
    $volumePresent = $false
    foreach ($line in @($volumeList.Output)) {
        if (([string]$line).Trim() -ceq $volumeName) { $volumePresent = $true }
    }
    $volumeVerified = $false
    if ($volumePresent) {
        $inspect = Invoke-Docker @("volume", "inspect", $volumeName)
        $volumeVerified = ($inspect.Code -eq 0)
    }

    $free = [int64]0
    try { $free = Get-DriveFreeBytes $productRoot } catch { $free = [int64]0 }

    return [pscustomobject][ordered]@{
        disk_free_bytes = $free
        volume_present = [bool]$volumePresent
        volume_verified = [bool]$volumeVerified
        services = [pscustomobject][ordered]@{
            db = (Get-ContainerStatus "toefl-house-erp-db")
            redis_cache = (Get-ContainerStatus "toefl-house-erp-redis-cache")
            redis_queue = (Get-ContainerStatus "toefl-house-erp-redis-queue")
            web = (Get-ContainerStatus "toefl-house-erp-web")
        }
        image_present = ($null -ne $Image)
        image_id = $imageId
        image_labels = $labelObject
        site_credentials_present = (Test-Path -LiteralPath (Join-Path $dataRoot "secrets\db.env") -PathType Leaf)
        site_config_present = (Test-Path -LiteralPath (Join-Path $sitesRoot ($siteName + "\site_config.json")) -PathType Leaf)
    }
}

function New-InstalledIdentity($Facts) {
    $version = ""
    $revision = ""
    if ($null -ne $Facts.image_labels) {
        $labels = $Facts.image_labels
        if ($null -ne $labels.'org.toefl-house.release-version') {
            $version = [string]$labels.'org.toefl-house.release-version'
        }
        if ($null -ne $labels.'org.toefl-house.source-revision') {
            $revision = [string]$labels.'org.toefl-house.source-revision'
        }
    }
    $sequence = $null
    try { $sequence = ConvertTo-ReleaseSequence $version } catch { $sequence = $null }
    if ($null -eq $sequence -and $script:ServicingRuntime -and (Test-Path -LiteralPath $ownerPolicyPath -PathType Leaf)) {
        # Request hint only: the engine revalidates its signature and live binding.
        $policy = Read-JsonFile $ownerPolicyPath 'The enrolled Owner policy' $maxJsonBytes
        if ($policy.transition.source_version -ceq $version -and
            $policy.transition.source_revision -ceq $revision -and
            $policy.transition.source_image_id -ceq [string]$Facts.image_id) { $sequence = $policy.transition.source_sequence }
        elseif ($policy.transition.target_version -ceq $version -and
            $policy.transition.target_revision -ceq $revision -and
            $policy.transition.target_image_id -ceq [string]$Facts.image_id) { $sequence = $policy.transition.target_sequence }
    }
    return [pscustomobject][ordered]@{
        version = $version
        release_sequence = $sequence
        source_revision = $revision
        image_labels = $Facts.image_labels
        image_id = [string]$Facts.image_id
    }
}

# ---------------------------------------------------------------------------
# Trusted channel download
# ---------------------------------------------------------------------------

function Get-EngineChannelRelativePath {
    # The engine must read the same fixed channel selected by this launcher.
    # An absent Owner channel retains the factory channel and its disabled state.
    if ([string]::Equals($channelPath, $ownerChannelPath, [StringComparison]::OrdinalIgnoreCase)) {
        if (-not $script:ServicingRuntime -or -not (Test-Path -LiteralPath $ownerChannelPath -PathType Leaf)) {
            throw 'The selected Owner channel is not available through an authenticated runtime.'
        }
        return 'data/updates/owner-channel.json'
    }
    $factoryChannelPath = Join-Path $productRoot 'updates/channel.json'
    if (-not [string]::Equals($channelPath, $factoryChannelPath, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'The selected update channel is outside the fixed configuration paths.'
    }
    return 'updates/channel.json'
}

function Get-Channel {
    if (-not (Test-Path -LiteralPath $channelPath -PathType Leaf)) {
        Stop-Update $script:ExitRefused "not-configured" "launcher" "updater.not_configured"
    }
    try {
        $config = Read-JsonFile $channelPath "The update channel configuration" $maxJsonBytes
    } catch {
        Stop-Update $script:ExitRefused "not-configured" "launcher" "updater.not_configured"
    }
    if ($config.schema_version -ne 1 -or
        $config.document_type -cne "toefl-house-erp-update-channels" -or
        $config.product -cne "TOEFL House ERP") {
        Stop-Update $script:ExitRefused "not-configured" "launcher" "updater.not_configured"
    }
    $selected = $null
    foreach ($entry in @($config.channels)) {
        if ([string]$entry.id -ceq [string]$config.default_channel) { $selected = $entry }
    }
    if ($null -eq $selected) {
        Stop-Update $script:ExitRefused "not-configured" "launcher" "updater.not_configured"
    }
    if ($selected.enabled -ne $true) {
        Stop-Update $script:ExitRefused "refused" "messages" "channel.disabled"
    }
    $transport = "https"
    if ($selected.PSObject.Properties["transport"]) { $transport = [string]$selected.transport }
    $allowed = @($selected.allowed_hosts)
    $assets = @($selected.required_assets)
    $fixedAssets = @("update.json", "update.json.sig", "toefl-house-erp-app.tar")
    if ($transport -ceq "offline") {
        if ($null -eq $selected.allowed_hosts -or $allowed.Count -ne 0 -or
            $selected.metadata_url -cne "" -or $assets.Count -ne $fixedAssets.Count -or
            @($fixedAssets | Where-Object { $assets -cnotcontains $_ }).Count -ne 0) {
            Stop-Update $script:ExitRefused "refused" "messages" "channel.invalid"
        }
    } elseif ($transport -cne "https" -or $allowed.Count -lt 1 -or $allowed.Count -gt 8 -or
              -not (Test-AllowedUrl ([string]$selected.metadata_url) $allowed)) {
        Stop-Update $script:ExitRefused "refused" "messages" "channel.invalid"
    }
    return [pscustomobject]@{
        id = [string]$selected.id
        provider = [string]$selected.provider
        transport = $transport
        metadata_url = [string]$selected.metadata_url
        allowed_hosts = $allowed
        required_assets = $assets
    }
}

function Get-TrustStorePresence {
    if (-not (Test-Path -LiteralPath $trustStorePath -PathType Leaf)) {
        Stop-Update $script:ExitRefused "refused" "messages" "trust.not_provisioned"
    }
    try {
        $store = Read-JsonFile $trustStorePath "The update trust store" $maxJsonBytes
    } catch {
        Stop-Update $script:ExitRefused "refused" "messages" "trust.invalid"
    }
    if ($store.document_type -cne "toefl-house-erp-update-trust-store" -or
        $store.provisioned -ne $true -or
        $null -eq $store.keys -or
        @($store.keys).Count -lt 1) {
        Stop-Update $script:ExitRefused "refused" "messages" "trust.not_provisioned"
    }
}

# GitHub's official release URLs redirect to its asset storage. Do not allow
# general cross-host redirects, user-selected repositories, or insecure URLs.
# This is transport only; the engine still verifies signed release metadata
# and the archive against the separately enrolled institute trust key.
function Get-InstituteReleaseRedirect([Uri]$Origin, [Uri]$Current, [string]$Location) {
    if ($Origin.Scheme -cne 'https' -or $Origin.Host -cne 'github.com' -or
        -not $Origin.IsDefaultPort -or $Origin.UserInfo -or $Origin.Fragment -or $Origin.Query) {
        throw 'Unexpected institute release origin.'
    }
    if ($Origin.AbsolutePath -cnotmatch '^/Frotan2/TOFEL-House-ERP/releases/(?:latest/download|download/[A-Za-z0-9._-]{1,128})/([A-Za-z0-9][A-Za-z0-9._-]{0,127})$') {
        throw 'Redirects are restricted to the official institute release path.'
    }
    $asset = $Matches[1]
    if (-not (Assert-SafeAssetName $asset) -or $Current.Host -cne 'github.com') {
        throw 'Unexpected release redirect chain.'
    }
    $next = $null
    if (-not $Location -or -not [Uri]::TryCreate($Current, $Location, [ref]$next) -or
        $next.Scheme -cne 'https' -or -not $next.IsDefaultPort -or $next.UserInfo -or $next.Fragment) {
        throw 'Unsafe release redirect.'
    }
    if ($next.Host -ceq 'github.com') {
        # Only the unpinned latest alias may resolve to a tagged URL.
        # A fixed tag must never be redirected to a different release.
        if ($Origin.AbsolutePath -cnotlike '/Frotan2/TOFEL-House-ERP/releases/latest/download/*' -or
            $Current.AbsoluteUri -cne $Origin.AbsoluteUri) {
            throw 'A pinned release cannot change its tag.'
        }
        if ($next.Query -or $next.AbsolutePath -cnotmatch '^/Frotan2/TOFEL-House-ERP/releases/download/[A-Za-z0-9._-]{1,128}/([A-Za-z0-9][A-Za-z0-9._-]{0,127})$' -or
            $Matches[1] -cne $asset -or $next.AbsoluteUri -ceq $Current.AbsoluteUri) {
            throw 'Unexpected institute release target.'
        }
    } elseif ($next.Host -cnotin @('release-assets.githubusercontent.com','objects.githubusercontent.com')) {
        throw 'Unexpected release asset storage host.'
    } elseif ($Current.AbsolutePath -clike '/Frotan2/TOFEL-House-ERP/releases/latest/download/*') {
        # Without a tagged hop the following assets cannot be pinned to this
        # same release. Refuse rather than combine bytes from changing latest.
        throw 'The latest release did not resolve to an immutable tag.'
    }
    return $next
}

function Get-PinnedInstituteIndexUrl([Uri]$Origin, [Uri]$Resolved) {
    if ($Origin.Host -cne 'github.com' -or
        $Origin.AbsolutePath -cnotlike '/Frotan2/TOFEL-House-ERP/releases/latest/download/*') {
        return $Origin.AbsoluteUri
    }
    if ($Resolved.Host -cne 'github.com' -or $Resolved.Scheme -cne 'https' -or
        -not $Resolved.IsDefaultPort -or $Resolved.UserInfo -or $Resolved.Query -or $Resolved.Fragment -or
        $Resolved.AbsolutePath -cnotmatch '^/Frotan2/TOFEL-House-ERP/releases/download/[A-Za-z0-9._-]{1,128}/index\.json$') {
        throw 'The release index was not pinned to an exact institute tag.'
    }
    return $Resolved.AbsoluteUri
}

function Save-RemoteFile([string]$Url, [string]$Path, [int64]$MaximumBytes) {
    $partial = $Path + ".part"
    if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue }
    $previousProtocol = [System.Net.ServicePointManager]::SecurityProtocol
    try {
        [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12
        $origin = [Uri]$Url
        $current = $origin
        $tagged = $origin
        for ($hop = 0; ; $hop++) {
            $request = [System.Net.HttpWebRequest]::Create($current)
            $request.Method = "GET"
            $request.AllowAutoRedirect = $false
            $request.Timeout = 60000
            $request.ReadWriteTimeout = 120000
            $request.UserAgent = "TOEFL-House-ERP-Updater/1"
            $response = $request.GetResponse()
            if ([int]$response.StatusCode -notin @(301, 302, 303, 307, 308)) { break }
            try {
                if ($hop -ge 2) { throw 'Too many release redirects.' }
                $current = Get-InstituteReleaseRedirect $origin $current $response.Headers['Location']
                if ($current.Host -ceq 'github.com') { $tagged = $current }
            } finally { $response.Dispose() }
        }
        try {
            if ([int]$response.StatusCode -ne 200) { throw "The update server did not answer with a file." }
            $pinned = Get-PinnedInstituteIndexUrl $origin $tagged
            $length = [int64]$response.ContentLength
            if ($length -gt $MaximumBytes -or $length -eq 0) { throw "The update file size is invalid." }
            # $input is a read-only automatic variable in PowerShell; the
            # response stream needs its own name or the download always fails.
            $responseStream = $response.GetResponseStream()
            $output = [System.IO.File]::Create($partial)
            try {
                $buffer = New-Object byte[] 131072
                [int64]$total = 0
                while (($read = $responseStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                    $total = $total + $read
                    if ($total -gt $MaximumBytes) { throw "The update file is larger than allowed." }
                    $output.Write($buffer, 0, $read)
                }
                if ($total -eq 0 -or ($length -ge 0 -and $total -ne $length)) {
                    throw 'The update transfer was incomplete.'
                }
            } finally {
                $output.Dispose()
                $responseStream.Dispose()
            }
        } finally {
            $response.Dispose()
        }
        Move-Item -LiteralPath $partial -Destination $Path -Force
        return $pinned
    } catch {
        if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue }
        throw
    } finally {
        [System.Net.ServicePointManager]::SecurityProtocol = $previousProtocol
    }
}

function Resolve-ChannelUrl($Channel, [string]$Name) {
    if (-not (Assert-SafeAssetName $Name)) { throw "The update file name is not safe." }
    $baseUri = [System.Uri]::new([string]$Channel.metadata_url)
    $resolved = [System.Uri]::new($baseUri, $Name)
    if (-not (Test-AllowedUrl $resolved.AbsoluteUri $Channel.allowed_hosts)) {
        throw "The update file is not on an allowed provider host."
    }
    return $resolved.AbsoluteUri
}

function Save-OfflineFile([string]$Name, [string]$Path, [int64]$MaximumBytes) {
    $allowedOfflineNames = @("index.json", "update.json", "update.json.sig", "toefl-house-erp-app.tar")
    if ($script:ServicingRuntime) { $allowedOfflineNames += 'toefl-house-erp-host.zip' }
    if ($Name -cnotin $allowedOfflineNames) { throw "The offline update file name is invalid." }
    foreach ($folder in @($updatesRoot, $offlineInbox)) {
        $directory = Get-Item -LiteralPath $folder -Force
        if (-not $directory.PSIsContainer -or ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "The offline update folder must be a regular local directory."
        }
    }
    $file = Get-Item -LiteralPath (Join-Path $offlineInbox $Name) -Force
    if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "The offline update asset must be a regular file."
    }
    if ($file.Length -le 0 -or $file.Length -gt $MaximumBytes) { throw 'The offline update file size is invalid.' }
    if ($script:ServicingRuntime -and $Name -ceq 'toefl-house-erp-app.tar' -and
        [IO.Path]::GetPathRoot($file.FullName).Equals([IO.Path]::GetPathRoot([IO.Path]::GetFullPath($Path)),[StringComparison]::OrdinalIgnoreCase)) {
        # One verified immutable archive, two ordinary NTFS names. This is not
        # a reparse point and does not substitute another volume's free space.
        # All bytes are still independently hashed by authorize/recheck/apply.
        if (Test-Path -LiteralPath $Path) { throw 'The run archive already exists.' }
        New-Item -ItemType HardLink -Path $Path -Target $file.FullName -ErrorAction Stop | Out-Null
        $linked=Get-Item -LiteralPath $Path -Force
        if ($linked.Length -ne $file.Length -or ($linked.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'The ordinary archive hardlink is invalid.' }
        return
    }
    $partial = $Path + ".part"
    $created = $false
    try {
        $source = [IO.File]::Open($file.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
        try {
            if ($source.Length -le 0 -or $source.Length -gt $MaximumBytes) {
                throw "The offline update file size is invalid."
            }
            $target = [IO.File]::Open($partial, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
            $created = $true
            try { $source.CopyTo($target) } finally { $target.Dispose() }
        } finally { $source.Dispose() }
        [IO.File]::Move($partial, $Path)
    } catch {
        if ($created) { Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue }
        throw
    }
}

function Save-ChannelFile($Channel, [string]$Name, [string]$Path, [int64]$MaximumBytes) {
    if ($Channel.transport -ceq "offline") {
        if ($Name -ceq "") { $Name = "index.json" }
        Save-OfflineFile $Name $Path $MaximumBytes
    } else {
        $url = if ($Name -ceq "") { $Channel.metadata_url } else { Resolve-ChannelUrl $Channel $Name }
        $pinned = Save-RemoteFile $url $Path $MaximumBytes
        if ($Name -ceq "") {
            # This is the in-memory run configuration only. The signed
            # manifest and immutable local trust configuration are unchanged.
            $Channel.metadata_url = $pinned
        }
    }
}

# ---------------------------------------------------------------------------
# Engine protocol
# ---------------------------------------------------------------------------

function Invoke-UpdateEngine([string]$Mode) {
    if (-not (Test-Path -LiteralPath $engineStateRoot -PathType Container)) {
        New-Item -ItemType Directory -Path $engineStateRoot -Force | Out-Null
    }
    $engineEntrypoint = if ($script:ServicingRuntime) { '/bin/sh' } else { '/product/update_entrypoint.sh' }
    $arguments = @(
        "run", "--rm", "--user", "root",
        "--volume", ($productRoot + ":" + $containerProductRoot + ":ro"),
        "--volume", ($script:WorkDir + ":" + $containerWorkRoot),
        "--volume", ($engineStateRoot + ":" + $containerEngineState),
        "--entrypoint", $engineEntrypoint
    )
    if ($script:UseObserver) {
        $arguments += @("--mount", "type=bind,source=/var/run/docker.sock,target=/run/th-update-docker.sock,readonly")
    }
    if ($Mode -ceq "apply") {
        $arguments += @("--network", ($composeProject + "_default"))
        $arguments += @("--volume", ($sitesRoot + ":/home/frappe/bench/sites"))
        $arguments += @("--volume", ($logsRoot + ":/home/frappe/bench/logs"))
        if ($script:BackupDirRelative) {
            $arguments += @("--volume", ($script:BackupMount + ":" + $containerProductRoot + "/" + $script:BackupDirRelative + ":ro"))
        }
    } else {
        $arguments += @("--network", "none")
        if ($script:BackupDirRelative) {
            $arguments += @("--volume", ($script:BackupMount + ":" + $containerProductRoot + "/" + $script:BackupDirRelative + ":ro"))
        }
    }
    if ($script:ServicingRuntime) {
        $script:ServicingRuntime = Get-VerifiedOwnerServicingRuntime $script:ServicingRuntime.Root
        foreach ($source in $script:ServicingRuntime.Files) {
            $arguments += @('--volume',($source.Path + ':/product/' + $source.Name + ':ro'))
        }
    }
    # Pin the engine container too: a mutable tag cannot select a different
    # image between independent observation and container creation.
    if ($script:EngineImage) { $arguments += $script:EngineImage } else { $arguments += $imageTag }
    if ($script:ServicingRuntime) { $arguments += '/product/update_entrypoint.sh' }
    return (Invoke-DockerVerbose $arguments)
}

# Detect the installed engine protocol without granting the old engine raw
# Docker access. The probe executes only a shell file test in the pinned image:
# no network, writable filesystem, application mounts or Docker socket.
# Exit 1 means legacy image; every other unexpected error is a hard refusal.
function Test-ImageRequiresObserver([string]$ImageId) {
    if ($ImageId -cnotmatch '^sha256:[0-9a-f]{64}$') {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.installed_version_unknown"
    }
    $probe = Invoke-Docker @(
        "run", "--rm", "--network", "none", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--entrypoint", "/bin/sh", $ImageId,
        "-c", "test -f /product/update_host.py"
    )
    if ($probe.Code -eq 0) { return $true }
    if ($probe.Code -eq 1) { return $false }
    Stop-Update $script:ExitRefused "refused" "launcher" "updater.guard_blocked"
}

function Stop-EngineFailure([string]$Mode, [string]$Version) {
    if ($Mode -ceq "apply") {
        Set-JournalState "recovery-required" $Version
        Stop-Update $script:ExitRecoveryRequired "recovery-required" "launcher" "updater.recovery_required" $Version
    }
    Stop-Update $script:ExitFailed "failed" "launcher" "updater.engine_failed" $Version
}

function Invoke-EngineStep([string]$Mode, $Request, [string]$Version) {
    # One request, one response, one fresh document.  A stale response from an
    # earlier phase must never be read back as if it belonged to this one.
    $encoding = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText((Join-Path $script:WorkDir "request.json"),
        ($Request | ConvertTo-Json -Depth 12), $encoding)
    Remove-Item -LiteralPath (Join-Path $script:WorkDir "response.json") -Force -ErrorAction SilentlyContinue
    Write-Stage "updater.verifying"
    $engineExit = Invoke-UpdateEngine $Mode
    $response = Read-EngineResponse
    if ($null -eq $response) {
        Stop-EngineFailure $Mode $Version
    }
    if ($response.document_type -cne "toefl-house-erp-update-engine-response") {
        Stop-EngineFailure $Mode $Version
    }
    $validEngineExit = (($engineExit -eq $script:ExitAllowed -and $response.decision -ceq "allow") -or
                        ($engineExit -eq $script:ExitRefused -and $response.decision -ceq "refuse"))
    if ($Mode -ceq "apply") {
        # Exit 5 carries a structured migration/verification failure. Return it
        # to the recovery handler; require a coherent exit/status/outcome pair.
        $validEngineExit = (($engineExit -eq $script:ExitAllowed -and $response.status -ceq "succeeded" -and
                             $response.transaction_outcome -ceq "completed") -or
                            ($engineExit -eq $script:ExitFailed -and $response.status -ceq "failed" -and
                             @("safe-abort", "recovery-required") -ccontains [string]$response.transaction_outcome))
    }
    if (-not $validEngineExit) {
        # Exit 4/5 means the engine itself could not decide.  A stray allow in
        # that state would be a fail-open, so treat it as a hard stop.
        Stop-EngineFailure $Mode $Version
    }
    return $response
}

function Assert-EngineAllowed($Response, [string]$Version) {
    $blockers = @(Get-BlockerCodes $Response)
    if ($Response.decision -ceq "allow") {
        if ($Response.PSObject.Properties['warnings']) {
            foreach ($warning in @($Response.warnings)) {
                $code=[string]$warning.code
                if ($code -and -not $script:ReportedUpdateWarnings.ContainsKey($code)) {
                    Write-Message 'messages' $code
                    $script:ReportedUpdateWarnings[$code]=$true
                }
            }
        }
        return $blockers
    }
    $onlyDowngrade = ($blockers.Count -gt 0)
    foreach ($code in $blockers) {
        if ($code -cne "compat.downgrade") { $onlyDowngrade = $false }
    }
    if ($onlyDowngrade) {
        Save-Result -Status "up-to-date" -Section "launcher" -Key "updater.up_to_date" -Version $Version
        Write-Host ""
        Write-Message "launcher" "updater.up_to_date"
        exit $script:ExitAllowed
    }
    $primary = "updater.failed"
    if ($blockers.Count -gt 0 -and $null -ne (Get-Text "messages" $blockers[0])) { $primary = $blockers[0] }
    Save-Result -Status "refused" -Section "messages" -Key $primary -Version $Version -Blockers $blockers
    Write-Host ""
    Write-Message "messages" $primary
    if ($blockers.Count -gt 1) {
        Write-Host ""
        foreach ($code in $blockers) { Write-Message "messages" $code }
    }
    exit $script:ExitRefused
}

function Read-EngineResponse {
    $responsePath = Join-Path $script:WorkDir "response.json"
    if (-not (Test-Path -LiteralPath $responsePath -PathType Leaf)) { return $null }
    try {
        return (Read-JsonFile $responsePath "The update engine response" 1048576)
    } catch {
        return $null
    }
}

function Get-BlockerCodes($Response) {
    $codes = @()
    if ($null -ne $Response -and $null -ne $Response.blockers) {
        foreach ($blocker in @($Response.blockers)) {
            if ($null -ne $blocker -and $null -ne $blocker.code) { $codes += [string]$blocker.code }
        }
    }
    return $codes
}

# ---------------------------------------------------------------------------
# Check pipeline (read-only)
# ---------------------------------------------------------------------------

function Invoke-UpdateCheck([switch]$ManifestOnly) {
    Write-Stage "updater.checking"

    $docker = Get-DockerCommand
    if (-not $docker) {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.engine_missing"
    }
    if (-not (Test-DockerEngine)) {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.guard_blocked"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $dataRoot "secrets\db.env") -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $sitesRoot ($siteName + "\site_config.json")) -PathType Leaf)) {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.not_installed"
    }
    $journalState = Get-JournalState
    if ($journalState -ceq "recovery-required") {
        Write-Stage "updater.recovery_steps"
        Stop-Update $script:ExitRecoveryRequired "recovery-required" "launcher" "updater.recovery_required"
    }
    if ($journalState -ceq "prepared" -or $journalState -ceq "applying") {
        Set-JournalState "recovery-required" ""
        Stop-Update $script:ExitRecoveryRequired "recovery-required" "launcher" "updater.interrupted"
    }
    if ($journalState -ceq "unknown") {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.interrupted"
    }

    $channel = Get-Channel
    Get-TrustStorePresence

    $image = Get-InstalledImage
    $facts = Get-HostFacts $image
    $installed = New-InstalledIdentity $facts
    if (-not $installed.release_sequence) {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.installed_version_unknown"
    }
    # Pin the original image, and expose the root-only observer just for an
    # installed engine that actually contains the hardened observation broker.
    $script:EngineImage = [string]$installed.image_id
    $script:UseObserver = if ($script:ServicingRuntime) { $true } else { Test-ImageRequiresObserver $script:EngineImage }

    # A verified independent backup must exist before any bytes are downloaded.
    # The engine re-verifies the same receipt and every artifact hash; this
    # early check only reports the reason without using the network.
    $script:BackupDirRelative = ""
    $script:BackupMount = ""
    if (-not (Test-Path -LiteralPath $backupReceiptPath -PathType Leaf)) {
        Stop-Update $script:ExitRefused "refused" "messages" "preflight.backup.receipt_missing"
    }
    $receipt = $null
    try { $receipt = Read-JsonFile $backupReceiptPath "The verified backup receipt" $maxJsonBytes } catch {
        Stop-Update $script:ExitRefused "refused" "messages" "preflight.backup.receipt_unreadable"
    }
    $backupPath = [string]$receipt.backup_path
    $backupDrive = [string]$receipt.backup_drive
    $backupSet = [string]$receipt.backup_set
    if (-not $backupPath -or -not $backupDrive -or -not (Assert-SafeAssetName $backupSet)) {
        Stop-Update $script:ExitRefused "refused" "messages" "preflight.backup.receipt_invalid"
    }
    if (-not (Test-Path -LiteralPath $backupPath -PathType Container)) {
        Stop-Update $script:ExitRefused "refused" "messages" "preflight.backup.artifact_invalid"
    }
    $expectedRoot = [System.IO.Path]::GetFullPath((Join-Path ($backupDrive + "\") "TOEFL-House-ERP-Backups"))
    $expectedSet = [System.IO.Path]::GetFullPath((Join-Path $expectedRoot $backupSet))
    if (-not [string]::Equals([System.IO.Path]::GetFullPath($backupPath), $expectedSet,
                              [System.StringComparison]::OrdinalIgnoreCase)) {
        Stop-Update $script:ExitRefused "refused" "messages" "preflight.backup.receipt_invalid"
    }
    $script:BackupMount = $backupPath
    $script:BackupDirRelative = "data/update-backup-set"

    $free = [int64]0
    try { $free = Get-DriveFreeBytes $productRoot } catch { $free = [int64]0 }
    if ($free -lt ($minFreeBytes + $minArchiveBytes)) {
        Stop-Update $script:ExitRefused "refused" "messages" "preflight.disk.insufficient"
    }

    # Download into a private run folder.  Nothing is extracted or executed.
    if (-not (Test-Path -LiteralPath $runsRoot -PathType Container)) {
        New-Item -ItemType Directory -Path $runsRoot -Force | Out-Null
    }
    $runId = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ") + "-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
    $script:WorkDir = Join-Path $runsRoot $runId
    New-Item -ItemType Directory -Path $script:WorkDir -Force | Out-Null

    $stagingStage = if ($channel.transport -ceq "offline") { "updater.staging_offline" } else { "updater.downloading" }
    $fileFailure = if ($channel.transport -ceq "offline") { "updater.offline_failed" } else { "updater.download_failed" }
    Write-Stage $stagingStage
    $indexPath = Join-Path $script:WorkDir "index.json"
    try {
        Save-ChannelFile $channel "" $indexPath $maxIndexBytes
    } catch {
        $failure = if ($channel.transport -ceq "offline") { $fileFailure } else { "updater.network_failed" }
        Stop-Update $script:ExitRefused "refused" "launcher" $failure
    }
    try {
        $index = Read-JsonFile $indexPath "The update index" $maxIndexBytes
    } catch {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.package_invalid"
    }
    if ($index.schema_version -ne 1 -or
        $index.document_type -cne "toefl-house-erp-update-index" -or
        $index.product -cne "TOEFL House ERP" -or
        [string]$index.channel -cne $channel.id -or
        $null -eq $index.latest) {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.package_invalid"
    }
    $latest = $index.latest
    $targetVersion = [string]$latest.version
    $manifestName = [string]$latest.manifest
    $signatureName = [string]$latest.signature
    $archiveName = [string]$latest.archive
    if (-not (Assert-SafeAssetName $targetVersion) -or
        -not (Assert-SafeAssetName $manifestName) -or
        -not (Assert-SafeAssetName $signatureName) -or
        -not (Assert-SafeAssetName $archiveName)) {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.package_invalid"
    }
    # The index only names files. When the provider pins an asset list, a name
    # outside it is refused before the network is touched.
    $required = @($channel.required_assets)
    if ($required.Count -gt 0) {
        foreach ($name in @($manifestName, $signatureName, $archiveName)) {
            if ($required -cnotcontains $name) {
                Stop-Update $script:ExitRefused "refused" "launcher" "updater.package_invalid"
            }
        }
    }

    $manifestPath = Join-Path $script:WorkDir "manifest.json"
    $signaturePath = Join-Path $script:WorkDir "signature.json"
    $archivePath = Join-Path $script:WorkDir "toefl-house-erp-app.tar"
    Write-Stage "updater.verifying"
    # Only the small signed documents are fetched first.  The image archive is
    # downloaded after the manifest phase allows it, so a forged, unauthorized
    # or incompatible release never costs the customer a single image byte.
    try {
        Save-ChannelFile $channel $manifestName $manifestPath $maxJsonBytes
        Save-ChannelFile $channel $signatureName $signaturePath $maxJsonBytes
    } catch {
        Stop-Update $script:ExitRefused "refused" "launcher" $fileFailure
    }

    $workRelative = "data/updates/runs/" + $runId
    $archiveRelative = $workRelative + "/toefl-house-erp-app.tar"
    $request = [ordered]@{
        action = "preflight"
        now_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        site = $siteName
        product_root = $containerProductRoot
        host_updater_version = $script:HostUpdaterVersion
        trust_store = "data/updates/trust-store.json"
        channel = Get-EngineChannelRelativePath
        manifest = $workRelative + "/manifest.json"
        signature = $workRelative + "/signature.json"
        archive = ""
        backup_receipt = "data/activation/backup-receipt.json"
        backup_dir = $script:BackupDirRelative
        recovery_authorization = ""
        recovery_signature = ""
        recovery_signature_2 = ""
        installed = [pscustomobject]@{
            version = [string]$installed.version
            release_sequence = $installed.release_sequence
            source_revision = [string]$installed.source_revision
            image_labels = $installed.image_labels
            image_id = [string]$installed.image_id
        }
        journal_state = $journalState
        host = $facts
    }
    if (Test-Path -LiteralPath $recoveryAuthorizationPath -PathType Leaf) {
        $request.recovery_authorization = "data/updates/recovery-authorization.json"
    }
    if (Test-Path -LiteralPath $recoverySignaturePath -PathType Leaf) {
        $request.recovery_signature = "data/updates/recovery-authorization.sig"
    }
    if (Test-Path -LiteralPath $recoverySignature2Path -PathType Leaf) {
        $request.recovery_signature_2 = "data/updates/recovery-authorization-2.sig"
    }
    # Phase A: signed manifest, authorization, compatibility and local
    # readiness.  Nothing is downloaded into the image path until this allows.
    $response = Invoke-EngineStep "preflight" $request $targetVersion
    [void](Assert-EngineAllowed $response $targetVersion)
    $manifestTransaction = $response.transaction
    if ($null -eq $manifestTransaction -or $null -eq $manifestTransaction.transaction_id) {
        Stop-Update $script:ExitFailed "failed" "launcher" "updater.engine_failed" $targetVersion
    }
    # The index is only a transport hint. Display and download only the
    # target identified by the authenticated engine response.
    if ($null -eq $response.target -or [string]$response.target.version -cne $targetVersion) {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.package_invalid" $targetVersion
    }
    # Checking is intentionally metadata-only. Install always performs
    # fresh preflight, downloads the archive and obtains full authorization.
    # Never retain a Check result as permission to mutate the application.
    if ($ManifestOnly) {
        return [pscustomobject]@{ Version = [string]$response.target.version }
    }

    Write-Stage $stagingStage
    try {
        Save-ChannelFile $channel $archiveName $archivePath $maxArchiveBytes
    } catch {
        Stop-Update $script:ExitRefused "refused" "launcher" $fileFailure
    }
    $archiveItem = Get-Item -LiteralPath $archivePath -Force
    if ($archiveItem.Length -lt $minArchiveBytes -or $archiveItem.Length -gt $maxArchiveBytes) {
        Stop-Update $script:ExitRefused "refused" "messages" "release.archive.size_mismatch" $targetVersion
    }
    # Transport check only: the signed manifest is the authority, and the
    # engine re-verifies the same bytes inside the container below.
    if ($null -ne $latest.archive_size_bytes -and [int64]$latest.archive_size_bytes -ne $archiveItem.Length) {
        Stop-Update $script:ExitRefused "refused" "messages" "release.archive.size_mismatch" $targetVersion
    }
    if ($null -ne $latest.archive_sha256) {
        $actual = (Get-ProductFileSha256 -LiteralPath $archivePath)
        if ($actual -cne ([string]$latest.archive_sha256).ToLowerInvariant()) {
            Stop-Update $script:ExitRefused "refused" "messages" "release.archive.hash_mismatch" $targetVersion
        }
    }

    # Phase B: bind the downloaded image to the manifest decision.  The engine
    # re-reads every mutable fact and issues a short-lived authorization; apply
    # accepts nothing else.
    if ($response.target.PSObject.Properties['host_service'] -and $null -ne $response.target.host_service) {
        $hostPlan = $response.target.host_service
        if ([string]$hostPlan.archive -cne 'toefl-house-erp-host.zip') { throw 'Unsupported host archive.' }
        Save-ChannelFile $channel ([string]$hostPlan.archive) (Join-Path $script:WorkDir 'toefl-house-erp-host.zip') 16777216
    }
    $request.action = "authorize"
    $request.archive = $archiveRelative
    $request.transaction = $manifestTransaction
    $response = Invoke-EngineStep "authorize" $request $targetVersion
    [void](Assert-EngineAllowed $response $targetVersion)
    $transaction = $response.transaction
    if ($null -eq $transaction -or [string]$transaction.phase -cne "authorized") {
        Stop-Update $script:ExitFailed "failed" "launcher" "updater.engine_failed" $targetVersion
    }

    $sequence = $null
    if ($null -ne $response.target -and $null -ne $response.target.image) {
        $sequence = $response.target.release_sequence
    }
    return [pscustomobject]@{
        Allowed = $true
        Transport = $channel.transport
        Version = $targetVersion
        Archive = $archivePath
        Sequence = $sequence
        Transaction = $transaction
        Installed = $installed
        Facts = $facts
        JournalState = $journalState
        Manifest = $workRelative + "/manifest.json"
        Signature = $workRelative + "/signature.json"
        RunFolder = $workRelative
        Response = $response
        Request = $request
        ObserverRequired = [bool]$script:UseObserver
    }
}

# ---------------------------------------------------------------------------
# Install pipeline (mutating, engine-gated)
# ---------------------------------------------------------------------------

function Invoke-UpdateStart([string]$ExpectedImageId) {
    # Never let Compose silently recreate missing storage after any update.
    try {
        . (Join-Path $windowsRoot "Test Existing Installation.ps1")
        Test-ExistingInstallation -ProductRoot $productRoot
    } catch { return $false }
    $image = Get-InstalledImage
    if ($null -eq $image -or [string]$image.Id -cne $ExpectedImageId) { return $false }
    # The verified migration already ran. Do not rerun bootstrap or recreate
    # DB/Redis dependencies after the preservation census.
    $code = Invoke-Compose @("up", "-d", "--no-build", "--no-deps", "web", "worker", "scheduler", "socketio")
    return ($code -eq 0)
}

function Wait-ForApplication([int]$Tries) {
    for ($index = 0; $index -lt $Tries; $index++) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8000/" -TimeoutSec 10
            if ([int]$response.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Seconds 10
    }
    return $false
}

function Save-OfflineRecoveryCheckpoint($Check, $Transaction) {
    $previous = [string]$Check.Installed.image_id
    $receiptDigest = [string]$Transaction.evidence.backup_receipt_sha256
    $backupSet = [string]$Transaction.evidence.backup_set
    if ($previous -cnotmatch '^sha256:[0-9a-f]{64}$' -or $previous -cne [string]$Transaction.installed.image_id -or
        $receiptDigest -cnotmatch '^[0-9a-f]{64}$' -or -not (Assert-SafeAssetName $backupSet) -or
        [string]$Transaction.evidence.recovery_authorization_sha256 -cnotmatch '^[0-9a-f]{64}$' -or
        [string]$Check.RunFolder -cnotmatch '^data/updates/runs/[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$') {
        throw "The offline update did not authorize a recoverable prior release."
    }
    $receiptCopy = Join-Path $script:WorkDir "pre-update-backup-receipt.json"
    [IO.File]::Copy($backupReceiptPath, $receiptCopy, $false)
    if ((Get-ProductFileSha256 -LiteralPath $receiptCopy) -cne $receiptDigest) {
        throw "The verified backup receipt changed before the update."
    }
    $pin = "toefl-house-erp-app:recovery-" + $previous.Substring(7)
    if ((Invoke-DockerVerbose @("tag", $previous, $pin)) -ne 0) {
        throw "The prior verified image could not be preserved."
    }
    $checkpoint = [ordered]@{
        schema_version = 1
        document_type = "toefl-house-erp-offline-recovery-checkpoint"
        site = $siteName
        previous_version = [string]$Transaction.installed.version
        previous_source_revision = [string]$Transaction.installed.source_revision
        previous_image_id = $previous
        recovery_image_tag = $pin
        target_version = $Check.Version
        backup_set = $backupSet
        backup_receipt_sha256 = $receiptDigest
    }
    $path = Join-Path $script:WorkDir "recovery-checkpoint.json"
    $partial = $path + ".part"
    [IO.File]::WriteAllText($partial, ($checkpoint | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
    [IO.File]::Move($partial, $path)
    $script:RecoveryCheckpoint = $Check.RunFolder + "/recovery-checkpoint.json"
}

function Get-AuthorizedRuntimeImageId($Image) {
    if ($Image.PSObject.Properties['runtime_id']) { return [string]$Image.runtime_id }
    return [string]$Image.config_digest
}

function Repair-OwnerApplicationMetadata([string]$ImageId) {
    if (-not $script:HostTransaction -or $script:HostTransaction.Phase -cne 'committed' -or
        $ImageId -cnotmatch '^sha256:[0-9a-f]{64}$') { throw 'Authorized committed host transaction required for UID migration.' }
    $repair = @(
        'import os',
        'for root in (''/home/frappe/bench/sites'',''/home/frappe/bench/logs''):',
        '    if os.path.islink(root) or not os.path.isdir(root): raise RuntimeError(''Unsafe application storage root'')',
        '    os.chown(root,1000,1000)',
        '    for base,dirs,files in os.walk(root,followlinks=False):',
        '        for name in dirs+files:',
        '            path=os.path.join(base,name)',
        '            if not os.path.islink(path): os.chown(path,1000,1000)',
        'print(''Authorized UID metadata migration completed; no file bytes changed.'')'
    ) -join [char]10
    $result = Invoke-Docker @('run','--rm','--network','none','--user','root',
        '--volume',($sitesRoot+':/home/frappe/bench/sites'),
        '--volume',($logsRoot+':/home/frappe/bench/logs'),
        '--entrypoint','python3',$ImageId,'-c',$repair)
    if ($result.Code -ne 0) { throw 'Application UID metadata migration failed.' }
}

function Get-PreservedDatabaseIdentity {
    $db=Invoke-Docker @('container','inspect','toefl-house-erp-db','--format','{{.Id}}|{{.Image}}|{{json .Mounts}}')
    $volume=Invoke-Docker @('volume','inspect',$volumeName,'--format','{{.Name}}|{{.CreatedAt}}|{{.Mountpoint}}')
    if($db.Code -ne 0 -or $volume.Code -ne 0){throw 'The original database storage cannot be independently observed.'}
    $dbText=(@($db.Output|ForEach-Object{[string]$_}) -join [char]10).Trim()
    $volumeText=(@($volume.Output|ForEach-Object{[string]$_}) -join [char]10).Trim()
    $parts=$dbText -split '\|',3
    if($parts.Count -ne 3 -or $parts[0] -cnotmatch '^[0-9a-f]{64}$' -or $parts[1] -cnotmatch '^sha256:[0-9a-f]{64}$'){throw 'Database container identity is malformed.'}
    $mounts=@($parts[2]|ConvertFrom-Json)
    if($mounts.Count -ne 1 -or $mounts[0].Type -cne 'volume' -or $mounts[0].Name -cne $volumeName -or $mounts[0].Destination -cne '/var/lib/mysql' -or
        -not $volumeText.StartsWith($volumeName+'|',[StringComparison]::Ordinal)){throw 'Database mount identity differs from this installation.'}
    $hash=[Security.Cryptography.SHA256]::Create()
    try{return [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($dbText+[char]10+$volumeText))).Replace('-','').ToLowerInvariant()}finally{$hash.Dispose()}
}

function Restore-OwnerNonmigratingCode($Check,[string]$PreviousImageId,$Report) {
    if(-not $script:HostTransaction -or $null -eq $Report -or $Report.status -cne 'succeeded' -or
        $PreviousImageId -cnotmatch '^sha256:[0-9a-f]{64}$' -or $Check.Installed.image_id -cne $PreviousImageId -or
        $Check.Response.plan.database_migration -cne 'none' -or $Check.Response.plan.reversible -ne $true -or
        $script:DatabaseIdentitySHA256 -cnotmatch '^[0-9a-f]{64}$' -or
        (Get-PreservedDatabaseIdentity) -cne $script:DatabaseIdentitySHA256){throw 'No verified nonmigrating code-only rollback is available.'}
    if($script:HostTransaction.Phase -cne 'rolled-back'){Undo-OwnerHostServiceTransaction $script:HostTransaction}
    if((Invoke-DockerVerbose @('tag',$PreviousImageId,$imageTag)) -ne 0){throw 'The preserved prior image is unavailable.'}
    if(-not(Invoke-UpdateStart $PreviousImageId) -or -not(Wait-ForApplication 18)){throw 'The preserved prior application could not become ready.'}
    if((Get-PreservedDatabaseIdentity) -cne $script:DatabaseIdentitySHA256){throw 'Database identity changed during code rollback.'}
    # The old factory identity is still the protected installed-image record.
    # Its daily Start requires an idle journal. The separate permanent host
    # transaction remains rolled-back with all hashes and authorization ID.
    Set-JournalState 'idle' ([string]$Check.Installed.version)
    Save-Result -Status 'rolled-back' -Section 'launcher' -Key 'updater.failed' -Version $Check.Version
}

function Invoke-UpdateInstall($Check) {
    if (-not $ConfirmationAccepted) {
        Stop-Update $script:ExitRefused "cancelled" "launcher" "updater.cancelled"
    }
    Write-Stage "updater.applying"

    $previousImageId = [string]$Check.Installed.image_id
    $candidateImageId = Get-AuthorizedRuntimeImageId $Check.Response.target.image
    if ($candidateImageId -cnotmatch '^sha256:[0-9a-f]{64}$') {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.package_invalid" $Check.Version
    }

    # Check and Install may be separated in time. Re-verify the exact signed
    # archive with the installed engine immediately before importing bytes.
    $script:EngineImage = $previousImageId
    # A hardened installed image still requires its broker on later upgrades.
    # Never give the raw Docker socket to a legacy installed engine.
    $script:UseObserver = [bool]$Check.ObserverRequired
    $oldRequest = $Check.Request
    $oldRequest.action = "preflight"
    $oldRequest.archive = ""
    $oldRequest.Remove("transaction")
    $oldPreflight = Invoke-EngineStep "preflight" $oldRequest $Check.Version
    [void](Assert-EngineAllowed $oldPreflight $Check.Version)
    $oldRequest.action = "authorize"
    $oldRequest.archive = ($Check.RunFolder + "/toefl-house-erp-app.tar")
    $oldRequest.transaction = $oldPreflight.transaction
    $oldAuthorization = Invoke-EngineStep "authorize" $oldRequest $Check.Version
    [void](Assert-EngineAllowed $oldAuthorization $Check.Version)
    if ([string]$oldAuthorization.transaction.phase -cne "authorized" -or
        (Get-AuthorizedRuntimeImageId $oldAuthorization.target.image) -cne $candidateImageId) {
        Stop-Update $script:ExitRefused "refused" "launcher" "updater.package_invalid" $Check.Version
    }
    if ($Check.Transport -ceq "offline") {
        Save-OfflineRecoveryCheckpoint $Check $oldAuthorization.transaction
    }

    # The installed engine verified the signed archive, but an older image
    # cannot issue a live-host authorization. Import the candidate while all
    # services still run, verify its image ID, then restore the old Compose tag.
    $loaded = Invoke-DockerVerbose @("load", "--input", $Check.Archive)
    if ($loaded -ne 0) {
        Invoke-DockerVerbose @("tag", $previousImageId, $imageTag) | Out-Null
        Set-JournalState "recovery-required" $Check.Version
        Stop-Update $script:ExitRecoveryRequired "recovery-required" "launcher" "updater.recovery_required" $Check.Version
    }
    $loadedImage = Get-InstalledImage
    if ($null -eq $loadedImage -or [string]$loadedImage.Id -cne $candidateImageId) {
        Invoke-DockerVerbose @("tag", $previousImageId, $imageTag) | Out-Null
        Set-JournalState "recovery-required" $Check.Version
        Stop-Update $script:ExitRecoveryRequired "recovery-required" "launcher" "updater.recovery_required" $Check.Version
    }
    if ((Invoke-DockerVerbose @("tag", $previousImageId, $imageTag)) -ne 0) {
        Set-JournalState "recovery-required" $Check.Version
        Stop-Update $script:ExitRecoveryRequired "recovery-required" "launcher" "updater.recovery_required" $Check.Version
    }
    $script:EngineImage = $candidateImageId
    $script:UseObserver = $true

    # Begin a fresh schema-2 authorization inside the verified candidate.
    # It observes the actual running host through the authenticated broker.
    $freshRequest = $Check.Request
    $freshRequest.action = "preflight"
    $freshRequest.archive = ""
    $freshRequest.Remove("transaction")
    $freshPreflight = Invoke-EngineStep "preflight" $freshRequest $Check.Version
    [void](Assert-EngineAllowed $freshPreflight $Check.Version)
    $freshRequest.action = "authorize"
    $freshRequest.archive = ($Check.RunFolder + "/toefl-house-erp-app.tar")
    $freshRequest.transaction = $freshPreflight.transaction
    $freshAuthorization = Invoke-EngineStep "authorize" $freshRequest $Check.Version
    [void](Assert-EngineAllowed $freshAuthorization $Check.Version)
    if ($null -eq $freshAuthorization.transaction -or
        [string]$freshAuthorization.transaction.phase -cne "authorized") {
        Stop-Update $script:ExitFailed "failed" "launcher" "updater.engine_failed" $Check.Version
    }
    $recheckRequest = $freshRequest
    $recheckRequest.action = "recheck"
    $recheckRequest.transaction = $freshAuthorization.transaction
    $recheck = Invoke-EngineStep "recheck" $recheckRequest $Check.Version
    [void](Assert-EngineAllowed $recheck $Check.Version)
    $script:ActiveTransactionId = [string]$freshAuthorization.transaction.transaction_id
    if ($freshAuthorization.target.PSObject.Properties['host_service'] -and $null -ne $freshAuthorization.target.host_service) {
        if (-not $script:ServicingRuntime) { throw 'Authenticated host servicing runtime is required.' }
        $script:HostTransaction = New-OwnerHostServiceTransaction $freshAuthorization.target.host_service `
            (Join-Path $script:WorkDir 'toefl-house-erp-host.zip') $productRoot $script:WorkDir $script:ActiveTransactionId
    }
    $script:DatabaseIdentitySHA256=Get-PreservedDatabaseIdentity
    if($script:HostTransaction){
        $script:HostTransaction|Add-Member -NotePropertyName DatabaseIdentitySHA256 -NotePropertyValue $script:DatabaseIdentitySHA256
        Write-OwnerHostTransaction $script:HostTransaction
    }
    Set-JournalState "prepared" $Check.Version
    Write-Stage "updater.verifying"
    $stopped = Invoke-Compose @("stop", "web", "worker", "scheduler", "socketio")
    if ($stopped -ne 0) {
        Set-JournalState "recovery-required" $Check.Version
        Stop-Update $script:ExitRecoveryRequired "recovery-required" "launcher" "updater.recovery_required" $Check.Version
    }

    if ((Invoke-DockerVerbose @("tag", $candidateImageId, $imageTag)) -ne 0) {
        Set-JournalState "recovery-required" $Check.Version
        Stop-Update $script:ExitRecoveryRequired "recovery-required" "launcher" "updater.recovery_required" $Check.Version
    }

    Set-JournalState "applying" $Check.Version
    $script:EngineImage = $candidateImageId
    $applyRequest = [ordered]@{
        action = "apply"
        site = $siteName
        product_root = $containerProductRoot
        manifest = $Check.Manifest
        signature = $Check.Signature
        trust_store = "data/updates/trust-store.json"
        archive = ($Check.RunFolder + "/toefl-house-erp-app.tar")
        transaction = $freshAuthorization.transaction
        backup_receipt = "data/activation/backup-receipt.json"
        backup_dir = $script:BackupDirRelative
        recovery_authorization = ""
        recovery_signature = ""
        recovery_signature_2 = ""
        sites_dir = "/home/frappe/bench/sites"
        bench = "/build/tools/bin/bench"
        host_updater_version = $script:HostUpdaterVersion
        migrate_replays = 2
        command_timeout_seconds = 1800
    }
    if (Test-Path -LiteralPath $recoveryAuthorizationPath -PathType Leaf) {
        $applyRequest.recovery_authorization = "data/updates/recovery-authorization.json"
    }
    if (Test-Path -LiteralPath $recoverySignaturePath -PathType Leaf) {
        $applyRequest.recovery_signature = "data/updates/recovery-authorization.sig"
    }
    if (Test-Path -LiteralPath $recoverySignature2Path -PathType Leaf) {
        $applyRequest.recovery_signature_2 = "data/updates/recovery-authorization-2.sig"
    }

    $report = Invoke-EngineStep "apply" $applyRequest $Check.Version
    $outcome = "safe-abort"
    $status = "failed"
    if ($null -ne $report) {
        if ($null -ne $report.transaction_outcome) { $outcome = [string]$report.transaction_outcome }
        if ($null -ne $report.status) { $status = [string]$report.status }
    }
    if ($status -ne "succeeded") {
        $blockers = Get-BlockerCodes $report
        if ($outcome -ceq "safe-abort") {
            # The database was not migrated, but the refusal may mean its
            # volume vanished or changed. Compose up could create an empty
            # replacement, so safe-abort never means safe automatic restart.
            if ($previousImageId) {
                Invoke-DockerVerbose @("tag", $previousImageId, $imageTag) | Out-Null
            }
        }
        # A migration may already have changed the database.  Never start the
        # stack as if the update succeeded, and never restore over live data.
        Set-JournalState "recovery-required" $Check.Version
        $primary = "updater.recovery_required"
        if ($blockers.Count -gt 0 -and $null -ne (Get-Text "messages" $blockers[0])) { $primary = $blockers[0] }
        Save-Result -Status "recovery-required" -Section "launcher" -Key "updater.recovery_required" `
            -Version $Check.Version -Blockers $blockers
        Write-Host ""
        Write-Message "launcher" "updater.recovery_required"
        Write-Message "messages" $primary
        if ($blockers.Count -gt 1) {
            foreach ($code in $blockers) { Write-Message "messages" $code }
        }
        exit $script:ExitRecoveryRequired
    }

    if ($script:HostTransaction) {
        try {
            Complete-OwnerHostServiceTransaction $script:HostTransaction
            Repair-OwnerApplicationMetadata $candidateImageId
        } catch {
            try { Restore-OwnerNonmigratingCode $Check $previousImageId $report } catch { Set-JournalState 'recovery-required' $Check.Version }
            throw 'Host servicing did not complete. Exact prior code was restored when possible; database was not replaced.'
        }
    }
    Write-Stage "updater.applying"
    if ((Get-PreservedDatabaseIdentity) -cne $script:DatabaseIdentitySHA256) {
        Set-JournalState 'recovery-required' $Check.Version
        throw 'The preserved database container or volume changed; no new application was started.'
    }
    if (-not (Invoke-UpdateStart $candidateImageId)) {
        if($script:HostTransaction){
            try{Restore-OwnerNonmigratingCode $Check $previousImageId $report;throw 'The new application did not start; exact prior code was restored.'}
            catch{if((Get-JournalState) -cne 'idle'){Set-JournalState 'recovery-required' $Check.Version};throw}
        }
        Set-JournalState "recovery-required" $Check.Version
        Save-Result -Status "recovery-required" -Section "launcher" -Key "updater.recovery_required" -Version $Check.Version
        Write-Host ""
        Write-Message "launcher" "updater.recovery_required"
        exit $script:ExitRecoveryRequired
    }
    if (-not (Wait-ForApplication 180)) {
        if($script:HostTransaction){
            try{Restore-OwnerNonmigratingCode $Check $previousImageId $report;throw 'The new application did not become healthy; exact prior code was restored.'}
            catch{if((Get-JournalState) -cne 'idle'){Set-JournalState 'recovery-required' $Check.Version};throw}
        }
        Set-JournalState "recovery-required" $Check.Version
        Save-Result -Status "recovery-required" -Section "launcher" -Key "updater.recovery_required" -Version $Check.Version
        Write-Host ""
        Write-Message "launcher" "updater.recovery_required"
        exit $script:ExitRecoveryRequired
    }
    if ((Get-PreservedDatabaseIdentity) -cne $script:DatabaseIdentitySHA256) {
        Set-JournalState 'recovery-required' $Check.Version
        throw 'The preserved database identity changed after application startup.'
    }
    # The candidate was authenticated by the signed-update engine and is now
    # running healthy. Record its exact Docker ID before completing the journal.
    # If this fails, leave the update in recovery-required state; do not
    # silently fall back to the old factory manifest on the next daily Start.
    & powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (
        Join-Path $windowsRoot 'Verify Package Image.ps1'
    ) -VerifyLoadedImage -RecordSignedUpdateImage -ExpectedUpdatedImageId $candidateImageId `
       -ExpectedUpdatedVersion $Check.Version -ExpectedUpdatedRevision ([string]$Check.Response.target.source_revision)
    if ($LASTEXITCODE -ne 0) {
        Set-JournalState "recovery-required" $Check.Version
        Stop-Update $script:ExitRecoveryRequired "recovery-required" "launcher" "updater.recovery_required" $Check.Version
    }
    Set-JournalState "completed" $Check.Version
    Save-Result -Status "completed" -Section "launcher" -Key "updater.completed" -Version $Check.Version
    Write-Host ""
    Write-Message "launcher" "updater.completed"
    return $true
}

# ---------------------------------------------------------------------------
# Offline smoke test (no Docker, no network, no customer data)
# ---------------------------------------------------------------------------

function Invoke-SmokeTest {
    $failures = New-Object System.Collections.ArrayList

    # The catalogue must contain every section and key the launcher uses.
    try {
        $catalog = Get-Catalog
        foreach ($section in @("messages", "launcher", "ui")) {
            if ($null -eq $catalog.$section) { [void]$failures.Add("missing section " + $section) }
        }
        foreach ($key in @("updater.checking", "updater.available", "updater.completed", "updater.failed",
                           "updater.recovery_required", "updater.installed_version_unknown", "updater.not_installed",
                           "updater.engine_failed", "updater.engine_missing", "updater.cancelled")) {
            if ($null -eq (Get-Text "launcher" $key)) { [void]$failures.Add("missing launcher " + $key) }
        }
        foreach ($key in @("button.check", "button.install", "label.current", "label.available", "window.title")) {
            if ($null -eq (Get-Text "ui" $key)) { [void]$failures.Add("missing ui " + $key) }
        }
    } catch {
        [void]$failures.Add("catalogue: " + $_.Exception.Message)
    }

    # URL policy: https only, allowlisted host, no credentials, no port, no fragment.
    $hosts = @("updates.toefl-house.example")
    if (-not (Test-AllowedUrl "https://updates.toefl-house.example/stable/index.json" $hosts)) {
        [void]$failures.Add("allowed https URL was rejected")
    }
    foreach ($bad in @("http://updates.toefl-house.example/stable/index.json",
                       "https://evil.example/stable/index.json",
                       "https://user:secret@updates.toefl-house.example/index.json",
                       "https://updates.toefl-house.example:8443/index.json",
                       "https://updates.toefl-house.example/index.json#fragment")) {
        if (Test-AllowedUrl $bad $hosts) { [void]$failures.Add("unsafe URL was accepted: " + $bad) }
    }

    # Asset names never carry a path, a traversal or an absolute root.
    foreach ($bad in @("..", "../manifest.json", "a/b.json", "/etc/passwd", "C:\secret", "", ".hidden")) {
        if (Assert-SafeAssetName $bad) { [void]$failures.Add("unsafe asset name was accepted: " + $bad) }
    }
    foreach ($good in @("toefl-house-erp-app.tar", "update.json", "update.json.sig")) {
        if (-not (Assert-SafeAssetName $good)) { [void]$failures.Add("safe asset name was rejected: " + $good) }
    }

    # Use real Windows file I/O, with no Docker, trust provisioning or site.
    $originalUpdatesRoot = $script:updatesRoot
    $originalInbox = $script:offlineInbox
    $testRoot = Join-Path $env:TEMP ("toefl-offline-update-" + [guid]::NewGuid().ToString("N"))
    $script:updatesRoot = $testRoot
    $script:offlineInbox = Join-Path $testRoot "offline-inbox"
    $inboxIndex = Join-Path $script:offlineInbox "index.json"
    $stagedIndex = Join-Path $testRoot "staged-index.json"
    $partialIndex = $stagedIndex + ".part"
    try {
        [void][IO.Directory]::CreateDirectory($script:offlineInbox)
        [IO.File]::WriteAllText($inboxIndex, "offline fixture")
        Save-ChannelFile ([pscustomobject]@{transport="offline"}) "" $stagedIndex 100
        if ([IO.File]::ReadAllText($stagedIndex) -cne "offline fixture") { throw "Offline staging altered the asset" }
        [IO.File]::Delete($stagedIndex)
        foreach ($probe in @(
            @{ name="index.json"; limit=2 },
            @{ name="../index.json"; limit=100 },
            @{ name="update.json"; limit=100 }
        )) {
            $refused = $false
            try { Save-OfflineFile $probe.name $stagedIndex $probe.limit } catch { $refused = $true }
            if (-not $refused -or [IO.File]::Exists($stagedIndex)) { throw "Unsafe offline input was staged" }
        }
        [IO.File]::WriteAllText($partialIndex, "preserve")
        $refused = $false
        try { Save-OfflineFile "index.json" $stagedIndex 100 } catch { $refused = $true }
        if (-not $refused -or [IO.File]::ReadAllText($partialIndex) -cne "preserve") {
            throw "Offline staging did not preserve an existing partial file"
        }
    } catch {
        [void]$failures.Add("offline staging: " + $_.Exception.Message)
    } finally {
        foreach ($file in @($inboxIndex, $stagedIndex, $partialIndex)) { [IO.File]::Delete($file) }
        if ([IO.Directory]::Exists($script:offlineInbox)) { [IO.Directory]::Delete($script:offlineInbox) }
        if ([IO.Directory]::Exists($testRoot)) { [IO.Directory]::Delete($testRoot) }
        $script:updatesRoot = $originalUpdatesRoot
        $script:offlineInbox = $originalInbox
    }

    # Release sequence table must match product/update_engine.py exactly.
    $expected = @{
        "2026.10.24" = 2026102400
        "2026.11.01" = 2026110100
        "2027.1.2" = 2027010200
        "2026.11" = 2026110000
        "2026.11.01.2" = 2026110102
        "2026" = 2026000000
    }
    foreach ($version in $expected.Keys) {
        try {
            if ((ConvertTo-ReleaseSequence $version) -ne $expected[$version]) {
                [void]$failures.Add("sequence mismatch for " + $version)
            }
        } catch {
            [void]$failures.Add("sequence rejected for " + $version)
        }
    }
    foreach ($bad in @("ci-windows-package", "2026.11.01-rc1", "v2026.11.01", "", "..", "9999.1.1")) {
        $threw = $false
        try { [void](ConvertTo-ReleaseSequence $bad) } catch { $threw = $true }
        if (-not $threw) { [void]$failures.Add("unsupported version accepted: " + $bad) }
    }

    # A non-terminal journal must stop a second update from starting.
    # Get-JournalState reads the script scope, so the probe must replace the
    # script-scope path; a local copy would test the customer's real journal.
    $originalJournal = $script:journalPath
    $script:journalPath = Join-Path $env:TEMP ("toefl-house-journal-" + [guid]::NewGuid().ToString("N") + ".json")
    try {
        [System.IO.File]::WriteAllText($script:journalPath,
            '{"schema_version":1,"document_type":"toefl-house-erp-update-journal","phase":"applying"}')
        if ((Get-JournalState) -cne "applying") { [void]$failures.Add("journal phase was not read") }
        [System.IO.File]::WriteAllText($script:journalPath, '{"phase":"nonsense"}')
        if ((Get-JournalState) -cne "unknown") { [void]$failures.Add("invalid journal was not rejected") }
        Remove-Item -LiteralPath $script:journalPath -Force -ErrorAction SilentlyContinue
        if ((Get-JournalState) -cne "idle") { [void]$failures.Add("absent journal was not idle") }
    } finally {
        Remove-Item -LiteralPath $script:journalPath -Force -ErrorAction SilentlyContinue
        $script:journalPath = $originalJournal
    }

    if ($failures.Count -gt 0) {
        foreach ($failure in $failures) { Write-Host ("FAILED: " + $failure) }
        throw "Windows update controls failed their offline checks."
    }
    Write-Host "Windows update controls initialized; fail-closed checks verified."
    exit 0
}

# One-time internal channel enrollment. This is a configuration operation,
# not permission to migrate a site. Never replace enrolled recovery authority.
function Get-InstitutePublicTrustBytes([string]$Path,[string]$Fingerprint) {
    if ($Fingerprint -cnotmatch '^[0-9a-fA-F]{64}$') { throw 'Enter the independently recorded 64-character public trust fingerprint.' }
    $file = Get-Item -LiteralPath $Path -Force
    if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $file.Length -lt 2 -or $file.Length -gt $maxJsonBytes) { throw 'Choose a regular public trust JSON file.' }
    $bytes = [IO.File]::ReadAllBytes($file.FullName)
    if ($bytes.Length -lt 2 -or $bytes.Length -gt $maxJsonBytes) { throw 'Public trust file size changed.' }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $actual = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','') }
    finally { $sha.Dispose() }
    if ($actual -ine $Fingerprint) { throw 'Public trust fingerprint does not match. No configuration was changed.' }
    return ,$bytes
}

function Assert-InstituteEnrollmentDestination([byte[]]$TrustBytes) {
    foreach ($directory in @($productRoot,$dataRoot,$updatesRoot,(Split-Path -Parent $channelPath))) {
        $item = Get-Item -LiteralPath $directory -Force
        if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Linked or unexpected installation directory.'
        }
    }
    if ((Get-JournalState) -cnotin @('idle','completed','rolled-back') -or
        $script:ServicingRuntime -or (Test-Path -LiteralPath $ownerPolicyPath) -or
        (Test-Path -LiteralPath $ownerChannelPath)) {
        throw 'Existing recovery or Owner servicing enrollment must be preserved.'
    }
    $channelItem = Get-Item -LiteralPath $channelPath -Force
    if ($channelItem.PSIsContainer -or ($channelItem.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Unexpected installed channel file.'
    }
    $config = Read-JsonFile $channelPath 'Installed channel' $maxJsonBytes
    if ($config.schema_version -ne 1 -or $config.document_type -cne 'toefl-house-erp-update-channels' -or
        $config.product -cne 'TOEFL House ERP' -or $config.default_channel -cne 'stable' -or
        @($config.channels).Count -ne 1 -or $config.channels[0].id -cne 'stable' -or
        $config.channels[0].enabled -ne $false) {
        throw 'An existing channel configuration will not be replaced by first-time enrollment.'
    }
    if (Test-Path -LiteralPath $trustStorePath) {
        $old = Get-Item -LiteralPath $trustStorePath -Force
        if ($old.PSIsContainer -or ($old.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $old.Length -gt $maxJsonBytes) {
            throw 'Unexpected installed trust file.'
        }
        $existing = [IO.File]::ReadAllBytes($trustStorePath)
        if ([Convert]::ToBase64String($existing) -cne [Convert]::ToBase64String($TrustBytes)) {
            $stub = Read-JsonFile $trustStorePath 'Installed trust' $maxJsonBytes
            if ($stub.schema_version -ne 1 -or $stub.document_type -cne 'toefl-house-erp-update-trust-store' -or
                $stub.product -cne 'TOEFL House ERP' -or $stub.provisioned -ne $false -or
                $null -eq $stub.keys -or @($stub.keys).Count -ne 0) {
                throw 'Existing trusted keys will not be overwritten. Preserve the recovery authorities.'
            }
        }
    }
}

function Publish-InstituteConfigurationFile([string]$Destination,[byte[]]$Bytes) {
    $pending = $Destination + '.' + [guid]::NewGuid().ToString('N') + '.enrollment'
    try {
        $stream = [IO.File]::Open($pending,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        try { $stream.Write($Bytes,0,$Bytes.Length); $stream.Flush($true) }
        finally { $stream.Dispose() }
        if ([IO.File]::Exists($Destination)) { [IO.File]::Replace($pending,$Destination,[NullString]::Value) }
        else { [IO.File]::Move($pending,$Destination) }
    } finally { if ([IO.File]::Exists($pending)) { [IO.File]::Delete($pending) } }
}

function Invoke-InstituteUpdateEnrollment([string]$Path,[string]$Fingerprint) {
    # Only the installed internal central-PC package may use this path.
    $expected = [IO.Path]::GetFullPath((Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'TOEFL House ERP/Customer/product'))
    if (-not $productRoot.Equals($expected,[StringComparison]::OrdinalIgnoreCase) -or
        -not (Test-Path -LiteralPath (Join-Path $productRoot 'prerequisites/vendor-downloads.json') -PathType Leaf) -or
        (Test-Path -LiteralPath (Join-Path $productRoot 'release/customer-release.sig.json')) -or
        -not (Test-Path -LiteralPath (Join-Path $sitesRoot ($siteName + '\site_config.json')) -PathType Leaf)) {
        throw 'Open the installed internal ERP on the central computer.'
    }
    $trustBytes = Get-InstitutePublicTrustBytes $Path $Fingerprint
    if (-not (Get-DockerCommand)) { throw 'Open Docker Desktop first.' }
    . (Join-Path $windowsRoot 'Test Local Docker.ps1')
    Assert-LocalDockerEngine
    foreach ($directory in @($productRoot,$dataRoot,$updatesRoot,(Split-Path -Parent $channelPath))) {
        if (Test-Path -LiteralPath $directory) {
            $item = Get-Item -LiteralPath $directory -Force
            if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw 'Linked or unexpected installation directory.'
            }
        }
    }
    Protect-UpdateFolder
    if (Test-Path -LiteralPath $lockPath) { throw 'An existing update lock must be resolved first.' }
    if (-not (Enter-UpdateLock)) { throw 'Another update action is running.' }
    $work = $null
    try {
        Assert-InstituteEnrollmentDestination $trustBytes
        $image = Get-InstalledImage
        if (-not $image -or [string]$image.Id -cnotmatch '^sha256:[0-9a-f]{64}$') { throw 'Installed ERP image could not be verified.' }
        $work = Join-Path $updatesRoot ('enrollment-' + [guid]::NewGuid().ToString('N'))
        [void][IO.Directory]::CreateDirectory($work)
        [IO.File]::WriteAllBytes((Join-Path $work 'trust-store.json'),$trustBytes)
        $channel = [pscustomobject]@{id='stable';provider='The TOEFL House';transport='https';
            metadata_url='https://github.com/Frotan2/TOFEL-House-ERP/releases/latest/download/index.json';
            allowed_hosts=@('github.com');required_assets=@('update.json','update.json.sig','toefl-house-erp-app.tar');enabled=$true}
        # Keep the configured latest alias; this run pins its resolved tag.
        $config = @{schema_version=1;document_type='toefl-house-erp-update-channels';product='TOEFL House ERP';
            default_channel='stable';channels=@($channel)}
        $encoding = New-Object Text.UTF8Encoding($false)
        $channelBytes = $encoding.GetBytes(($config | ConvertTo-Json -Depth 6))
        [IO.File]::WriteAllBytes((Join-Path $work 'channel.json'),$channelBytes)
        Save-ChannelFile $channel '' (Join-Path $work 'index.json') $maxIndexBytes
        Save-ChannelFile $channel 'update.json' (Join-Path $work 'update.json') $maxJsonBytes
        Save-ChannelFile $channel 'update.json.sig' (Join-Path $work 'update.json.sig') $maxJsonBytes
        # Verify using the installed engine, not a script or key from GitHub.
        # No site, Docker socket, credentials, writable mount or network.
        $verifyCode = @'
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, "/product")
import update_engine as engine
p = Path("/enrollment")
now = datetime.now(timezone.utc)
store = engine.load_trust_store(p / "trust-store.json", now=now)
engine.load_channel_config(p / "channel.json", channel_id="stable")
manifest = engine.verify_manifest_signature(p / "update.json", p / "update.json.sig", store, now=now)
if not (manifest["channel"] == "stable" and manifest["release_status"] == "PRODUCTION RELEASE"
        and manifest["production_authorization"] == "AUTHORIZED"):
    raise ValueError("Release not authorized")
index = engine.load_json_file(p / "index.json", "release index")
if not (index["schema_version"] == 1 and index["document_type"] == "toefl-house-erp-update-index"
        and index["product"] == engine.PRODUCT and index["channel"] == "stable"):
    raise ValueError("Unexpected release index")
latest = index["latest"]
expected = {"version": manifest["version"], "release_sequence": manifest["release_sequence"],
            "source_revision": manifest["source_revision"], "manifest": "update.json",
            "signature": "update.json.sig", "archive": "toefl-house-erp-app.tar",
            "archive_sha256": manifest["image"]["sha256"], "archive_size_bytes": manifest["image"]["size_bytes"]}
if not isinstance(latest, dict) or not all(latest.get(k) == v for k, v in expected.items()):
    raise ValueError("Index differs from signed manifest")
print("TH_INSTITUTE_CHANNEL_VERIFIED")
'@
        [IO.File]::WriteAllText((Join-Path $work 'verify.py'),$verifyCode,$encoding)
        $result = Invoke-Docker @('run','--rm','--pull','never','--network','none','--read-only',
            '--cap-drop','ALL','--security-opt','no-new-privileges','--user','frappe',
            '--volume',($work + ':/enrollment:ro'),'--entrypoint','python3',[string]$image.Id,'-I','-B','/enrollment/verify.py')
        if ($result.Code -ne 0 -or @($result.Output) -cnotcontains 'TH_INSTITUTE_CHANNEL_VERIFIED') {
            throw 'No authorized stable release could be verified with this public key. The channel remains disabled.'
        }
        # Recheck mutable local state before the first write. Trust first,
        # channel last: interruption leaves a disabled channel and retry is safe.
        Assert-InstituteEnrollmentDestination $trustBytes
        Publish-InstituteConfigurationFile $trustStorePath $trustBytes
        Publish-InstituteConfigurationFile $channelPath $channelBytes
    } finally {
        try {
            if ($work -and [IO.Directory]::Exists($work)) {
                foreach ($name in @('trust-store.json','channel.json','index.json','update.json','update.json.sig','verify.py')) {
                    try { [IO.File]::Delete((Join-Path $work $name)) } catch { }
                }
                try { [IO.Directory]::Delete($work) } catch { }
            }
        } finally { Exit-UpdateLock }
    }
}

function Show-InstituteUpdateCenter {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $form = New-Object Windows.Forms.Form
    $form.Text = 'TOEFL House ERP | Secure Updates'
    $form.StartPosition = 'CenterScreen'
    $form.ClientSize = New-Object Drawing.Size(580,335)
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.Font = New-Object Drawing.Font('Segoe UI',10)
    $intro = New-Object Windows.Forms.Label
    $intro.SetBounds(20,18,540,80)
    $intro.Text = 'One-time setup. Choose the public trust-store.json from your institute release workstation and enter its independently recorded fingerprint. An authorized release must already be published on GitHub. Your private key stays offline.'
    $form.Controls.Add($intro)
    $label = New-Object Windows.Forms.Label
    $label.SetBounds(20,105,540,22)
    $label.Text = 'Public trust file'
    $form.Controls.Add($label)
    $fileBox = New-Object Windows.Forms.TextBox
    $fileBox.SetBounds(20,132,430,27)
    $fileBox.ReadOnly = $true
    $form.Controls.Add($fileBox)
    $browse = New-Object Windows.Forms.Button
    $browse.SetBounds(460,129,100,32)
    $browse.Text = 'Browse...'
    $form.Controls.Add($browse)
    $browse.Add_Click({
        $picker = New-Object Windows.Forms.OpenFileDialog
        try {
            $picker.Filter = 'Public trust JSON|trust-store.json'
            if ($picker.ShowDialog($form) -eq [Windows.Forms.DialogResult]::OK) { $fileBox.Text = $picker.FileName }
        } finally { $picker.Dispose() }
    })
    $fingerLabel = New-Object Windows.Forms.Label
    $fingerLabel.SetBounds(20,175,540,22)
    $fingerLabel.Text = 'Public trust SHA-256 fingerprint (64 characters)'
    $form.Controls.Add($fingerLabel)
    $finger = New-Object Windows.Forms.TextBox
    $finger.SetBounds(20,201,540,27)
    $finger.MaxLength = 64
    $form.Controls.Add($finger)
    $enable = New-Object Windows.Forms.Button
    $enable.SetBounds(20,250,255,42)
    $enable.Text = 'Enable Secure Updates'
    $form.Controls.Add($enable)
    $close = New-Object Windows.Forms.Button
    $close.SetBounds(410,250,150,42)
    $close.Text = 'Close'
    $close.DialogResult = [Windows.Forms.DialogResult]::Cancel
    $form.CancelButton = $close
    $form.Controls.Add($close)
    $enable.Add_Click({
        $answer = [Windows.Forms.MessageBox]::Show($form,'Trust this independently confirmed institute release key and enable the verified channel? No update or database migration will run.','Confirm institute trust',[Windows.Forms.MessageBoxButtons]::YesNo,[Windows.Forms.MessageBoxIcon]::Warning,[Windows.Forms.MessageBoxDefaultButton]::Button2)
        if ($answer -ne [Windows.Forms.DialogResult]::Yes) { return }
        $enable.Enabled = $false
        $browse.Enabled = $false
        $close.Enabled = $false
        $form.UseWaitCursor = $true
        try {
            Invoke-InstituteUpdateEnrollment $fileBox.Text $finger.Text.Trim()
            [void][Windows.Forms.MessageBox]::Show($form,'Secure update channel configured. Use Check for Updates. Backup and recovery checks still apply.','Configuration completed')
            $form.Close()
        } catch {
            [void][Windows.Forms.MessageBox]::Show($form,$_.Exception.Message,'Configuration stopped safely',[Windows.Forms.MessageBoxButtons]::OK,[Windows.Forms.MessageBoxIcon]::Warning)
        } finally {
            $form.UseWaitCursor = $false
            $enable.Enabled = $true
            $browse.Enabled = $true
            $close.Enabled = $true
        }
    })
    try { [void]$form.ShowDialog() } finally { $form.Dispose() }
}

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if ($SmokeTest) { Invoke-SmokeTest }
if ($Action -eq "Configure") { Show-InstituteUpdateCenter; exit 0 }

if ($Action -eq "Install") {
    try {
        . (Join-Path $windowsRoot 'Test Local Docker.ps1')
        Assert-LocalDockerEngine
    } catch {
        [Console]::Error.WriteLine($_.Exception.Message)
        exit $script:ExitRefused
    }
}
Protect-UpdateFolder
if (-not (Enter-UpdateLock)) {
    Stop-Update $script:ExitRefused "busy" "launcher" "updater.already_running"
}
try {
    $check = Invoke-UpdateCheck -ManifestOnly:($Action -eq "Check")
    if ($Action -eq "Install") {
        [void](Invoke-UpdateInstall $check)
        exit $script:ExitAllowed
    } else {
        Save-Result -Status "update-available" -Section "launcher" -Key "updater.available" -Version $check.Version
        Write-Stage "updater.available"
        Write-Message "launcher" "updater.available"
        Write-Host ("Target version: " + $check.Version)
        exit $script:ExitAllowed
    }
} catch {
    $message = $_.Exception.Message
    Write-Host ""
    Write-Host ("Update stopped safely: " + $message)
    Save-Result -Status "failed" -Section "launcher" -Key "updater.failed" -Version ""
    exit $script:ExitFailed
} finally {
    Exit-UpdateLock
}
