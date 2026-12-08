# Create or repair the TOEFL House ERP shortcuts for this Windows account.
#
# Daily access must be instant: the desktop shortcut now starts the installed
# application through the same verified Setup that installed it (Setup -Open),
# never a second installer run and never a separate maintenance window.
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
                              [string]$WorkingDirectory, [string]$Description, [string]$Icon) {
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
                throw 'An unrelated shortcut was preserved.'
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

    # Daily access. -Open starts the services only when they are stopped and
    # then opens the browser; a running ERP opens immediately.
    Set-VerifiedShortcut (Join-Path $desktop 'TOEFL House ERP.lnk') $setup '-Open' `
        $setupFolder 'Open the installed TOEFL House ERP' $icon
    # Maintenance keeps its own shortcut so daily use never shows setup choices.
    Set-VerifiedShortcut (Join-Path $desktop 'TOEFL House ERP - Management.lnk') $setup '' `
        $setupFolder 'Manage TOEFL House ERP: update, repair, backup and status' $icon

    $programs = [Environment]::GetFolderPath('Programs')
    if ($programs -and (Test-Path -LiteralPath $programs -PathType Container)) {
        Set-VerifiedShortcut (Join-Path $programs 'TOEFL House ERP.lnk') $setup '-Open' `
            $setupFolder 'Open the installed TOEFL House ERP' $icon
    }

    $startup = [Environment]::GetFolderPath('Startup')
    if ($startup -and (Test-Path -LiteralPath $startup -PathType Container)) {
        # Sign-in start used to launch a second console. Daily access now waits
        # for the owner to open ERP, so stale startup links are removed.
        $stale = Join-Path $startup 'TOEFL House ERP - Start at sign-in.lnk'
        if (Test-Path -LiteralPath $stale -PathType Leaf) {
            $item = Get-Item -LiteralPath $stale -Force
            $shell = New-Object -ComObject WScript.Shell
            $link = $shell.CreateShortcut($stale)
            if ($link.Description -match 'TOEFL House ERP') { Remove-Item -LiteralPath $stale -Force }
        }
    }
    Write-Output '[TH_SHORTCUT] The TOEFL House ERP shortcuts are ready.'
    exit 0
} catch {
    [Console]::Error.WriteLine('Shortcut creation stopped safely: ' + $_.Exception.Message)
    exit 1
}
