# Publisher-verified prerequisites. Run elevated by the graphical worker.
# The internal package downloads only pinned vendor assets and never modifies ERP data.
param([switch]$Preflight)
$ErrorActionPreference = 'Stop'
$downloadFolder = $null

if ($Preflight) {
    try {
        if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
            throw 'This computer runs a 32-bit or ARM edition of Windows. TOEFL House ERP needs 64-bit Windows 10 (version 22H2) or Windows 11 on an Intel or AMD processor.'
        }
        $windows = Get-CimInstance Win32_OperatingSystem
        $build = [int]$windows.BuildNumber
        if ($windows.ProductType -ne 1 -or $build -lt 19045 -or ($build -ge 22000 -and $build -lt 22631)) {
            throw 'Windows needs updating first. TOEFL House ERP needs Windows 10 version 22H2, or Windows 11 version 23H2 or newer (Home, Pro or Enterprise). Open Settings, Windows Update, install all updates, then open Setup again.'
        }
        $hardware = Get-CimInstance Win32_ComputerSystem
        if ($hardware.TotalPhysicalMemory -lt 8GB -and $windows.TotalVisibleMemorySize -lt (7GB / 1KB)) {
            throw 'The central ERP server needs at least 8 GB RAM (16 GB recommended). Staff computers do not need this installer: open https://erp.toeflhouse.com in a browser instead.'
        }
        $virtualization = $hardware.HypervisorPresent -or @(
            Get-CimInstance Win32_Processor | Where-Object VirtualizationFirmwareEnabled
        ).Count -gt 0
        if (-not $virtualization) {
            throw 'Virtualization is turned off in this computer''s firmware (BIOS or UEFI). Ask the person who maintains the computer to turn on Intel VT-x or AMD-V (SVM), then open Setup again.'
        }
        $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($PSScriptRoot))
        if (-not $drive.IsReady -or $drive.AvailableFreeSpace -lt 20GB) {
            throw 'There is not enough free space. Free at least 20 GB on the Windows drive, then open Setup again.'
        }
        # The ERP answers on this computer at 127.0.0.1:8000. Another program
        # already using that connection would stop it from starting.
        $listener = @(Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue)
        foreach ($connection in $listener) {
            $owner = Get-Process -Id $connection.OwningProcess -ErrorAction SilentlyContinue
            if ($owner -and $owner.ProcessName -notmatch '^(com\.docker\.backend|com\.docker\.proxy|vpnkit|wslrelay|docker.*)$') {
                throw ('Another program (' + $owner.ProcessName + ') is using the connection TOEFL House ERP needs. Close that program or restart the computer, then open Setup again.')
            }
        }
        Write-Output '[TH_STAGE] This computer meets the requirements.'
        exit 0
    } catch {
        # Plain-language reason for the launcher window.
        Write-Output ('[TH_PROBLEM] ' + $_.Exception.Message)
        [Console]::Error.WriteLine($_.Exception.Message)
        exit 1
    }
}

# Resolve each redirect before issuing the next request. The catalog already
# pins the initial Microsoft/Docker URL and the final bytes and signature.
function Get-PrerequisiteRedirect([Uri]$Origin, [Uri]$Current, [string]$Location) {
    $next = $null
    if (-not $Location -or -not [Uri]::TryCreate($Current, $Location, [ref]$next) -or
        $next.Scheme -cne $Origin.Scheme -or
        ($Origin.Scheme -ceq 'https' -and -not $next.IsDefaultPort) -or
        $next.UserInfo -or $next.Fragment) {
        throw 'Unsafe prerequisite redirect.'
    }
    # Production always starts on HTTPS. Loopback HTTP is used only by the
    # isolated transport fixture; it may not leave its original authority.
    if ($Origin.Scheme -ceq 'http') {
        if (-not $Origin.IsLoopback -or $next.Authority -cne $Origin.Authority) {
            throw 'Insecure prerequisite redirect.'
        }
    } elseif ($Origin.Scheme -cne 'https') {
        throw 'Unsupported prerequisite transport.'
    }
    return $next
}

