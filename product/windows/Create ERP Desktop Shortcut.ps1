# Create or repair the TOEFL House ERP shortcuts for this Windows account.
#
# One product, one installation. Daily access and maintenance stay separate:
# the daily link starts the installed ERP and opens it; the management link is
# the only place that offers install, repair, backup and status.
param([string]$SetupPath = "")
$ErrorActionPreference = 'Stop'

function Get-InstallRoot {
    # The one folder every published Setup created, so shortcuts never depend
    # on which Setup version is running.
    $root = Join-Path $env:LOCALAPPDATA 'TOEFL House ERP\Customer'
    if (-not (Test-Path -LiteralPath (Join-Path $root 'product\data') -PathType Container)) {
        throw 'No TOEFL House ERP installation was found for this Windows account.'
    }
    return $root
}

function Get-SetupPath([string]$Explicit) {
    if ($Explicit -and (Test-Path -LiteralPath $Explicit -PathType Leaf)) { return (Resolve-Path -LiteralPath $Explicit).Path }
    $root = Get-InstallRoot
    $record = Join-Path $root 'product\data\lifecycle\setup-path.txt'
    if (Test-Path -LiteralPath $record -PathType Leaf) {
        $saved = (Get-Content -LiteralPath $record -Raw).Trim()
        if ($saved -and (Test-Path -LiteralPath $saved -PathType Leaf)) { return $saved }
    }
    throw 'The TOEFL House ERP Setup program could not be located. Open the Setup download once, then try again.'
}

function Set-VerifiedShortcut([string]$Path, [string]$Target, [string]$Arguments,
                              [string]$WorkingDirectory, [string]$Description, [string]$Icon,
                              [string]$UnexpectedMessage) {
    $shell = New-Object -ComObject WScript.Shell
    if (Test-Path -LiteralPath $Path) {
        $item = Get-Item -LiteralPath $Path -Force
        if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'A shortcut path is already occupied by an unexpected item.'
        }
        $existing = $shell.CreateShortcut($Path)
        # Only ever update a shortcut that already belongs to this product.
        if ($existing.TargetPath -ine $Target -or $existing.Arguments -cne $Arguments) {
            if ($existing.Description -notmatch 'TOEFL House ERP') {
                throw $UnexpectedMessage
            }
        }
    }
    $link = $shell.CreateShortcut($Path)
    $link.TargetPath = $Target
    $link.Arguments = $Arguments
    $link.WorkingDirectory = $WorkingDirectory
    $link.Description = $Description
    if (Test-Path -LiteralPath $Icon -PathType Leaf) { $link.IconLocation = $Icon + ',0' }
    $link.Save()
    $saved = $shell.CreateShortcut($Path)
    if ($saved.TargetPath -ine $Target -or $saved.Arguments -cne $Arguments -or
        $saved.WorkingDirectory -ine $WorkingDirectory) {
        throw 'Windows did not preserve the expected shortcut target.'
    }
}

try {
    $root = Get-InstallRoot
    $setup = Get-SetupPath $SetupPath
    $desktop = [Environment]::GetFolderPath('Desktop')
    if (-not $desktop -or -not (Test-Path -LiteralPath $desktop -PathType Container)) {
        throw 'The current Windows desktop folder is unavailable.'
    }
    $icon = Join-Path $root 'product\windows\toefl-house.ico'
    $setupFolder = Split-Path -Parent $setup
    $windows = Join-Path $root 'product\windows'
    $managementPowerShell = Join-Path $windows 'TOEFL House ERP.ps1'

    # Daily access goes through the installed Setup's own open action: it
    # starts the services only when they are stopped, waits for verified
    # readiness and then opens the ERP. A running ERP opens immediately.
    Set-VerifiedShortcut (Join-Path $desktop 'TOEFL House ERP.lnk') $setup '"-Open"' `
        $setupFolder 'Open the installed TOEFL House ERP' $icon `
        'An unrelated shortcut was preserved.'

    # Management is the only place that offers install, update, repair,
    # backup and status. It runs the installed launcher, never a second Setup.
    $manage = $null
    if (Test-Path -LiteralPath $managementPowerShell -PathType Leaf) {
        $shell = New-Object -ComObject WScript.Shell
        $managePath = Join-Path $desktop 'TOEFL House ERP - Management.lnk'
        if (Test-Path -LiteralPath $managePath) {
            $existing = $shell.CreateShortcut($managePath)
            if ($existing.Description -notmatch 'TOEFL House ERP') {
                throw 'An unrelated management shortcut was preserved.'
            }
        }
        $manage = $shell.CreateShortcut($managePath)
        $manage.TargetPath = $managementPowerShell
        $manage.Arguments = '-Management'
        $manage.WorkingDirectory = $windows
        $manage.Description = 'Manage TOEFL House ERP: update, repair, backup and status'
        if (Test-Path -LiteralPath $icon -PathType Leaf) { $manage.IconLocation = $icon + ',0' }
        $manage.Save()
    }

    $programs = [Environment]::GetFolderPath('Programs')
    if ($programs -and (Test-Path -LiteralPath $programs -PathType Container)) {
        Set-VerifiedShortcut (Join-Path $programs 'TOEFL House ERP.lnk') $setup '"-Open"' `
            $setupFolder 'Open the installed TOEFL House ERP' $icon `
            'An unrelated shortcut was preserved.'
    }

    # An old sign-in shortcut is inspected before it is ever removed.
    $startup = [Environment]::GetFolderPath('Startup')
    if ($startup -and (Test-Path -LiteralPath $startup -PathType Container)) {
        foreach ($name in @('TOEFL House ERP - Start at sign-in.lnk', 'TOEFL House ERP.lnk')) {
            $stale = Join-Path $startup $name
            if (-not (Test-Path -LiteralPath $stale -PathType Leaf)) { continue }
            $shell = New-Object -ComObject WScript.Shell
            $link = $shell.CreateShortcut($stale)
            # Daily use waits for the owner to open ERP; only this product's own
            # sign-in link is removed, and only when it is recognisably ours.
            if ($link.Description -match 'TOEFL House ERP' -or $link.TargetPath -match 'TOEFL House ERP') {
                Remove-Item -LiteralPath $stale -Force
            }
        }
    }
    Write-Output '[TH_SHORTCUT] The TOEFL House ERP shortcuts are ready.'
    exit 0
} catch {
    [Console]::Error.WriteLine('Shortcut creation stopped safely: ' + $_.Exception.Message)
    exit 1
}
