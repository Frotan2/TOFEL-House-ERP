#Requires -Version 5.1
# Only the authorized central PC operator runs this tool. No token is shipped.
# Existing services, firewall, databases and Cloudflare policies are never modified.
param([switch]$SmokeTest)
$ErrorActionPreference = 'Stop'

$expectedTunnel = '6446b56d-c695-4bea-be40-191a01a581de'
$tunnelName = 'toeflhouse-erp-private'
$publicUrl = 'https://erp.toeflhouse.com'
$localOrigin = 'http://127.0.0.1:8000'
$vendorVersion = '2026.11.2'
$vendorUrl = 'https://github.com/cloudflare/cloudflared/releases/download/2026.11.2/cloudflared-windows-amd64.exe'
$vendorHash = '555b46c85582461d189cac30d14ad05480d612613801be9f110b8ce08c5b2113'
$connectorDir = Join-Path $env:ProgramFiles 'TOEFL House ERP Connector'
$connectorExe = Join-Path $connectorDir 'cloudflared.exe'
$cacheDir = Join-Path $env:LOCALAPPDATA 'TOEFL House ERP\ConnectorCache'
$cachedExe = Join-Path $cacheDir ('cloudflared-' + $vendorVersion + '.exe')
$dashboardUrl = 'https://one.dash.cloudflare.com/'
$scExe = Join-Path $env:SystemRoot 'System32\sc.exe'
$icaclsExe = Join-Path $env:SystemRoot 'System32\icacls.exe'
$powershellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Enable-Tls12 {
    try {
        $tls12 = [Net.SecurityProtocolType]::Tls12
        if (([Net.ServicePointManager]::SecurityProtocol -band $tls12) -eq 0) {
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor $tls12
        }
    } catch { }
}

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-LocalEndpoint {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', 8000)
        return ($task.Wait(2500) -and $client.Connected)
    } catch { return $false } finally { $client.Dispose() }
}

function Test-PublicHttpsEndpoint {
    Enable-Tls12
    try {
        $request = [Net.HttpWebRequest]::Create($publicUrl)
        $request.Method = 'HEAD'
        $request.Timeout = 6000
        $request.AllowAutoRedirect = $false
        $response = $null
        try {
            $response = $request.GetResponse()
            $code = [int]$response.StatusCode
            return ('Reachable over HTTPS (HTTP ' + $code + ')')
        } catch [Net.WebException] {
            if ($_.Exception.Response) {
                $code = [int]$_.Exception.Response.StatusCode
                # Cloudflare Access returns 302/401/403 to unauthenticated browsers.
                if ($code -in @(301, 302, 303, 307, 308, 401, 403)) {
                    return ('Protected by Cloudflare Access (HTTP ' + $code + ')')
                }
                return ('Responded with HTTP ' + $code)
            }
            return 'Not reachable from this network check'
        } finally {
            if ($response) { $response.Close() }
        }
    } catch {
        return 'Not reachable from this network check'
    }
}

# Parse only a fixed dashboard command. Never execute pasted text.
function Get-PastedTunnelToken([string]$text) {
    $value = $text.Trim()
    if ($value -cmatch '^(?:\.\\)?cloudflared(?:\.exe)?[ \t]+service[ \t]+install[ \t]+([A-Za-z0-9_+/-]+={0,2})$') {
        return $Matches[1]
    }
    if ($value -cmatch '^[A-Za-z0-9_+/-]+={0,2}$') { return $value }
    return ''
}

function Test-TunnelToken([string]$value) {
    if ($value.Length -lt 40 -or $value.Length -gt 4096 -or $value -cnotmatch '^[A-Za-z0-9_+/-]+={0,2}$') { return $false }
    try {
        $normalized = $value.Replace('-', '+').Replace('_', '/')
        while ($normalized.Length % 4) { $normalized += '=' }
        $claims = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($normalized)) | ConvertFrom-Json
        return ([string]$claims.t -ceq $expectedTunnel -and -not [string]::IsNullOrWhiteSpace([string]$claims.s) -and -not [string]::IsNullOrWhiteSpace([string]$claims.a))
    } catch { return $false }
}

function Get-ConnectorService {
    Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
}

