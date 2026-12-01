#Requires -Version 5.1
# Only the authorized central PC operator runs this tool. No token is shipped.
# Existing services, firewall, databases and Cloudflare policies are never modified.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    [System.Windows.Forms.MessageBox]::Show('Administrator approval is required on the central computer.', 'TOEFL House ERP') | Out-Null
    exit 1
}
$expectedTunnel = '6446b56d-c695-4bea-be40-191a01a581de'
$vendorUrl = 'https://github.com/cloudflare/cloudflared/releases/download/2026.11.2/cloudflared-windows-amd64.exe'
$vendorHash = '555b46c85582461d189cac30d14ad05480d612613801be9f110b8ce08c5b2113'
$connectorDir = Join-Path $env:ProgramFiles 'TOEFL House ERP Connector'
$connectorExe = Join-Path $connectorDir 'cloudflared.exe'
function Test-LocalEndpoint {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', 8000)
        return ($task.Wait(2500) -and $client.Connected)
    } catch { return $false } finally { $client.Dispose() }
}
# Parse only a fixed dashboard command. Never execute pasted text.
function Get-PastedTunnelToken([string]$text) {
    $value = $text.Trim()
    if ($value -cmatch '^(?:\.\\)?cloudflared(?:\.exe)?[ \t]+service[ \t]+install[ \t]+([A-Za-z0-9_+/-]+={0,2})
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
$form = New-Object System.Windows.Forms.Form
$form.Text = 'TOEFL House ERP - online access'
$form.StartPosition = 'CenterScreen'
$form.ClientSize = New-Object System.Drawing.Size(600, 370)
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
function Add-Label([string]$message, [int]$y, [int]$height) {
    $label = New-Object System.Windows.Forms.Label
    $label.Location = New-Object System.Drawing.Point(24, $y)
    $label.Size = New-Object System.Drawing.Size(552, $height)
    $label.Text = $message
    $form.Controls.Add($label)
    return $label
}
$heading = Add-Label 'Connect the ONE central ERP computer' 18 32
$heading.Font = New-Object System.Drawing.Font('Segoe UI', 15, [System.Drawing.FontStyle]::Bold)
$heading.ForeColor = [System.Drawing.Color]::FromArgb(228, 6, 19)
$null = Add-Label '1. Start ERP locally. Open Cloudflare, select toeflhouse-erp-private and copy the Windows install command. Never share it.' 60 65
$open = New-Object System.Windows.Forms.Button
$open.Text = 'Copy Cloudflare dashboard URL'
$open.Location = New-Object System.Drawing.Point(24, 126)
$open.Size = New-Object System.Drawing.Size(250, 34)
$form.Controls.Add($open)
$open.Add_Click({ [System.Windows.Forms.Clipboard]::SetText('https://one.dash.cloudflare.com/'); $status.Text = 'Dashboard URL copied. Open it in your normal browser.' })
$null = Add-Label '2. Paste the copied command or token. Setup safely extracts the token and installs the verified connector.' 173 42
$tokenBox = New-Object System.Windows.Forms.TextBox
$tokenBox.Location = New-Object System.Drawing.Point(24, 218)
$tokenBox.Size = New-Object System.Drawing.Size(552, 26)
$tokenBox.UseSystemPasswordChar = $true
$tokenBox.MaxLength = 4200
$form.Controls.Add($tokenBox)
$install = New-Object System.Windows.Forms.Button
$install.Text = 'Connect this computer'
$install.Location = New-Object System.Drawing.Point(24, 255)
$install.Size = New-Object System.Drawing.Size(250, 38)
$form.Controls.Add($install)
$status = Add-Label 'Access remains subject to Cloudflare and ERP permissions. The computer must stay awake and connected.' 304 58
$script:busy = $false
function Update-ServiceState {
    $existing = Get-ConnectorService
    if ($existing) {
        $install.Enabled = $false
        $tokenBox.Enabled = $false
        $status.Text = 'A Cloudflare service already exists (' + $existing.Status + '). It was not changed. Verify the correct tunnel in the dashboard before use.'
    }
}
$form.Add_FormClosing({ param($sender,$eventArgs); if ($script:busy) { $eventArgs.Cancel = $true } })
$install.Add_Click({
    $token = Get-PastedTunnelToken $tokenBox.Text
    $tokenBox.Clear()
    if (-not (Test-TunnelToken $token)) {
        $status.Text = 'Token not accepted. Copy the token for toeflhouse-erp-private only.'
        $token = $null
        return
    }
    if (-not (Test-LocalEndpoint)) {
        $status.Text = 'ERP is not listening locally. Open / Start ERP first, then retry.'
        $token = $null
        return
    }
    if (Get-ConnectorService) { Update-ServiceState; $token = $null; return }
    if ([System.Windows.Forms.MessageBox]::Show('Install the verified Cloudflare connector on this central computer? Disconnect any previous test host first. This does not grant any user access.', 'Confirm online access', 'YesNo', 'Question', 'Button2') -ne 'Yes') { $token = $null; return }
    $script:busy = $true
    $install.Enabled = $false
    $tokenBox.Enabled = $false
    $stage = $null
    try {
        $status.Text = 'Downloading and checking Cloudflare connector...'
        $form.Refresh()
        if (-not (Test-Path -LiteralPath $connectorDir)) {
            [void][IO.Directory]::CreateDirectory($connectorDir)
        }
        if ((Get-Item -LiteralPath $connectorDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unsafe connector directory.' }
        if (-not (Test-Path -LiteralPath $connectorExe)) {
            $stage = Join-Path $connectorDir ([guid]::NewGuid().ToString('N') + '.part')
            $response = Invoke-WebRequest -Uri $vendorUrl -UseBasicParsing -OutFile $stage -PassThru -TimeoutSec 600
            if ($response.BaseResponse.ResponseUri.Scheme -ne 'https' -or (Get-FileHash -LiteralPath $stage -Algorithm SHA256).Hash -ine $vendorHash) { throw 'Vendor download verification failed.' }
            [IO.File]::Move($stage, $connectorExe)
        }
        if ((Get-Item -LiteralPath $connectorExe -Force).Attributes -band [IO.FileAttributes]::ReparsePoint -or (Get-FileHash -LiteralPath $connectorExe -Algorithm SHA256).Hash -ine $vendorHash) { throw 'Existing connector was not the pinned release.' }
        if (Get-ConnectorService) { throw 'An existing service was preserved.' }
        $status.Text = 'Registering the official Windows service...'
        $form.Refresh()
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
            if (-not $process.WaitForExit(120000)) { throw 'Service registration did not finish. Check the dashboard before retrying.' }
            if ($process.ExitCode -ne 0) { throw 'Vendor service registration did not succeed.' }
        } finally { $process.Dispose(); $psi.Arguments = ''; $out = $null; $err = $null }
        $svc = Get-ConnectorService
        if (-not $svc) { throw 'Connector service could not be confirmed.' }
        $status.Text = 'Service registered (' + $svc.Status + '). Verify Healthy in Cloudflare and test permitted and denied users. No access has been granted by this tool.'
    } catch {
        # Do not show raw exception strings, vendor output, or command lines.
        $status.Text = 'Setup stopped. Check internet, administrator approval and the Cloudflare dashboard. Existing ERP data was not changed.'
    } finally {
        $token = $null
        if ($stage -and (Test-Path -LiteralPath $stage -PathType Leaf)) { Remove-Item -LiteralPath $stage -Force -ErrorAction SilentlyContinue }
        $script:busy = $false
        $install.Enabled = $true
        $tokenBox.Enabled = $true
        if (Get-ConnectorService) { $install.Enabled = $false; $tokenBox.Enabled = $false }
    }
})
Update-ServiceState
[void]$form.ShowDialog()
) {
        return $Matches[1]
    }
    if ($value -cmatch '^[A-Za-z0-9_+/-]+={0,2}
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
$form = New-Object System.Windows.Forms.Form
$form.Text = 'TOEFL House ERP - online access'
$form.StartPosition = 'CenterScreen'
$form.ClientSize = New-Object System.Drawing.Size(600, 370)
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
function Add-Label([string]$message, [int]$y, [int]$height) {
    $label = New-Object System.Windows.Forms.Label
    $label.Location = New-Object System.Drawing.Point(24, $y)
    $label.Size = New-Object System.Drawing.Size(552, $height)
    $label.Text = $message
    $form.Controls.Add($label)
    return $label
}
$heading = Add-Label 'Connect the ONE central ERP computer' 18 32
$heading.Font = New-Object System.Drawing.Font('Segoe UI', 15, [System.Drawing.FontStyle]::Bold)
$heading.ForeColor = [System.Drawing.Color]::FromArgb(228, 6, 19)
$null = Add-Label '1. Start ERP locally. Open Cloudflare, select toeflhouse-erp-private and copy the Windows install command. Never share it.' 60 65
$open = New-Object System.Windows.Forms.Button
$open.Text = 'Copy Cloudflare dashboard URL'
$open.Location = New-Object System.Drawing.Point(24, 126)
$open.Size = New-Object System.Drawing.Size(250, 34)
$form.Controls.Add($open)
$open.Add_Click({ [System.Windows.Forms.Clipboard]::SetText('https://one.dash.cloudflare.com/'); $status.Text = 'Dashboard URL copied. Open it in your normal browser.' })
$null = Add-Label '2. Paste the copied command or token. Setup safely extracts the token and installs the verified connector.' 173 42
$tokenBox = New-Object System.Windows.Forms.TextBox
$tokenBox.Location = New-Object System.Drawing.Point(24, 218)
$tokenBox.Size = New-Object System.Drawing.Size(552, 26)
$tokenBox.UseSystemPasswordChar = $true
$tokenBox.MaxLength = 4096
$form.Controls.Add($tokenBox)
$install = New-Object System.Windows.Forms.Button
$install.Text = 'Connect this computer'
$install.Location = New-Object System.Drawing.Point(24, 255)
$install.Size = New-Object System.Drawing.Size(250, 38)
$form.Controls.Add($install)
$status = Add-Label 'Access remains subject to Cloudflare and ERP permissions. The computer must stay awake and connected.' 304 58
$script:busy = $false
function Update-ServiceState {
    $existing = Get-ConnectorService
    if ($existing) {
        $install.Enabled = $false
        $tokenBox.Enabled = $false
        $status.Text = 'A Cloudflare service already exists (' + $existing.Status + '). It was not changed. Verify the correct tunnel in the dashboard before use.'
    }
}
$form.Add_FormClosing({ param($sender,$eventArgs); if ($script:busy) { $eventArgs.Cancel = $true } })
$install.Add_Click({
    $token = $tokenBox.Text.Trim()
    $tokenBox.Clear()
    if (-not (Test-TunnelToken $token)) {
        $status.Text = 'Token not accepted. Copy the token for toeflhouse-erp-private only.'
        $token = $null
        return
    }
    if (-not (Test-LocalEndpoint)) {
        $status.Text = 'ERP is not listening locally. Open / Start ERP first, then retry.'
        $token = $null
        return
    }
    if (Get-ConnectorService) { Update-ServiceState; $token = $null; return }
    if ([System.Windows.Forms.MessageBox]::Show('Install the verified Cloudflare connector on this central computer? Disconnect any previous test host first. This does not grant any user access.', 'Confirm online access', 'YesNo', 'Question', 'Button2') -ne 'Yes') { $token = $null; return }
    $script:busy = $true
    $install.Enabled = $false
    $tokenBox.Enabled = $false
    $stage = $null
    try {
        $status.Text = 'Downloading and checking Cloudflare connector...'
        $form.Refresh()
        if (-not (Test-Path -LiteralPath $connectorDir)) {
            [void][IO.Directory]::CreateDirectory($connectorDir)
        }
        if ((Get-Item -LiteralPath $connectorDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unsafe connector directory.' }
        if (-not (Test-Path -LiteralPath $connectorExe)) {
            $stage = Join-Path $connectorDir ([guid]::NewGuid().ToString('N') + '.part')
            $response = Invoke-WebRequest -Uri $vendorUrl -UseBasicParsing -OutFile $stage -PassThru -TimeoutSec 600
            if ($response.BaseResponse.ResponseUri.Scheme -ne 'https' -or (Get-FileHash -LiteralPath $stage -Algorithm SHA256).Hash -ine $vendorHash) { throw 'Vendor download verification failed.' }
            [IO.File]::Move($stage, $connectorExe)
        }
        if ((Get-Item -LiteralPath $connectorExe -Force).Attributes -band [IO.FileAttributes]::ReparsePoint -or (Get-FileHash -LiteralPath $connectorExe -Algorithm SHA256).Hash -ine $vendorHash) { throw 'Existing connector was not the pinned release.' }
        if (Get-ConnectorService) { throw 'An existing service was preserved.' }
        $status.Text = 'Registering the official Windows service...'
        $form.Refresh()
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
            if (-not $process.WaitForExit(120000)) { throw 'Service registration did not finish. Check the dashboard before retrying.' }
            if ($process.ExitCode -ne 0) { throw 'Vendor service registration did not succeed.' }
        } finally { $process.Dispose(); $psi.Arguments = ''; $out = $null; $err = $null }
        $svc = Get-ConnectorService
        if (-not $svc) { throw 'Connector service could not be confirmed.' }
        $status.Text = 'Service registered (' + $svc.Status + '). Verify Healthy in Cloudflare and test permitted and denied users. No access has been granted by this tool.'
    } catch {
        # Do not show raw exception strings, vendor output, or command lines.
        $status.Text = 'Setup stopped. Check internet, administrator approval and the Cloudflare dashboard. Existing ERP data was not changed.'
    } finally {
        $token = $null
        if ($stage -and (Test-Path -LiteralPath $stage -PathType Leaf)) { Remove-Item -LiteralPath $stage -Force -ErrorAction SilentlyContinue }
        $script:busy = $false
        $install.Enabled = $true
        $tokenBox.Enabled = $true
        if (Get-ConnectorService) { $install.Enabled = $false; $tokenBox.Enabled = $false }
    }
})
Update-ServiceState
[void]$form.ShowDialog()
) { return $value }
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
$form = New-Object System.Windows.Forms.Form
$form.Text = 'TOEFL House ERP - online access'
$form.StartPosition = 'CenterScreen'
$form.ClientSize = New-Object System.Drawing.Size(600, 370)
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
function Add-Label([string]$message, [int]$y, [int]$height) {
    $label = New-Object System.Windows.Forms.Label
    $label.Location = New-Object System.Drawing.Point(24, $y)
    $label.Size = New-Object System.Drawing.Size(552, $height)
    $label.Text = $message
    $form.Controls.Add($label)
    return $label
}
$heading = Add-Label 'Connect the ONE central ERP computer' 18 32
$heading.Font = New-Object System.Drawing.Font('Segoe UI', 15, [System.Drawing.FontStyle]::Bold)
$heading.ForeColor = [System.Drawing.Color]::FromArgb(228, 6, 19)
$null = Add-Label '1. Start ERP locally. Open Cloudflare, select toeflhouse-erp-private and copy the Windows install command. Never share it.' 60 65
$open = New-Object System.Windows.Forms.Button
$open.Text = 'Copy Cloudflare dashboard URL'
$open.Location = New-Object System.Drawing.Point(24, 126)
$open.Size = New-Object System.Drawing.Size(250, 34)
$form.Controls.Add($open)
$open.Add_Click({ [System.Windows.Forms.Clipboard]::SetText('https://one.dash.cloudflare.com/'); $status.Text = 'Dashboard URL copied. Open it in your normal browser.' })
$null = Add-Label '2. Paste the copied command or token. Setup safely extracts the token and installs the verified connector.' 173 42
$tokenBox = New-Object System.Windows.Forms.TextBox
$tokenBox.Location = New-Object System.Drawing.Point(24, 218)
$tokenBox.Size = New-Object System.Drawing.Size(552, 26)
$tokenBox.UseSystemPasswordChar = $true
$tokenBox.MaxLength = 4096
$form.Controls.Add($tokenBox)
$install = New-Object System.Windows.Forms.Button
$install.Text = 'Connect this computer'
$install.Location = New-Object System.Drawing.Point(24, 255)
$install.Size = New-Object System.Drawing.Size(250, 38)
$form.Controls.Add($install)
$status = Add-Label 'Access remains subject to Cloudflare and ERP permissions. The computer must stay awake and connected.' 304 58
$script:busy = $false
function Update-ServiceState {
    $existing = Get-ConnectorService
    if ($existing) {
        $install.Enabled = $false
        $tokenBox.Enabled = $false
        $status.Text = 'A Cloudflare service already exists (' + $existing.Status + '). It was not changed. Verify the correct tunnel in the dashboard before use.'
    }
}
$form.Add_FormClosing({ param($sender,$eventArgs); if ($script:busy) { $eventArgs.Cancel = $true } })
$install.Add_Click({
    $token = $tokenBox.Text.Trim()
    $tokenBox.Clear()
    if (-not (Test-TunnelToken $token)) {
        $status.Text = 'Token not accepted. Copy the token for toeflhouse-erp-private only.'
        $token = $null
        return
    }
    if (-not (Test-LocalEndpoint)) {
        $status.Text = 'ERP is not listening locally. Open / Start ERP first, then retry.'
        $token = $null
        return
    }
    if (Get-ConnectorService) { Update-ServiceState; $token = $null; return }
    if ([System.Windows.Forms.MessageBox]::Show('Install the verified Cloudflare connector on this central computer? Disconnect any previous test host first. This does not grant any user access.', 'Confirm online access', 'YesNo', 'Question', 'Button2') -ne 'Yes') { $token = $null; return }
    $script:busy = $true
    $install.Enabled = $false
    $tokenBox.Enabled = $false
    $stage = $null
    try {
        $status.Text = 'Downloading and checking Cloudflare connector...'
        $form.Refresh()
        if (-not (Test-Path -LiteralPath $connectorDir)) {
            [void][IO.Directory]::CreateDirectory($connectorDir)
        }
        if ((Get-Item -LiteralPath $connectorDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unsafe connector directory.' }
        if (-not (Test-Path -LiteralPath $connectorExe)) {
            $stage = Join-Path $connectorDir ([guid]::NewGuid().ToString('N') + '.part')
            $response = Invoke-WebRequest -Uri $vendorUrl -UseBasicParsing -OutFile $stage -PassThru -TimeoutSec 600
            if ($response.BaseResponse.ResponseUri.Scheme -ne 'https' -or (Get-FileHash -LiteralPath $stage -Algorithm SHA256).Hash -ine $vendorHash) { throw 'Vendor download verification failed.' }
            [IO.File]::Move($stage, $connectorExe)
        }
        if ((Get-Item -LiteralPath $connectorExe -Force).Attributes -band [IO.FileAttributes]::ReparsePoint -or (Get-FileHash -LiteralPath $connectorExe -Algorithm SHA256).Hash -ine $vendorHash) { throw 'Existing connector was not the pinned release.' }
        if (Get-ConnectorService) { throw 'An existing service was preserved.' }
        $status.Text = 'Registering the official Windows service...'
        $form.Refresh()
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
            if (-not $process.WaitForExit(120000)) { throw 'Service registration did not finish. Check the dashboard before retrying.' }
            if ($process.ExitCode -ne 0) { throw 'Vendor service registration did not succeed.' }
        } finally { $process.Dispose(); $psi.Arguments = ''; $out = $null; $err = $null }
        $svc = Get-ConnectorService
        if (-not $svc) { throw 'Connector service could not be confirmed.' }
        $status.Text = 'Service registered (' + $svc.Status + '). Verify Healthy in Cloudflare and test permitted and denied users. No access has been granted by this tool.'
    } catch {
        # Do not show raw exception strings, vendor output, or command lines.
        $status.Text = 'Setup stopped. Check internet, administrator approval and the Cloudflare dashboard. Existing ERP data was not changed.'
    } finally {
        $token = $null
        if ($stage -and (Test-Path -LiteralPath $stage -PathType Leaf)) { Remove-Item -LiteralPath $stage -Force -ErrorAction SilentlyContinue }
        $script:busy = $false
        $install.Enabled = $true
        $tokenBox.Enabled = $true
        if (Get-ConnectorService) { $install.Enabled = $false; $tokenBox.Enabled = $false }
    }
})
Update-ServiceState
[void]$form.ShowDialog()
