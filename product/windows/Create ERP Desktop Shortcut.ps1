# Run on an approved, already installed Windows host.
$ErrorActionPreference = 'Stop'
$customer = Join-Path $env:LOCALAPPDATA 'TOEFL House ERP\Customer'
$entry = Join-Path $customer 'TOEFL House ERP.vbs'
$gui = Join-Path $customer 'product\windows\TOEFL House ERP.ps1'
$identity = Join-Path $customer 'product\data\activation\installed-image-identity.json'
$scriptHost = Join-Path $env:WINDIR 'System32\wscript.exe'
# The official TOEFL House logo icon; optional, never required to start the ERP.
$brandIcon = Join-Path $customer 'product\windows\toefl-house.ico'
$desktop = [Environment]::GetFolderPath('Desktop')
if (-not $desktop -or -not (Test-Path -LiteralPath $desktop -PathType Container)) {
    throw 'The current Windows desktop folder is unavailable.'
}
foreach ($required in @($entry, $gui, $identity, $scriptHost)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw 'The installed ERP launcher or its installation record is missing.'
    }
}

$destination = Join-Path $desktop 'TOEFL House ERP.lnk'
$arguments = '"' + $entry + '"'
$shell = New-Object -ComObject WScript.Shell
if (Test-Path -LiteralPath $destination) {
    $item = Get-Item -LiteralPath $destination -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'The desktop shortcut path is already occupied.'
    }
    $link = $shell.CreateShortcut($destination)
    if ($link.TargetPath -ine $scriptHost -or $link.Arguments -cne $arguments -or
        $link.WorkingDirectory -ine $customer) {
        throw 'A different TOEFL House ERP shortcut already exists. Review it before replacing it.'
    }
    # The verified shortcut keeps its target; only the logo icon is added.
    if ((Test-Path -LiteralPath $brandIcon -PathType Leaf) -and
        $link.IconLocation -inotlike ($brandIcon + '*')) {
        $link.IconLocation = $brandIcon + ',0'
        $link.Save()
    }
} else {
    $link = $shell.CreateShortcut($destination)
    $link.TargetPath = $scriptHost
    $link.Arguments = $arguments
    $link.WorkingDirectory = $customer
    $link.Description = 'Open the installed TOEFL House ERP graphical launcher'
    if (Test-Path -LiteralPath $brandIcon -PathType Leaf) { $link.IconLocation = $brandIcon + ',0' }
    $link.Save()

    $saved = $shell.CreateShortcut($destination)
    if ($saved.TargetPath -ine $scriptHost -or $saved.Arguments -cne $arguments -or
        $saved.WorkingDirectory -ine $customer) {
        throw 'Windows did not preserve the expected shortcut target.'
    }
}
Write-Output 'The TOEFL House ERP desktop shortcut is ready.'
# The original shortcut now opens the daily application. Management remains
# separate and is never substituted for an unrelated existing link.
$managePath = Join-Path $desktop 'TOEFL House ERP - Management.lnk'
$managementPowerShell = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$manageArguments = '-NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $gui + '" -Management'
if (-not (Test-Path -LiteralPath $managementPowerShell -PathType Leaf)) {
    throw 'Windows PowerShell is unavailable for the management shortcut.'
}
if (Test-Path -LiteralPath $managePath) {
    $item = Get-Item -LiteralPath $managePath -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'The ERP management shortcut path is already occupied.'
    }
    $manage = $shell.CreateShortcut($managePath)
    if ($manage.TargetPath -ine $managementPowerShell -or $manage.Arguments -cne $manageArguments -or $manage.WorkingDirectory -ine $customer) {
        throw 'An unrelated management shortcut was preserved.'
    }
} else {
    $manage = $shell.CreateShortcut($managePath)
    $manage.TargetPath = $managementPowerShell
    $manage.Arguments = $manageArguments
    $manage.WorkingDirectory = $customer
    $manage.Description = 'Manage TOEFL House ERP, backups, health and updates.'
    if (Test-Path -LiteralPath $brandIcon -PathType Leaf) { $manage.IconLocation = $brandIcon + ',0' }
    $manage.Save()
    $savedManage = $shell.CreateShortcut($managePath)
    if ($savedManage.TargetPath -ine $managementPowerShell -or $savedManage.Arguments -cne $manageArguments -or $savedManage.WorkingDirectory -ine $customer) {
        throw 'Windows did not preserve the management shortcut.'
    }
}

$startup = [Environment]::GetFolderPath('Startup')
$worker = Join-Path $customer 'product\windows\Run TOEFL House ERP.ps1'
$windowsPowerShell = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
if (-not $startup -or -not (Test-Path -LiteralPath $startup -PathType Container) -or
    -not (Test-Path -LiteralPath $worker -PathType Leaf) -or
    -not (Test-Path -LiteralPath $windowsPowerShell -PathType Leaf) -or
    ((Get-Item -LiteralPath $startup).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'The current Windows sign-in shortcut location is unavailable.'
}
$startupLink = Join-Path $startup 'TOEFL House ERP - Start at sign-in.lnk'
# The worker is part of the integrity-verified installation; sign-in start
# needs no manual Windows policy step.
$startArguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $worker + '" -Action Start'
$previousStartArguments = '-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -File "' + $worker + '" -Action Start'
$product = Join-Path $customer 'product'
if (Test-Path -LiteralPath $startupLink) {
    $existing = Get-Item -LiteralPath $startupLink -Force
    if ($existing.PSIsContainer -or ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'The ERP startup shortcut path is already occupied.'
    }
    $saved = $shell.CreateShortcut($startupLink)
    if ($saved.TargetPath -ine $windowsPowerShell -or $saved.WorkingDirectory -ine $product -or
        ($saved.Arguments -cne $startArguments -and $saved.Arguments -cne $previousStartArguments)) {
        throw 'A different ERP startup shortcut already exists. It was preserved.'
    }
    if ($saved.Arguments -ceq $previousStartArguments) {
        $saved.Arguments = $startArguments
        $saved.Save()
    }
} else {
    $signIn = $shell.CreateShortcut($startupLink)
    $signIn.TargetPath = $windowsPowerShell
    $signIn.Arguments = $startArguments
    $signIn.WorkingDirectory = $product
    $signIn.Description = 'Start TOEFL House ERP when the current Windows operator signs in.'
    $signIn.Save()
    $saved = $shell.CreateShortcut($startupLink)
    if ($saved.TargetPath -ine $windowsPowerShell -or $saved.Arguments -cne $startArguments -or
        $saved.WorkingDirectory -ine $product) {
        throw 'Windows did not preserve the expected ERP startup shortcut.'
    }
}
Write-Output 'The TOEFL House ERP will start when this Windows user signs in.'
