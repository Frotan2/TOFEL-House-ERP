#Requires -Version 5.1
# Read-only central PC dashboard. No start, repair, backup, credential read,
# configuration change, Docker volume creation, or network access grant.
param([switch]$Probe, [switch]$SmokeTest)
$ErrorActionPreference = 'Stop'

function Format-Health([psobject]$report) {
    $lines = @(
        'Local ERP: ' + [string]$report.ERP
        'Database storage: ' + [string]$report.Storage
        'Windows drive: ' + [string]$report.Disk
        'Online connector: ' + [string]$report.Connector
        'Encrypted backup: ' + [string]$report.Backup
    )
    if ($report.PSObject.Properties['PowerPlan'] -and $report.PowerPlan) {
        $lines += ('Server power plan: ' + [string]$report.PowerPlan)
    }
    if ($report.PSObject.Properties['OnlineEndpoint'] -and $report.OnlineEndpoint) {
        $lines += ('Online address (erp.toeflhouse.com): ' + [string]$report.OnlineEndpoint)
    }
    $lines += @(
        ''
        'Online staff login and backup recovery need separate verification.'
        'No repair, restart or data change was attempted.'
    )
    return ($lines -join [Environment]::NewLine)
}

function Invoke-HealthProbe {
    param([string]$scriptDir)
    $root = [IO.Path]::GetFullPath((Join-Path $scriptDir '..'))
    $result = [ordered]@{
        ERP = 'Not verified'
        Storage = 'Not verified'
        Disk = 'Not available'
        Connector = 'Not verified'
        Backup = 'No verification receipt found'
        PowerPlan = 'Not checked'
        OnlineEndpoint = 'Not checked'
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
        if (-not $connector) {
            $result.Connector = 'Service not found'
        } elseif ($connector.Status -eq 'Running') {
            $extra = ''
            try {
                $scExe = Join-Path $env:SystemRoot 'System32\sc.exe'
                $qf = @(& $scExe qfailure cloudflared 2>$null) -join ' '
                if ($qf -match 'RESTART') { $extra = ' (auto-restart enabled)' }
            } catch { }
            $result.Connector = 'Running locally' + $extra + ', online access not verified'
        } else {
            $result.Connector = 'Service not running (' + $connector.Status + ')'
        }
    } catch { }
    try {
        $powercfg = Join-Path $env:SystemRoot 'System32\powercfg.exe'
        $activeScheme = @(& $powercfg /getactivescheme 2>$null) -join ' '
        if ($activeScheme -match 'a6f3108d-44ae-487c-8df9-223503c39e65') {
            $result.PowerPlan = 'TOEFL House ERP - Central PC (active)'
        } elseif ($activeScheme) {
            $result.PowerPlan = 'Standard Windows power plan (use Server power settings for AC wake)'
        }
    } catch { }
    try {
        $tls12 = [Net.SecurityProtocolType]::Tls12
        if (([Net.ServicePointManager]::SecurityProtocol -band $tls12) -eq 0) {
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor $tls12
        }
        $req = [Net.HttpWebRequest]::Create('https://erp.toeflhouse.com')
        $req.Method = 'HEAD'
        $req.Timeout = 5000
        $req.AllowAutoRedirect = $false
        $resp = $null
        try {
            $resp = $req.GetResponse()
            $result.OnlineEndpoint = 'HTTPS reachable (HTTP ' + [int]$resp.StatusCode + ')'
        } catch [Net.WebException] {
            if ($_.Exception.Response) {
                $code = [int]$_.Exception.Response.StatusCode
                if ($code -in @(301, 302, 303, 307, 308, 401, 403)) {
                    $result.OnlineEndpoint = 'Protected by Cloudflare Access (HTTP ' + $code + ')'
                } else {
                    $result.OnlineEndpoint = 'HTTP ' + $code + ' response'
                }
            } else {
                $result.OnlineEndpoint = 'Offline or unreachable from this PC'
            }
        } finally {
            if ($resp) { $resp.Close() }
        }
    } catch {
        $result.OnlineEndpoint = 'Offline or unreachable from this PC'
    }
    $receiptPath = Join-Path $root 'data\activation\backup-receipt.json'
    if (Test-Path -LiteralPath $receiptPath -PathType Leaf) {
        try {
            $age = (Get-Item -LiteralPath $receiptPath -Force).LastWriteTime
            $result.Backup = 'Receipt present (' + $age.ToString('yyyy-MM-dd HH:mm') + '), use Verify Backup'
        } catch {
            $result.Backup = 'Receipt present, use Verify Backup'
        }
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
            . (Join-Path $scriptDir 'Test Local Docker.ps1')
            . (Join-Path $scriptDir 'Test Existing Installation.ps1')
            Assert-LocalDockerEngine
            Test-ExistingInstallation -ProductRoot $root
            $result.Storage = 'Location confirmed, contents not tested'
            Test-ProductServicesReady
            $result.ERP = 'Ready locally; login not tested'
        } catch {
            $result.ERP = 'Not ready or could not be verified'
        }
    }
    return [pscustomobject]$result
}