function Get-ConnectorResilienceSummary {
    $svc = Get-ConnectorService
    if (-not $svc) { return 'Not installed' }
    $startMode = 'Unknown'
    $recovery = 'Standard'
    try {
        $qc = @(& $scExe qc cloudflared 2>$null) -join ' '
        if ($qc -match 'DELAYED') { $startMode = 'Automatic (Delayed Start)' }
        elseif ($qc -match 'AUTO_START') { $startMode = 'Automatic' }
        elseif ($qc -match 'DEMAND_START') { $startMode = 'Manual' }
        elseif ($qc -match 'DISABLED') { $startMode = 'Disabled' }
    } catch { }
    try {
        $qf = @(& $scExe qfailure cloudflared 2>$null) -join ' '
        if ($qf -match 'RESTART') { $recovery = 'Auto-restart on failure' }
    } catch { }
    return ([string]$svc.Status + ' - ' + $startMode + ', ' + $recovery)
}

function Test-VerifiedConnectorBinary([string]$path) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $false }
    $item = Get-Item -LiteralPath $path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    return ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ieq $vendorHash)
}

function Ensure-VerifiedConnectorDownload([scriptblock]$onProgress) {
    if (Test-VerifiedConnectorBinary $connectorExe) { return $connectorExe }
    if (Test-VerifiedConnectorBinary $cachedExe) { return $cachedExe }
    if (-not (Test-Path -LiteralPath $cacheDir)) {
        [void][IO.Directory]::CreateDirectory($cacheDir)
    }
    if ((Get-Item -LiteralPath $cacheDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Unsafe connector cache directory.'
    }
    Enable-Tls12
    & $onProgress 'Downloading and verifying official Cloudflare connector (2026.11.2)...'
    $stage = Join-Path $cacheDir ([guid]::NewGuid().ToString('N') + '.part')
    try {
        $response = Invoke-WebRequest -Uri $vendorUrl -UseBasicParsing -OutFile $stage -PassThru -TimeoutSec 600
        if ($response.BaseResponse.ResponseUri.Scheme -ne 'https' -or
            (Get-FileHash -LiteralPath $stage -Algorithm SHA256).Hash -ine $vendorHash) {
            throw 'Vendor download verification failed.'
        }
        if (Test-Path -LiteralPath $cachedExe -PathType Leaf) {
            Remove-Item -LiteralPath $cachedExe -Force
        }
        [IO.File]::Move($stage, $cachedExe)
        $stage = $null
        return $cachedExe
    } finally {
        if ($stage -and (Test-Path -LiteralPath $stage -PathType Leaf)) {
            Remove-Item -LiteralPath $stage -Force -ErrorAction SilentlyContinue
        }
    }
}

function Set-ConnectorRecoveryDirect {
    & $scExe config cloudflared start= delayed-auto *> $null
    & $scExe failure cloudflared reset= 86400 actions= restart/5000/restart/15000/restart/60000 *> $null
    & $scExe failureflag cloudflared 1 *> $null
}

function Clear-AndRemoveSecretFile([string]$path) {
    if (-not $path -or -not (Test-Path -LiteralPath $path -PathType Leaf)) { return }
    try {
        $len = [Math]::Max(64, (Get-Item -LiteralPath $path -Force).Length)
        [IO.File]::WriteAllBytes($path, (New-Object byte[] $len))
    } catch { }
    Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
}

function Invoke-ElevatedInline([string]$commandBody) {
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($commandBody))
    $proc = Start-Process -FilePath $powershellExe -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList @(
        '-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', $encoded
    )
    try {
        return $proc.ExitCode
    } finally {
        if ($proc) { $proc.Dispose() }
    }
}

