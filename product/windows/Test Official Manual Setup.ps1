# Read-only manual distribution identity. A GitHub digest is not a code
# signature, production grant, database migration approval or backup proof.
param([string]$InstallerPath,[string]$ReleaseTag)
$ErrorActionPreference = 'Stop'
function Get-OfficialManualSetupIdentity($Release,[string]$Tag) {
    if ($Tag -cnotmatch '^internal-setup-[a-f0-9]{12}$' -or
        $Release.tag_name -cne $Tag -or $Release.draft -isnot [bool] -or $Release.draft -ne $false -or
        -not $Release.published_at) { throw 'Release is not an exact published institute build.' }
    $assets = @($Release.assets | Where-Object { $_.name -ceq 'TOEFL-House-ERP-Setup.exe' })
    if ($assets.Count -ne 1) { throw 'The exact published full Setup asset is missing or ambiguous.' }
    $asset = $assets[0]
    $url = 'https://github.com/Frotan2/TOFEL-House-ERP/releases/download/' + $Tag + '/TOEFL-House-ERP-Setup.exe'
    if ($asset.state -cne 'uploaded' -or $asset.browser_download_url -cne $url -or
        [string]$asset.digest -cnotmatch '^sha256:[a-f0-9]{64}$' -or
        ($asset.size -isnot [int] -and $asset.size -isnot [long])) {
        throw 'Official asset identity is incomplete.'
    }
    if ([long]$asset.size -lt 1 -or [long]$asset.size -ge 4294960000) { throw 'Setup length outside supported bounds.' }
    return [pscustomobject]@{Tag=$Tag;SHA256=([string]$asset.digest).Substring(7);
        Size=[long]$asset.size;URL=$url;Prerelease=($Release.prerelease -eq $true)}
}
function Get-OfficialManualSetupRelease([string]$Tag) {
    if ($Tag -cnotmatch '^internal-setup-[a-f0-9]{12}$') { throw 'Use the exact official build tag.' }
    $uri = 'https://api.github.com/repos/Frotan2/TOFEL-House-ERP/releases/tags/' + $Tag
    $previous = [Net.ServicePointManager]::SecurityProtocol
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $request = [Net.HttpWebRequest]::Create($uri)
        $request.Method = 'GET'
        $request.AllowAutoRedirect = $false
        $request.Timeout = 20000
        $request.ReadWriteTimeout = 20000
        $request.UserAgent = 'TOEFL-House-ERP-Manual-Setup'
        $request.Accept = 'application/vnd.github+json'
        $response = $request.GetResponse()
        try {
            if ([int]$response.StatusCode -ne 200 -or $response.ResponseUri.AbsoluteUri -cne $uri) {
                throw 'Unexpected official metadata response.'
            }
            $stream = $response.GetResponseStream()
            try {
                $memory = New-Object IO.MemoryStream
                try {
                    $buffer = New-Object byte[] 16384
                    while (($read = $stream.Read($buffer,0,$buffer.Length)) -gt 0) {
                        if ($memory.Length + $read -gt 2097152) { throw 'Official metadata exceeds bounds.' }
                        $memory.Write($buffer,0,$read)
                    }
                    $release = [Text.UTF8Encoding]::new($false,$true).GetString($memory.ToArray()) | ConvertFrom-Json
                } finally { $memory.Dispose() }
            } finally { $stream.Dispose() }
        } finally { $response.Dispose() }
        return Get-OfficialManualSetupIdentity $release $Tag
    } finally { [Net.ServicePointManager]::SecurityProtocol = $previous }
}
function Assert-OfficialManualSetupBytes([string]$Path,$Identity) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $item.Length -ne $Identity.Size) { throw 'Setup file is not the exact published length.' }
    $stream = [IO.File]::Open($item.FullName,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    try {
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $actual = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-','').ToLowerInvariant() }
        finally { $sha.Dispose() }
        if ($stream.Length -ne $Identity.Size -or $actual -cne $Identity.SHA256) {
            throw 'Setup bytes differ from the independent official GitHub digest.'
        }
    } finally { $stream.Dispose() }
}
if ($MyInvocation.InvocationName -ne '.') {
    try {
        if (-not $InstallerPath -or -not $ReleaseTag) { throw 'Exact Setup path and release tag are required.' }
        $identity = Get-OfficialManualSetupRelease $ReleaseTag
        Assert-OfficialManualSetupBytes $InstallerPath $identity
        Write-Output ('Verified official manual Setup: ' + $identity.Tag)
        Write-Output 'Read-only verification, not authorization to apply an upgrade or use real records.'
        exit 0
    } catch {
        [Console]::Error.WriteLine('Manual release verification refused: ' + $_.Exception.Message)
        exit 1
    }
}