if ($SmokeTest) {
    $sample = [pscustomobject]@{
        ERP = 'Ready locally'
        Storage = 'Location confirmed, contents not tested'
        Disk = '20 GiB free'
        Connector = 'Running locally, online access not verified'
        Backup = 'Receipt present, use Verify Backup'
        PowerPlan = 'TOEFL House ERP - Central PC (active)'
        OnlineEndpoint = 'Protected by Cloudflare Access (HTTP 302)'
    }
    $summary = Format-Health $sample
    foreach ($required in @('Ready locally','online access not verified','use Verify Backup','No repair')) {
        if (-not $summary.Contains($required)) { throw 'Health summary qualification failed.' }
    }
    exit 0
}
if ($Probe) {
    Invoke-HealthProbe $PSScriptRoot
    exit 0
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$form = New-Object System.Windows.Forms.Form
$form.Text = 'TOEFL House ERP | System health'
$form.StartPosition = 'CenterScreen'
$form.ClientSize = New-Object System.Drawing.Size(640, 380)
$form.MinimumSize = New-Object System.Drawing.Size(520, 320)
$form.BackColor = [System.Drawing.Color]::White
$iconPath = Join-Path $PSScriptRoot 'toefl-house.ico'
if (Test-Path -LiteralPath $iconPath -PathType Leaf) {
    try { $form.Icon = New-Object System.Drawing.Icon($iconPath) } catch { }
}
$heading = New-Object System.Windows.Forms.Label
$heading.Text = 'Central PC health'
$heading.Font = New-Object System.Drawing.Font('Segoe UI', 16, [System.Drawing.FontStyle]::Bold)
$heading.ForeColor = [System.Drawing.Color]::FromArgb(228, 6, 19)
$heading.Location = New-Object System.Drawing.Point(20, 18)
$heading.Size = New-Object System.Drawing.Size(590, 34)
$form.Controls.Add($heading)
$details = New-Object System.Windows.Forms.TextBox
$details.Location = New-Object System.Drawing.Point(20, 62)
$details.Size = New-Object System.Drawing.Size(600, 250)
$details.Anchor = 'Top, Bottom, Left, Right'
$details.Font = New-Object System.Drawing.Font('Segoe UI', 10)
$details.Multiline = $true
$details.ReadOnly = $true
$details.ScrollBars = 'Vertical'
$details.BackColor = [System.Drawing.Color]::FromArgb(248, 249, 250)
$details.Text = 'Checking this computer without making changes...'
$form.Controls.Add($details)
$refresh = New-Object System.Windows.Forms.Button
$refresh.Text = 'Check again'
$refresh.Location = New-Object System.Drawing.Point(20, 328)
$refresh.Size = New-Object System.Drawing.Size(145, 34)
$refresh.Anchor = 'Bottom, Left'
$form.Controls.Add($refresh)
$closeButton = New-Object System.Windows.Forms.Button
$closeButton.Text = 'Close'
$closeButton.Location = New-Object System.Drawing.Point(510, 328)
$closeButton.Size = New-Object System.Drawing.Size(110, 34)
$closeButton.Anchor = 'Bottom, Right'
$closeButton.Add_Click({ $form.Close() })
$form.Controls.Add($closeButton)

$script:psRun = $null
$script:asyncHandle = $null
$script:deadline = $null
$script:scriptDir = $PSScriptRoot
$script:probeBody = (Get-Command Invoke-HealthProbe -CommandType Function).ScriptBlock.ToString()
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 400

function Stop-ActiveProbe {
    if ($script:psRun) {
        try { $script:psRun.Stop() } catch { }
        try { $script:psRun.Dispose() } catch { }
        $script:psRun = $null
    }
    $script:asyncHandle = $null
}

function Start-HealthCheck {
    if ($script:psRun) { return }
    $refresh.Enabled = $false
    $details.Text = 'Checking this computer without making changes...'
    try {
        # In-process Runspace avoids Start-Job child process policy failures.
        $ps = [PowerShell]::Create()
        [void]$ps.AddScript($script:probeBody).AddArgument($script:scriptDir)
        $script:psRun = $ps
        $script:asyncHandle = $ps.BeginInvoke()
        $script:deadline = [DateTime]::UtcNow.AddSeconds(60)
        $timer.Start()
    } catch {
        Stop-ActiveProbe
        $details.Text = 'Health check could not start. No changes were made.'
        $refresh.Enabled = $true
    }
}

$timer.Add_Tick({
    if (-not $script:psRun -or -not $script:asyncHandle) { $timer.Stop(); return }
    if (-not $script:asyncHandle.IsCompleted) {
        if ([DateTime]::UtcNow -lt $script:deadline) { return }
        $details.Text = 'Health check timed out. Try again or contact support. No changes were made.'
        Stop-ActiveProbe
        $timer.Stop()
        $refresh.Enabled = $true
        return
    }
    try {
        $rows = @($script:psRun.EndInvoke($script:asyncHandle))
        if ($rows.Count -ge 1 -and $rows[-1].PSObject.Properties['ERP']) {
            $details.Text = Format-Health $rows[-1]
        } else {
            $details.Text = 'Health check did not return a verified result.'
        }
    } catch {
        $details.Text = 'Health check did not finish. No changes were made.'
    }
    Stop-ActiveProbe
    $timer.Stop()
    $refresh.Enabled = $true
})

$refresh.Add_Click({ Start-HealthCheck })
$form.Add_Shown({ Start-HealthCheck })
$form.Add_FormClosing({
    $timer.Stop()
    Stop-ActiveProbe
})
[void]$form.ShowDialog()
$timer.Dispose()
$form.Dispose()