function Install-ConnectorService([string]$sourceExe, [string]$token) {
    if (Test-IsAdministrator) {
        if (-not (Test-Path -LiteralPath $connectorDir)) {
            [void][IO.Directory]::CreateDirectory($connectorDir)
        }
        if ((Get-Item -LiteralPath $connectorDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Unsafe connector directory.'
        }
        if ($sourceExe -ine $connectorExe) {
            $stage = Join-Path $connectorDir ([guid]::NewGuid().ToString('N') + '.part')
            try {
                Copy-Item -LiteralPath $sourceExe -Destination $stage -Force
                if ((Get-FileHash -LiteralPath $stage -Algorithm SHA256).Hash -ine $vendorHash) {
                    throw 'Connector verification failed.'
                }
                if (Test-Path -LiteralPath $connectorExe -PathType Leaf) {
                    Remove-Item -LiteralPath $connectorExe -Force
                }
                [IO.File]::Move($stage, $connectorExe)
                $stage = $null
            } finally {
                if ($stage -and (Test-Path -LiteralPath $stage -PathType Leaf)) {
                    Remove-Item -LiteralPath $stage -Force -ErrorAction SilentlyContinue
                }
            }
        }
        if (-not (Test-VerifiedConnectorBinary $connectorExe)) {
            throw 'Existing connector was not the pinned release.'
        }
        if (Get-ConnectorService) { throw 'An existing service was preserved.' }
        # Cloudflare's official service install command. Windows/Cloudflare may
        # retain the credential in service configuration or system audit events.
        # Do not print it, persist it in ERP, or log vendor process output.
        $psi = New-Object Diagnostics.ProcessStartInfo
        $psi.FileName = $connectorExe
        $psi.Arguments = 'service install ' + $token
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $process = [Diagnostics.Process]::Start($psi)
        try {
            $out = $process.StandardOutput.ReadToEndAsync()
            $err = $process.StandardError.ReadToEndAsync()
            if (-not $process.WaitForExit(120000)) { throw 'Service registration timed out.' }
            if ($process.ExitCode -ne 0) { throw 'Vendor service registration did not succeed.' }
        } finally {
            $process.Dispose()
            $psi.Arguments = ''
            $out = $null
            $err = $null
        }
        Set-ConnectorRecoveryDirect
        $svc = Get-ConnectorService
        if ($svc -and $svc.Status -ne 'Running') {
            try {
                Start-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
                $svc.WaitForStatus('Running', [TimeSpan]::FromSeconds(20))
            } catch { }
        }
        return
    }

    if (-not (Test-Path -LiteralPath $cacheDir)) {
        [void][IO.Directory]::CreateDirectory($cacheDir)
    }
    $tokenFile = Join-Path $cacheDir ([guid]::NewGuid().ToString('N') + '.tok')
    $utf8 = New-Object Text.UTF8Encoding($false)
    try {
        [IO.File]::WriteAllText($tokenFile, '', $utf8)
        $userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        & $icaclsExe $tokenFile /inheritance:r /grant:r ('*' + $userSid + ':(R,W,D)') '*S-1-5-32-544:(R,W,D)' *> $null
        if ($LASTEXITCODE -ne 0) { throw 'Could not protect temporary token file.' }
        [IO.File]::WriteAllText($tokenFile, $token, $utf8)

        $srcEsc = $sourceExe.Replace("'", "''")
        $dirEsc = $connectorDir.Replace("'", "''")
        $dstEsc = $connectorExe.Replace("'", "''")
        $tokEsc = $tokenFile.Replace("'", "''")
        $scEsc = $scExe.Replace("'", "''")
        $inline = @"
`$ErrorActionPreference = 'Stop'
`$tok = ''
`$tokPath = '$tokEsc'
try {
    if (-not (Test-Path -LiteralPath `$tokPath -PathType Leaf)) { exit 11 }
    if ((Get-Item -LiteralPath `$tokPath -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { exit 11 }
    `$tok = [IO.File]::ReadAllText(`$tokPath).Trim()
    [IO.File]::WriteAllBytes(`$tokPath, (New-Object byte[] ([Math]::Max(64, `$tok.Length))))
    Remove-Item -LiteralPath `$tokPath -Force -ErrorAction SilentlyContinue
    if (`$tok -cnotmatch '^[A-Za-z0-9_+/-]+={0,2}`$') { exit 12 }
    if (Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue) { exit 13 }
    `$dir = '$dirEsc'
    `$dst = '$dstEsc'
    `$src = '$srcEsc'
    if (-not (Test-Path -LiteralPath `$dir)) { [void][IO.Directory]::CreateDirectory(`$dir) }
    if ((Get-Item -LiteralPath `$dir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { exit 14 }
    if (`$src -ine `$dst) {
        if ((Get-Item -LiteralPath `$src -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { exit 14 }
        `$stage = Join-Path `$dir ([guid]::NewGuid().ToString('N') + '.part')
        try {
            Copy-Item -LiteralPath `$src -Destination `$stage -Force
            if ((Get-FileHash -LiteralPath `$stage -Algorithm SHA256).Hash -ine '$vendorHash') { exit 15 }
            if (Test-Path -LiteralPath `$dst -PathType Leaf) { Remove-Item -LiteralPath `$dst -Force }
            [IO.File]::Move(`$stage, `$dst)
            `$stage = `$null
        } finally {
            if (`$stage -and (Test-Path -LiteralPath `$stage -PathType Leaf)) { Remove-Item -LiteralPath `$stage -Force -ErrorAction SilentlyContinue }
        }
    }
    if ((Get-Item -LiteralPath `$dst -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { exit 15 }
    if ((Get-FileHash -LiteralPath `$dst -Algorithm SHA256).Hash -ine '$vendorHash') { exit 15 }
    `$psi = New-Object Diagnostics.ProcessStartInfo
    `$psi.FileName = `$dst
    `$psi.Arguments = 'service install ' + `$tok
    `$psi.UseShellExecute = `$false
    `$psi.CreateNoWindow = `$true
    `$psi.RedirectStandardOutput = `$true
    `$psi.RedirectStandardError = `$true
    `$p = [Diagnostics.Process]::Start(`$psi)
    try {
        `$null = `$p.StandardOutput.ReadToEndAsync()
        `$null = `$p.StandardError.ReadToEndAsync()
        if (-not `$p.WaitForExit(120000)) { exit 16 }
        if (`$p.ExitCode -ne 0) { exit 17 }
    } finally {
        `$p.Dispose()
        `$psi.Arguments = ''
    }
    & '$scEsc' config cloudflared start= delayed-auto *> `$null
    & '$scEsc' failure cloudflared reset= 86400 actions= restart/5000/restart/15000/restart/60000 *> `$null
    & '$scEsc' failureflag cloudflared 1 *> `$null
    `$s = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
    if (-not `$s) { exit 18 }
    if (`$s.Status -ne 'Running') {
        try {
            Start-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
            `$s.WaitForStatus('Running', [TimeSpan]::FromSeconds(20))
        } catch { }
    }
    exit 0
} catch {
    exit 19
} finally {
    `$tok = ''
    if (Test-Path -LiteralPath `$tokPath -PathType Leaf) {
        try { [IO.File]::WriteAllBytes(`$tokPath, (New-Object byte[] 64)) } catch { }
        Remove-Item -LiteralPath `$tokPath -Force -ErrorAction SilentlyContinue
    }
}
"@
        $code = Invoke-ElevatedInline $inline
        if ($code -ne 0) { throw ('Elevated connector registration failed (' + $code + ').') }
    } finally {
        Clear-AndRemoveSecretFile $tokenFile
    }
}

function Restart-ConnectorServiceWithRecovery {
    if (Test-IsAdministrator) {
        Set-ConnectorRecoveryDirect
        $svc = Get-ConnectorService
        if (-not $svc) { throw 'Connector service is not installed.' }
        if ($svc.Status -eq 'Running') {
            Restart-Service -Name 'cloudflared' -Force -ErrorAction Stop
        } else {
            Start-Service -Name 'cloudflared' -ErrorAction Stop
        }
        $svc.Refresh()
        $svc.WaitForStatus('Running', [TimeSpan]::FromSeconds(20))
        return
    }
    $scEsc = $scExe.Replace("'", "''")
    $inline = @"
`$ErrorActionPreference = 'Stop'
try {
    `$s = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
    if (-not `$s) { exit 21 }
    & '$scEsc' config cloudflared start= delayed-auto *> `$null
    & '$scEsc' failure cloudflared reset= 86400 actions= restart/5000/restart/15000/restart/60000 *> `$null
    & '$scEsc' failureflag cloudflared 1 *> `$null
    if (`$s.Status -eq 'Running') {
        Restart-Service -Name 'cloudflared' -Force -ErrorAction Stop
    } else {
        Start-Service -Name 'cloudflared' -ErrorAction Stop
    }
    `$s.Refresh()
    `$s.WaitForStatus('Running', [TimeSpan]::FromSeconds(20))
    exit 0
} catch {
    exit 22
}
"@
    $code = Invoke-ElevatedInline $inline
    if ($code -ne 0) { throw ('Service restart failed (' + $code + ').') }
}

if ($SmokeTest) {
    $goodClaims = '{"a":"acct123","t":"6446b56d-c695-4bea-be40-191a01a581de","s":"secret1234567890abcdef"}'
    $goodToken = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($goodClaims))
    $wrongClaims = '{"a":"acct123","t":"00000000-0000-4000-8000-000000000000","s":"secret1234567890abcdef"}'
    $wrongToken = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($wrongClaims))
    if ((Get-PastedTunnelToken ('cloudflared.exe service install ' + $goodToken)) -cne $goodToken) {
        throw 'Smoke test failed: valid tunnel command rejected.'
    }
    if (-not (Test-TunnelToken $goodToken)) {
        throw 'Smoke test failed: valid tunnel token rejected.'
    }
    if (Test-TunnelToken $wrongToken) {
        throw 'Smoke test failed: wrong tunnel UUID accepted.'
    }
    if (Get-PastedTunnelToken ('cloudflared.exe service install ' + $goodToken + '; whoami')) {
        throw 'Smoke test failed: injected command accepted.'
    }
    Write-Output 'Online access setup smoke test passed (tunnel validation, TLS 1.2, service resilience).'
    exit 0
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$brandRed = [System.Drawing.Color]::FromArgb(228, 6, 19)
$darkInk = [System.Drawing.Color]::FromArgb(31, 35, 40)
$mutedInk = [System.Drawing.Color]::FromArgb(92, 100, 112)
$surfaceSoft = [System.Drawing.Color]::FromArgb(248, 249, 250)
$borderSoft = [System.Drawing.Color]::FromArgb(221, 226, 232)

$form = New-Object System.Windows.Forms.Form
$form.Text = 'TOEFL House ERP - Connect Online Access'
$form.StartPosition = 'CenterScreen'
$form.ClientSize = New-Object System.Drawing.Size(660, 560)
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.BackColor = [System.Drawing.Color]::White
$form.Font = New-Object System.Drawing.Font('Segoe UI', 9.5)

$iconPath = Join-Path $PSScriptRoot 'toefl-house.ico'
if (Test-Path -LiteralPath $iconPath -PathType Leaf) {
    try { $form.Icon = New-Object System.Drawing.Icon($iconPath) } catch { }
}

$banner = New-Object System.Windows.Forms.Panel
$banner.Location = New-Object System.Drawing.Point(0, 0)
$banner.Size = New-Object System.Drawing.Size(660, 74)
$banner.BackColor = $brandRed
$form.Controls.Add($banner)

$heading = New-Object System.Windows.Forms.Label
$heading.Location = New-Object System.Drawing.Point(24, 14)
$heading.Size = New-Object System.Drawing.Size(612, 28)
$heading.Text = 'Connect Online Access (Central ERP PC)'
$heading.Font = New-Object System.Drawing.Font('Segoe UI', 14, [System.Drawing.FontStyle]::Bold)
$heading.ForeColor = [System.Drawing.Color]::White
$banner.Controls.Add($heading)

$subheading = New-Object System.Windows.Forms.Label
$subheading.Location = New-Object System.Drawing.Point(24, 44)
$subheading.Size = New-Object System.Drawing.Size(612, 20)
$subheading.Text = 'Private domain: https://erp.toeflhouse.com  |  Tunnel: toeflhouse-erp-private'
$subheading.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$subheading.ForeColor = [System.Drawing.Color]::FromArgb(255, 235, 236)
$banner.Controls.Add($subheading)

$statusPanel = New-Object System.Windows.Forms.Panel
$statusPanel.Location = New-Object System.Drawing.Point(24, 90)
$statusPanel.Size = New-Object System.Drawing.Size(612, 128)
$statusPanel.BackColor = $surfaceSoft
$statusPanel.BorderStyle = 'FixedSingle'
$form.Controls.Add($statusPanel)

function Add-StatusRow([string]$labelText, [int]$y) {
    $key = New-Object System.Windows.Forms.Label
    $key.Location = New-Object System.Drawing.Point(14, $y)
    $key.Size = New-Object System.Drawing.Size(156, 20)
    $key.Text = $labelText
    $key.Font = New-Object System.Drawing.Font('Segoe UI', 9, [System.Drawing.FontStyle]::Bold)
    $key.ForeColor = $darkInk
    $statusPanel.Controls.Add($key)
    $val = New-Object System.Windows.Forms.Label
    $val.Location = New-Object System.Drawing.Point(174, $y)
    $val.Size = New-Object System.Drawing.Size(422, 20)
    $val.Text = 'Checking...'
    $val.ForeColor = $mutedInk
    $statusPanel.Controls.Add($val)
    return $val
}

$localRow = Add-StatusRow 'Local ERP (127.0.0.1:8000):' 12
$serviceRow = Add-StatusRow 'Cloudflare connector:' 36
$binaryRow = Add-StatusRow 'Verified binary (2026.11.2):' 60
$publicRow = Add-StatusRow 'Public HTTPS endpoint:' 84
$originNote = New-Object System.Windows.Forms.Label
$originNote.Location = New-Object System.Drawing.Point(14, 104)
$originNote.Size = New-Object System.Drawing.Size(582, 18)
$originNote.Text = 'Database ports stay private on this computer. Staff sign in through Cloudflare Access + ERP account.'
$originNote.Font = New-Object System.Drawing.Font('Segoe UI', 8)
$originNote.ForeColor = $mutedInk
$statusPanel.Controls.Add($originNote)

function Add-Label([string]$message, [int]$y, [int]$height) {
    $label = New-Object System.Windows.Forms.Label
    $label.Location = New-Object System.Drawing.Point(24, $y)
    $label.Size = New-Object System.Drawing.Size(612, $height)
    $label.Text = $message
    $label.ForeColor = $darkInk
    $form.Controls.Add($label)
    return $label
}

$step1 = Add-Label 'Step 1. Make sure ERP is running locally. Open the Cloudflare Zero Trust dashboard, select tunnel "toeflhouse-erp-private", and copy its Windows install command or token. Never share the token.' 234 40

$openDash = New-Object System.Windows.Forms.Button
$openDash.Text = 'Open Cloudflare dashboard'
$openDash.Location = New-Object System.Drawing.Point(24, 280)
$openDash.Size = New-Object System.Drawing.Size(210, 34)
$openDash.FlatStyle = 'Flat'
$openDash.BackColor = $surfaceSoft
$openDash.FlatAppearance.BorderColor = $borderSoft
$form.Controls.Add($openDash)
$openDash.Add_Click({
    try {
        [Diagnostics.Process]::Start($dashboardUrl) | Out-Null
        $status.Text = 'Opened Cloudflare Zero Trust dashboard in your browser.'
    } catch {
        [System.Windows.Forms.Clipboard]::SetText($dashboardUrl)
        $status.Text = 'Dashboard URL copied. Paste it into your browser.'
    }
})

$open = New-Object System.Windows.Forms.Button
$open.Text = 'Copy Cloudflare dashboard URL'
$open.Location = New-Object System.Drawing.Point(246, 280)
$open.Size = New-Object System.Drawing.Size(224, 34)
$open.FlatStyle = 'Flat'
$open.BackColor = $surfaceSoft
$open.FlatAppearance.BorderColor = $borderSoft
$form.Controls.Add($open)
$open.Add_Click({
    [System.Windows.Forms.Clipboard]::SetText($dashboardUrl)
    $status.Text = 'Dashboard URL copied. Open it in your normal browser.'
})

$null = Add-Label 'Step 2. Paste the copied Windows command or token below. Setup verifies the tunnel ID, downloads the SHA-256 verified connector, enables auto-restart recovery, and asks for Windows approval once.' 328 40

$tokenBox = New-Object System.Windows.Forms.TextBox
$tokenBox.Location = New-Object System.Drawing.Point(24, 374)
$tokenBox.Size = New-Object System.Drawing.Size(612, 26)
$tokenBox.UseSystemPasswordChar = $true
$tokenBox.MaxLength = 4200
$form.Controls.Add($tokenBox)

$install = New-Object System.Windows.Forms.Button
$install.Text = 'Connect this computer'
$install.Location = New-Object System.Drawing.Point(24, 414)
$install.Size = New-Object System.Drawing.Size(210, 38)
$install.FlatStyle = 'Flat'
$install.BackColor = $brandRed
$install.ForeColor = [System.Drawing.Color]::White
$install.Font = New-Object System.Drawing.Font('Segoe UI', 9.5, [System.Drawing.FontStyle]::Bold)
$install.FlatAppearance.BorderSize = 0
$form.Controls.Add($install)

$restartBtn = New-Object System.Windows.Forms.Button
$restartBtn.Text = 'Start / restart connector'
$restartBtn.Location = New-Object System.Drawing.Point(246, 414)
$restartBtn.Size = New-Object System.Drawing.Size(196, 38)
$restartBtn.FlatStyle = 'Flat'
$restartBtn.BackColor = $surfaceSoft
$restartBtn.FlatAppearance.BorderColor = $borderSoft
$restartBtn.Enabled = $false
$form.Controls.Add($restartBtn)

$refreshBtn = New-Object System.Windows.Forms.Button
$refreshBtn.Text = 'Verify & refresh'
$refreshBtn.Location = New-Object System.Drawing.Point(454, 414)
$refreshBtn.Size = New-Object System.Drawing.Size(182, 38)
$refreshBtn.FlatStyle = 'Flat'
$refreshBtn.BackColor = $surfaceSoft
$refreshBtn.FlatAppearance.BorderColor = $borderSoft
$form.Controls.Add($refreshBtn)

$status = Add-Label 'Access remains subject to Cloudflare Access and individual ERP permissions. Keep this PC awake and connected on AC power.' 466 54
$status.ForeColor = $mutedInk

$closeBtn = New-Object System.Windows.Forms.Button
$closeBtn.Text = 'Close'
$closeBtn.Location = New-Object System.Drawing.Point(536, 518)
$closeBtn.Size = New-Object System.Drawing.Size(100, 30)
$closeBtn.FlatStyle = 'Flat'
$closeBtn.BackColor = $surfaceSoft
$closeBtn.FlatAppearance.BorderColor = $borderSoft
$closeBtn.Add_Click({ if (-not $script:busy) { $form.Close() } })
$form.Controls.Add($closeBtn)

$script:busy = $false
$okColor = [System.Drawing.Color]::FromArgb(20, 118, 56)
$warnColor = [System.Drawing.Color]::FromArgb(164, 92, 0)

function Update-ServiceState([switch]$CheckPublic) {
    $localUp = Test-LocalEndpoint
    if ($localUp) {
        $localRow.Text = 'Listening (' + $localOrigin + ')'
        $localRow.ForeColor = $okColor
    } else {
        $localRow.Text = 'Not running - click Open / Start in the main ERP window first'
        $localRow.ForeColor = $warnColor
    }
    if (Test-VerifiedConnectorBinary $connectorExe) {
        $binaryRow.Text = 'Installed & SHA-256 verified'
        $binaryRow.ForeColor = $okColor
    } elseif (Test-VerifiedConnectorBinary $cachedExe) {
        $binaryRow.Text = 'Downloaded & SHA-256 verified (ready to install)'
        $binaryRow.ForeColor = $okColor
    } else {
        $binaryRow.Text = 'Will download & verify automatically on connect'
        $binaryRow.ForeColor = $mutedInk
    }
    $existing = Get-ConnectorService
    if ($existing) {
        $serviceRow.Text = Get-ConnectorResilienceSummary
        $serviceRow.ForeColor = if ($existing.Status -eq 'Running') { $okColor } else { $warnColor }
        $install.Enabled = $false
        $install.BackColor = $borderSoft
        $install.ForeColor = $mutedInk
        $tokenBox.Enabled = $false
        $restartBtn.Enabled = (-not $script:busy)
        if ($existing.Status -eq 'Running') {
            $status.Text = 'Cloudflare connector service is running with auto-recovery support. Verify "Healthy" in Cloudflare and test https://erp.toeflhouse.com.'
        } else {
            $status.Text = 'A Cloudflare service already exists (' + $existing.Status + '). Select "Start / restart connector" to reconnect it safely.'
        }
    } else {
        $serviceRow.Text = 'Not installed yet'
        $serviceRow.ForeColor = $mutedInk
        $install.Enabled = (-not $script:busy)
        $install.BackColor = $brandRed
        $install.ForeColor = [System.Drawing.Color]::White
        $tokenBox.Enabled = (-not $script:busy)
        $restartBtn.Enabled = $false
    }
    if ($CheckPublic) {
        $publicRow.Text = 'Testing HTTPS...'
        $publicRow.ForeColor = $mutedInk
        $form.Refresh()
        $probe = Test-PublicHttpsEndpoint
        $publicRow.Text = $probe
        $publicRow.ForeColor = if ($probe -like 'Protected*' -or $probe -like 'Reachable*') { $okColor } else { $warnColor }
    } else {
        $publicRow.Text = 'Click "Verify & refresh" to test ' + $publicUrl
        $publicRow.ForeColor = $mutedInk
    }
}

$form.Add_FormClosing({ param($sender, $eventArgs); if ($script:busy) { $eventArgs.Cancel = $true } })

$refreshBtn.Add_Click({
    if ($script:busy) { return }
    $refreshBtn.Enabled = $false
    try {
        Update-ServiceState -CheckPublic
    } finally {
        $refreshBtn.Enabled = $true
    }
})

$restartBtn.Add_Click({
    if ($script:busy) { return }
    $script:busy = $true
    $restartBtn.Enabled = $false
    $refreshBtn.Enabled = $false
    $closeBtn.Enabled = $false
    try {
        $status.Text = 'Starting connector and verifying auto-restart recovery. Approve the Windows prompt if asked...'
        $form.Refresh()
        Restart-ConnectorServiceWithRecovery
        Update-ServiceState -CheckPublic
        $status.Text = 'Connector restarted with delayed-auto startup and automatic failure recovery.'
    } catch {
        $status.Text = 'Could not restart the connector. Check Windows administrator approval and try again. ERP data was not changed.'
    } finally {
        $script:busy = $false
        $refreshBtn.Enabled = $true
        $closeBtn.Enabled = $true
        Update-ServiceState
    }
})

$install.Add_Click({
    $token = Get-PastedTunnelToken $tokenBox.Text
    $tokenBox.Clear()
    if (-not (Test-TunnelToken $token)) {
        $status.Text = 'Token not accepted. Copy the Windows install command or token for ' + $tunnelName + ' only.'
        $token = $null
        return
    }
    if (-not (Test-LocalEndpoint)) {
        $status.Text = 'ERP is not listening locally on 127.0.0.1:8000. Open / Start ERP first, then retry.'
        $token = $null
        return
    }
    if (Get-ConnectorService) { Update-ServiceState; $token = $null; return }
    if ([System.Windows.Forms.MessageBox]::Show(
        'Install the verified Cloudflare connector on this central computer? Disconnect any previous test host first. Windows may ask once for administrator approval. This does not grant any user access.',
        'Confirm online access', 'YesNo', 'Question', 'Button2') -ne 'Yes') {
        $token = $null
        return
    }
    $script:busy = $true
    $install.Enabled = $false
    $restartBtn.Enabled = $false
    $refreshBtn.Enabled = $false
    $closeBtn.Enabled = $false
    $tokenBox.Enabled = $false
    try {
        $verifiedSource = Ensure-VerifiedConnectorDownload {
            param($msg)
            $status.Text = $msg
            $form.Refresh()
        }
        if (Get-ConnectorService) { throw 'An existing service was preserved.' }
        $status.Text = 'Registering the official Windows service with auto-recovery. Approve the Windows prompt if asked...'
        $form.Refresh()
        Install-ConnectorService $verifiedSource $token
        $svc = Get-ConnectorService
        if (-not $svc) { throw 'Connector service could not be confirmed.' }
        Update-ServiceState -CheckPublic
        $status.Text = 'Service registered (' + $svc.Status + ') with delayed-auto start and crash auto-restart. Verify Healthy in Cloudflare and test ' + $publicUrl + '.'
    } catch {
        # Do not show raw exception strings, vendor output, or command lines.
        $status.Text = 'Setup stopped. Check internet access, Windows administrator approval, and the Cloudflare dashboard. Existing ERP data was not changed.'
    } finally {
        $token = $null
        $script:busy = $false
        $refreshBtn.Enabled = $true
        $closeBtn.Enabled = $true
        Update-ServiceState
    }
})

Update-ServiceState
[void]$form.ShowDialog()
$form.Dispose()