# Resume partial transfers inside this invocation. Production callers admit only
# pinned HTTPS vendor URLs and verify the full hash and Authenticode publisher.
function Receive-PrerequisiteFile([Uri]$Uri, [string]$Path) {
    $limit = [long]2GB
    $offset = [long]0
    if (Test-Path -LiteralPath $Path) {
        $item = Get-Item -LiteralPath $Path -Force
        if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Linked or non-file prerequisite download rejected.'
        }
        $offset = $item.Length
        if ($offset -ge $limit) { throw 'Prerequisite download exceeds the supported size.' }
    }
    $response = $null
    $previousProtocol = [Net.ServicePointManager]::SecurityProtocol
    $inputStream = $null
    $outputStream = $null
    try {
        if ($Uri.Scheme -ceq 'https') {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        }
        $current = $Uri
        try {
            for ($hop = 0; ; $hop++) {
                $request = [Net.HttpWebRequest]::Create($current)
                $request.Timeout = 60000
                $request.ReadWriteTimeout = 60000
                $request.AllowAutoRedirect = $false
                if ($offset -gt 0) { $request.AddRange($offset) }
                $response = $request.GetResponse()
                if ([int]$response.StatusCode -notin @(301, 302, 303, 307, 308)) { break }
                try {
                    if ($hop -ge 8) { throw 'Too many prerequisite redirects.' }
                    $current = Get-PrerequisiteRedirect $Uri $current $response.Headers['Location']
                } finally {
                    $response.Dispose()
                    $response = $null
                }
            }
        } catch [Net.WebException] {
            $failed = $_.Exception.Response
            if ($null -ne $failed) {
                try {
                    if ([int]$failed.StatusCode -eq 416 -and $offset -gt 0) {
                        [IO.File]::Delete($Path)
                    }
                } finally { $failed.Dispose() }
            }
            throw
        }
        if ($response.ResponseUri.Scheme -cne $Uri.Scheme) {
            throw 'Prerequisite download redirect changed the transport scheme.'
        }
        $status = [int]$response.StatusCode
        $length = [long]$response.ContentLength
        $total = [long]-1
        $mode = [IO.FileMode]::Create
        if ($status -eq 206 -and $offset -gt 0) {
            $range = $response.Headers['Content-Range']
            if ($range -notmatch '^bytes (\d+)-(\d+)/(\d+)$') {
                throw 'Invalid prerequisite resume range.'
            }
            $first = [long]$Matches[1]
            $last = [long]$Matches[2]
            $total = [long]$Matches[3]
            if ($first -ne $offset -or $last -ne ($total - 1) -or
                $total -gt $limit -or $total -le $offset -or $length -ne ($total - $offset)) {
                throw 'Unexpected prerequisite resume range.'
            }
            $mode = [IO.FileMode]::Append
        } elseif ($status -eq 200) {
            # If the server ignores Range, restart rather than append.
            $offset = 0
            $total = $length
            if ($total -gt $limit) { throw 'Prerequisite download exceeds the supported size.' }
        } else {
            throw 'Unexpected prerequisite download response.'
        }
        $inputStream = $response.GetResponseStream()
        $outputStream = [IO.File]::Open($Path, $mode, [IO.FileAccess]::Write, [IO.FileShare]::None)
        $buffer = New-Object byte[] 65536
        $written = $offset
        while (($count = $inputStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
            $written += $count
            if ($written -gt $limit -or ($total -ge 0 -and $written -gt $total)) {
                throw 'Prerequisite download exceeds its expected size.'
            }
            $outputStream.Write($buffer, 0, $count)
        }
        if ($written -eq 0 -or ($total -ge 0 -and $written -ne $total)) {
            throw 'Prerequisite download interrupted.'
        }
    } finally {
        if ($null -ne $outputStream) { $outputStream.Dispose() }
        if ($null -ne $inputStream) { $inputStream.Dispose() }
        if ($null -ne $response) { $response.Dispose() }
        [Net.ServicePointManager]::SecurityProtocol = $previousProtocol
    }
}

