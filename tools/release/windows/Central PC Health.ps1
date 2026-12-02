#Requires -Version 5.1
# Read-only central PC dashboard. No start, repair, backup, credential read,
# configuration change, Docker volume creation, or network access grant.
param([switch]$Probe, [switch]$SmokeTest)
$ErrorActionPreference = 'Stop'
function Format-Health([psobject]$report) {
    @(
        'Local ERP: ' + [string]$report.ERP
        'Database storage: ' + [string]$report.Storage
        'Windows drive: ' + [string]$report.Disk
        'Online connector: ' + [string]$report.Connector
        'Encrypted backup: ' + [string]$report.Backup
        ''
        'Online staff login and backup recovery need separate verification.'
        'No repair, restart or data change was attempted.'
    ) -join [Environment]::NewLine
}
if ($SmokeTest) {
    $sample = [pscustomobject]@{ ERP = 'Ready locally'; Storage = 'Location confirmed, contents not tested'; Disk = '20 GiB free'; Connector = 'Running locally, online access not verified'; Backup = 'Receipt present, use Verify Backup' }
    $summary = Format-Health $sample
    foreach ($required in @('Ready locally','online access not verified','use Verify Backup','No repair')) {
        if (-not $summary.Contains($required)) { throw 'Health summary qualification failed.' }
    }
    exit 0
}
if ($Probe) {
    $root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
    $result = [ordered]@{
        ERP = 'Not verified'
        Storage = 'Not verified'
        Disk = 'Not available'
        Connector = 'Not verified'
        Backup = 'No verification receipt found'
    }
    try {
        $drive = New-Object IO.DriveInfo([IO.Path]::GetPathRoot($root))
        if ($drive.IsReady) {
            $free = [Math]::Floor($drive.AvailableFreeSpace / 1GB)
            $result.Disk = "$free GiB free"
            if ($free -lt 10) { $result.Disk += ' - low space; contact support' }
        }
    } catch { }
    try {
        $connector = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
        if (-not $connector) { $result.Connector = 'Service not found' }
        elseif ($connector.Status -eq 'Running') { $result.Connector = 'Running locally, online access not verified' }
        else { $result.Connector = 'Service not running' }
    } catch { }
    if (Test-Path -LiteralPath (Join-Path $root 'data\activation\backup-receipt.json') -PathType Leaf) {
        $result.Backup = 'Receipt present, use Verify Backup'
    }
    $site = Test-Path -LiteralPath (Join-Path $root 'data\sites\toeflhouse.localhost\site_config.json') -PathType Leaf
    $secret = Test-Path -LiteralPath (Join-Path $root 'data\secrets\db.env') -PathType Leaf
    $claim = Test-Path -LiteralPath (Join-Path $root 'data\.installation-claim')
    if (-not $site -and -not $secret -and -not $claim) {
        $result.ERP = 'No local installation markers found'
        $result.Storage = 'Not checked; no permission to reinstall implied'
    } elseif (-not $site -or -not $secret) {
        $result.ERP = 'Incomplete local installation; contact support'
        $result.Storage = 'Preserve existing data; do not reinstall'
    } else {
        try {
            foreach ($bin in @("$env:ProgramFiles\Docker\Docker\resources\bin",
                "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin")) {
                if (Test-Path -LiteralPath (Join-Path $bin 'docker.exe') -PathType Leaf) { $env:PATH = $bin + ';' + $env:PATH }
            }
            . (Join-Path $PSScriptRoot 'Test Local Docker.ps1')
            . (Join-Path $PSScriptRoot 'Test Existing Installation.ps1')
            Assert-LocalDockerEngine
            Test-ExistingInstallation -ProductRoot $root
            $result.Storage = 'Location confirmed, contents not tested'
            Test-ProductServicesReady
            $result.ERP = 'Ready locally; login not tested'
        } catch {
            $result.ERP = 'Not ready or could not be verified'
        }
    }
    [pscustomobject]$result
    exit 0
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$form = New-Object System.Windows.Forms.Form
$form.Text = 'TOEFL House ERP | System health'
$form.StartPosition = 'CenterScreen'
$form.ClientSize = New-Object System.Drawing.Size(620, 330)
$form.MinimumSize = New-Object System.Drawing.Size(500, 300)
$heading = New-Object System.Windows.Forms.Label
$heading.Text = 'Central PC health'
$heading.Font = New-Object System.Drawing.Font('Segoe UI', 18, [System.Drawing.FontStyle]::Bold)
$heading.ForeColor = [System.Drawing.Color]::FromArgb(228, 6, 19)
$heading.Location = New-Object System.Drawing.Point(20, 18)
$heading.Size = New-Object System.Drawing.Size(570, 36)
$form.Controls.Add($heading)
$details = New-Object System.Windows.Forms.TextBox
$details.Location = New-Object System.Drawing.Point(20, 65)
$details.Size = New-Object System.Drawing.Size(580, 195)
$details.Anchor = 'Top, Bottom, Left, Right'
$details.Font = New-Object System.Drawing.Font('Segoe UI', 10)
$details.Multiline = $true
$details.ReadOnly = $true
$details.ScrollBars = 'Vertical'
$details.Text = 'Checking this computer without making changes...'
$form.Controls.Add($details)
$refresh = New-Object System.Windows.Forms.Button
$refresh.Text = 'Check again'
$refresh.Location = New-Object System.Drawing.Point(20, 280)
$refresh.Size = New-Object System.Drawing.Size(145, 32)
$refresh.Anchor = 'Bottom, Left'
$form.Controls.Add($refresh)
$script:job = $null
$script:deadline = $null
$script:sourceFile = $PSCommandPath
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 500
function Start-HealthCheck {
    if ($script:job) { return }
    $refresh.Enabled = $false
    $details.Text = 'Checking this computer without making changes...'
    try {
        $script:job = Start-Job -ScriptBlock { param($path) & $path -Probe } -ArgumentList $script:sourceFile
        $script:deadline = [DateTime]::UtcNow.AddSeconds(60)
        $timer.Start()
    } catch {
        $details.Text = 'Health check could not start. No changes were made.'
        $refresh.Enabled = $true
    }
}
$timer.Add_Tick({
    if (-not $script:job) { $timer.Stop(); return }
    if ($script:job.State -eq 'Running' -or $script:job.State -eq 'NotStarted') {
        if ([DateTime]::UtcNow -lt $script:deadline) { return }
        $details.Text = 'Health check timed out. Try again or contact support. No changes were made.'
        Stop-Job -Job $script:job -ErrorAction SilentlyContinue
    } elseif ($script:job.State -eq 'Completed') {
        $rows = @(Receive-Job -Job $script:job -ErrorAction SilentlyContinue)
        if ($rows.Count -eq 1 -and $rows[0].PSObject.Properties['ERP']) { $details.Text = Format-Health $rows[0] }
        else { $details.Text = 'Health check did not return a verified result.' }
    } else { $details.Text = 'Health check did not finish. No changes were made.' }
    Remove-Job -Job $script:job -Force -ErrorAction SilentlyContinue
    $script:job = $null
    $timer.Stop()
    $refresh.Enabled = $true
})
$refresh.Add_Click({ Start-HealthCheck })
$form.Add_Shown({ Start-HealthCheck })
$form.Add_FormClosing({
    $timer.Stop()
    if ($script:job) { Stop-Job -Job $script:job -ErrorAction SilentlyContinue; Remove-Job -Job $script:job -Force -ErrorAction SilentlyContinue }
})
[void]$form.ShowDialog()
$timer.Dispose()
$form.Dispose()
