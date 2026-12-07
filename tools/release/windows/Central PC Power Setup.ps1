#Requires -Version 5.1
# User-consented, reversible AC-only changes to a separate Windows power plan.
# No auto-login, battery policy changes, forced reboot, or ERP data changes.
param([switch]$SmokeTest)
$ErrorActionPreference = 'Stop'
$planId = 'a6f3108d-44ae-487c-8df9-223503c39e65'
$planName = 'TOEFL House ERP - Central PC'
$guidPattern = '(?i)\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b'
function Get-PowerPlanId([string]$line) {
    $matchesFound = [regex]::Matches($line, $guidPattern)
    if ($matchesFound.Count -ne 1) { throw 'Unexpected Windows power plan response.' }
    return $matchesFound[0].Value.ToLowerInvariant()
}
if ($SmokeTest) {
    if ((Get-PowerPlanId 'Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e (Balanced)') -cne '381b4222-f694-41f0-9685-ff5bb260df2e') { throw 'GUID parsing failed.' }
    $refused = $false
    try { Get-PowerPlanId 'unknown' | Out-Null } catch { $refused = $true }
    if (-not $refused) { throw 'Unknown power plan was accepted.' }
    exit 0
}
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$powercfg = Join-Path $env:SystemRoot 'System32\powercfg.exe'
$powershellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
function Invoke-PowerCfg([string[]]$arguments) {
    $result = @(& $powercfg @arguments 2>&1)
    if ($LASTEXITCODE -ne 0) { throw 'Windows did not accept the power setting.' }
    return ($result -join [Environment]::NewLine)
}
function Show-PowerMessage([string]$message) {
    [void][System.Windows.Forms.MessageBox]::Show($message, 'TOEFL House ERP | Central PC')
}
$confirmed = [System.Windows.Forms.MessageBox]::Show(
    "Keep this dedicated computer awake while plugged in, including when its lid closes? Windows will create a separate power plan. Battery settings and your previous plan remain unchanged. Keep the laptop ventilated; never put it in a bag while running. You can return to your previous plan in Windows Power Options.",
    'TOEFL House ERP | Server power', 'YesNo', 'Question', 'Button2')
if ($confirmed -ne 'Yes') { return }

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    # Inline command avoids Windows Restricted script policy on elevated .ps1 files.
    # Contains only fixed GUID constants; never alters DC/battery settings.
    $inline = @"