function Get-VerifiedPrerequisite($Entry, [string]$Path, [string]$ExpectedHash) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Linked or non-file prerequisite rejected.'
    }
    if ($ExpectedHash -notmatch '^[0-9a-fA-F]{64}$' -or
        (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ine $ExpectedHash) {
        throw 'Prerequisite integrity verification failed.'
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    $publisher = '(?:^|,\s*)O=' + $Entry.publisher + '(?:,|$)'
    if ($signature.Status -ne 'Valid' -or $null -eq $signature.SignerCertificate -or
        $signature.SignerCertificate.Subject -notmatch $publisher) {
        throw 'Prerequisite publisher verification failed.'
    }
    return $item.FullName
}

try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Windows administrator approval is required.'
    }
    if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
        throw 'This package requires Windows x64.'
    }
    $root = Join-Path $PSScriptRoot '..\prerequisites'
    $manifestPath = Join-Path $root 'manifest.json'
    $entries = @(
        @{ key = 'wsl'; file = 'wsl-x64.msi'; publisher = 'Microsoft Corporation'; host = 'github.com' },
        @{ key = 'docker'; file = 'Docker Desktop Installer.exe'; publisher = 'Docker Inc\.?'; host = 'desktop.docker.com' }
    )
    $desktopPaths = @(
        "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe",
        "$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe"
    )
    $wslCommand = Get-Command wsl.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $wslOK = $false
    if ($wslCommand) {
        $wslVersion = @(& $wslCommand.Source --version 2>$null)
        $wslOK = $LASTEXITCODE -eq 0 -and $wslVersion.Count -and
            (($wslVersion[0] -replace '\x00', '') -match '\b(\d+\.\d+\.\d+(?:\.\d+)?)\b')
        if ($wslOK) { $wslOK = [version]$Matches[1] -ge [version]'2.1.5' }
    }
    $needs = @{
        wsl = -not $wslOK
        docker = -not ($desktopPaths | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf })
    }
    $offline = Test-Path -LiteralPath $manifestPath -PathType Leaf
    if ($offline) {
        $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    } else {
        $catalogPath = Join-Path $root 'vendor-downloads.json'
        if (-not (Test-Path -LiteralPath $catalogPath -PathType Leaf)) {
            throw 'The installer is missing the signed prerequisites or its verified vendor catalog.'
        }
        $manifest = Get-Content -LiteralPath $catalogPath -Raw | ConvertFrom-Json
    }
    if ($manifest.schema_version -ne 1) { throw 'Unsupported prerequisites manifest.' }
    $restart = $false
    foreach ($name in @('VirtualMachinePlatform', 'Microsoft-Windows-Subsystem-Linux')) {
        $feature = Get-WindowsOptionalFeature -Online -FeatureName $name
        if ($feature.State -eq 'EnablePending' -or $feature.State -eq 'DisablePending') {
            $restart = $true
        } elseif ($feature.State -ne 'Enabled') {
            # Refuse missing Windows source rather than silently downloading it.
            $result = Enable-WindowsOptionalFeature -Online -FeatureName $name -All -LimitAccess -NoRestart
            $restart = $restart -or $result.RestartNeeded
        }
    }
    # Finish Windows feature servicing before starting either vendor installer.
    # RunOnce resumes the same verified Setup after Windows sign-in.
    if ($restart) { exit 3010 }
    foreach ($entry in $entries) {
        if (-not $needs[$entry.key]) { continue }
        $package = $manifest.($entry.key)
        $path = Join-Path $root $entry.file
        if (-not $offline) {
            if ($package.filename -cne $entry.file -or $package.sha256 -notmatch '^[0-9a-fA-F]{64}$') {
                throw 'The vendor download catalog does not match the expected prerequisite.'
            }
            $uri = [Uri]$package.url
            if (-not $uri.IsAbsoluteUri -or $uri.Scheme -cne 'https' -or
                $uri.Host -cne $entry.host -or -not $uri.IsDefaultPort -or $uri.UserInfo -or
                ($entry.key -eq 'wsl' -and $uri.AbsolutePath -notlike '/microsoft/WSL/releases/download/*') -or
                ($entry.key -eq 'docker' -and $uri.AbsolutePath -notlike '/win/main/amd64/*')) {
                throw 'Unexpected prerequisite vendor URL.'
            }
            if (-not $downloadFolder) {
                $downloadFolder = Join-Path ([IO.Path]::GetTempPath()) ('toefl-vendor-' + [guid]::NewGuid().ToString('N'))
                [void][IO.Directory]::CreateDirectory($downloadFolder)
            }
            $path = Join-Path $downloadFolder $entry.file
            # Keep partial bytes for retries. The complete file must still
            # pass the pinned SHA-256 and publisher checks before execution.
            for ($attempt = 1; ; $attempt++) {
                try {
                    Receive-PrerequisiteFile $uri $path
                    break
                } catch {
                    if ($attempt -ge 3) {
                        throw 'The Microsoft or Docker installer could not be downloaded. Check the internet connection, then open Setup again.'
                    }
                    Start-Sleep -Seconds (15 * $attempt)
                }
            }
        }
        $verified = Get-VerifiedPrerequisite $entry $path ([string]$package.sha256)
        # Complete WSL and any reboot before downloading Docker Desktop.
        if ($entry.key -eq 'wsl') {
            $process = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -ArgumentList @(
                '/i', ('"' + $verified + '"'), '/qn', '/norestart'
            ) -Wait -PassThru
            if ($process.ExitCode -notin @(0, 3010)) {
                throw ('Microsoft WSL installation failed (exit code ' + $process.ExitCode + '). Check Windows Installer and Windows Update, then retry Setup.')
            }
        } else {
            # Keep Docker's own license/setup UI; never silently accept its agreement.
            $process = Start-Process -FilePath $verified -ArgumentList @('install', '--backend=wsl-2') -Wait -PassThru
            if ($process.ExitCode -notin @(0, 3010)) {
                throw ('Docker Desktop installation failed (exit code ' + $process.ExitCode + '). Review Docker Setup, then retry ERP Setup.')
            }
        }
        if ($process.ExitCode -eq 3010) { exit 3010 }
    }
    exit 0
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show(
        $_.Exception.Message, 'TOEFL House ERP - computer setup',
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
    exit 1
}
finally {
    if ($downloadFolder) {
        foreach ($entry in $entries) {
            $file = Join-Path $downloadFolder $entry.file
            if (Test-Path -LiteralPath $file -PathType Leaf) { [IO.File]::Delete($file) }
        }
        [IO.Directory]::Delete($downloadFolder)
    }
}