`$ErrorActionPreference = 'Stop'
`$planId = '$planId'
`$planName = '$planName'
`$guidPattern = '$guidPattern'
`$powercfg = Join-Path `$env:SystemRoot 'System32\powercfg.exe'
function Get-Id([string]`$line) {
    `$m = [regex]::Matches(`$line, `$guidPattern)
    if (`$m.Count -ne 1) { throw 'Unexpected power plan response.' }
    return `$m[0].Value.ToLowerInvariant()
}
function Run-Cfg([string[]]`$a) {
    `$r = @(& `$powercfg @a 2>&1)
    if (`$LASTEXITCODE -ne 0) { throw 'powercfg failed.' }
    return (`$r -join [Environment]::NewLine)
}
`$created = `$false
`$previous = `$null
try {
    `$previous = Get-Id (Run-Cfg @('/getactivescheme'))
    `$plans = Run-Cfg @('/list')
    if (`$plans -match [regex]::Escape(`$planId)) {
        if (`$previous -eq `$planId) { exit 10 }
        exit 11
    }
    Run-Cfg @('/duplicatescheme', `$previous, `$planId) | Out-Null
    `$created = `$true
    Run-Cfg @('/changename', `$planId, `$planName) | Out-Null
    Run-Cfg @('/setacvalueindex', `$planId, '238c9fa8-0aad-41ed-83f4-97be242c8f20', '29f6c1db-86da-48c5-9fdb-f2b67b1f44da', '0') | Out-Null
    Run-Cfg @('/setacvalueindex', `$planId, '238c9fa8-0aad-41ed-83f4-97be242c8f20', '9d7815a6-7ee4-497e-8888-515a05f02364', '0') | Out-Null
    `$battery = @(Get-CimInstance -ClassName Win32_Battery -ErrorAction Stop)
    if (`$battery.Count -gt 0) {
        Run-Cfg @('/setacvalueindex', `$planId, '4f971e89-eebd-4455-a8de-9e59040e7347', '5ca83367-6e45-459f-a27b-476b1d01c936', '0') | Out-Null
    }
    Run-Cfg @('/setactive', `$planId) | Out-Null
    if ((Get-Id (Run-Cfg @('/getactivescheme'))) -ne `$planId) { throw 'Activation check failed.' }
    exit 0
} catch {
    `$restored = `$false
    if (`$created -and `$previous) {
        try {
            Run-Cfg @('/setactive', `$previous) | Out-Null
            if ((Get-Id (Run-Cfg @('/getactivescheme'))) -eq `$previous) {
                Run-Cfg @('/delete', `$planId) | Out-Null
                `$restored = `$true
            }
        } catch { }
    }
    if (`$restored -or -not `$created) { exit 20 }
    exit 21
}
"@
    try {
        $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($inline))
        $proc = Start-Process -FilePath $powershellExe -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList @(
            '-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', $encoded
        )
        $code = $proc.ExitCode
        $proc.Dispose()
        if ($code -eq 0) {
            Show-PowerMessage 'The dedicated power plan is active. Test closing the lid while connected to AC before relying on it. To undo, select your previous plan in Windows Power Options. The Windows operator must still sign in after a reboot.'
        } elseif ($code -eq 10) {
            Show-PowerMessage 'The dedicated ERP power plan is already active. Review Windows Power Options to confirm its settings.'
        } elseif ($code -eq 11) {
            Show-PowerMessage 'A dedicated ERP power plan already exists. It was preserved. Select it or your previous plan in Windows Power Options.'
        } elseif ($code -eq 21) {
            Show-PowerMessage 'Power setup was interrupted. Select your previous power plan in Windows Power Options. ERP data was not changed.'
        } else {
            Show-PowerMessage 'Windows did not complete the dedicated power setup. No ERP data was changed.'
        }
    } catch {
        Show-PowerMessage 'Administrator approval was cancelled or unavailable. Power settings were not changed.'
    }
    return
}

$created = $false
$previous = $null
try {
    $previous = Get-PowerPlanId (Invoke-PowerCfg @('/getactivescheme'))
    $plans = Invoke-PowerCfg @('/list')
    if ($plans -match [regex]::Escape($planId)) {
        if ($previous -eq $planId) { Show-PowerMessage 'The dedicated ERP power plan is already active. Review Windows Power Options to confirm its settings.'; return }
        Show-PowerMessage 'A dedicated ERP power plan already exists. It was preserved. Select it or your previous plan in Windows Power Options.'
        return
    }
    Invoke-PowerCfg @('/duplicatescheme', $previous, $planId) | Out-Null
    $created = $true
    Invoke-PowerCfg @('/changename', $planId, $planName) | Out-Null
    # AC idle sleep and hibernate timers. Never set DC/battery values.
    Invoke-PowerCfg @('/setacvalueindex', $planId, '238c9fa8-0aad-41ed-83f4-97be242c8f20', '29f6c1db-86da-48c5-9fdb-f2b67b1f44da', '0') | Out-Null
    Invoke-PowerCfg @('/setacvalueindex', $planId, '238c9fa8-0aad-41ed-83f4-97be242c8f20', '9d7815a6-7ee4-497e-8888-515a05f02364', '0') | Out-Null
    # Lid switch exists only on supported devices. Do not fail a desktop
    # or Mini PC for a missing laptop lid capability.
    $battery = @(Get-CimInstance -ClassName Win32_Battery -ErrorAction Stop)
    if ($battery.Count -gt 0) {
        Invoke-PowerCfg @('/setacvalueindex', $planId, '4f971e89-eebd-4455-a8de-9e59040e7347', '5ca83367-6e45-459f-a27b-476b1d01c936', '0') | Out-Null
    }
    Invoke-PowerCfg @('/setactive', $planId) | Out-Null
    if ((Get-PowerPlanId (Invoke-PowerCfg @('/getactivescheme'))) -ne $planId) { throw 'Power plan activation was not confirmed.' }
    Show-PowerMessage 'The dedicated power plan is active. Test closing the lid while connected to AC before relying on it. To undo, select your previous plan in Windows Power Options. The Windows operator must still sign in after a reboot.'
} catch {
    $restored = $false
    if ($created -and $previous) {
        try {
            Invoke-PowerCfg @('/setactive', $previous) | Out-Null
            if ((Get-PowerPlanId (Invoke-PowerCfg @('/getactivescheme'))) -eq $previous) {
                Invoke-PowerCfg @('/delete', $planId) | Out-Null
                $restored = $true
            }
        } catch { }
    }
    if ($restored -or -not $created) { Show-PowerMessage 'Windows did not complete the dedicated power setup. No ERP data was changed.' }
    else { Show-PowerMessage 'Power setup was interrupted. Select your previous power plan in Windows Power Options. ERP data was not changed.' }
}
