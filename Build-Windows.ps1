param(
    [Parameter(Mandatory = $true)][string]$OutputDirectory,
    [string]$Python = "python",
    [string]$Iscc = "ISCC.exe",
    [string]$SigningThumbprint,
    [string]$TimestampUrl,
    [string]$SignTool = "signtool.exe"
)

$ErrorActionPreference = "Stop"
$project = $PSScriptRoot
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
if (Test-Path -LiteralPath $output) {
    throw "Choose a new output directory. This build does not overwrite existing output."
}
$null = Get-Command $Python
$null = Get-Command $Iscc

# Signing is opt-in and uses the current user's Windows certificate store.
$signBuild = $PSBoundParameters.ContainsKey('SigningThumbprint') -or $PSBoundParameters.ContainsKey('TimestampUrl')
if ($signBuild) {
    if ($SigningThumbprint -notmatch '^[A-Fa-f0-9]{40}$' -or
        -not [Uri]::IsWellFormedUriString($TimestampUrl, [UriKind]::Absolute) -or
        ([Uri]$TimestampUrl).Scheme -notin @('https','http')) {
        throw "Provide a certificate thumbprint and your issuer's RFC 3161 timestamp URL."
    }
    $null = Get-Command $SignTool -CommandType Application
    $certificate = Get-Item -LiteralPath "Cert:\CurrentUser\My\$SigningThumbprint"
    $now = Get-Date
    if (-not $certificate.HasPrivateKey -or $now -lt $certificate.NotBefore -or
        $now -ge $certificate.NotAfter -or
        '1.3.6.1.5.5.7.3.3' -notin @($certificate.Extensions['2.5.29.37'].EnhancedKeyUsages | ForEach-Object { $_.Value })) {
        throw "Select a current code-signing certificate with an accessible private key."
    }
}

function Set-ServerByteSignature([string]$Path) {
    & $SignTool sign /sha1 $SigningThumbprint /fd SHA256 /tr $TimestampUrl /td SHA256 $Path
    if ($LASTEXITCODE -ne 0) { throw "Signing failed for $Path" }
    & $SignTool verify /pa /tw $Path
    if ($LASTEXITCODE -ne 0) { throw "Signature verification failed for $Path" }
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or $null -eq $signature.TimeStamperCertificate -or
        $signature.SignerCertificate.Thumbprint -ne $SigningThumbprint) {
        throw "Unexpected publisher or trust failure for $Path"
    }
}

Push-Location -LiteralPath $project
try {
    & $Python -c "import sys, struct, tkinter, PyInstaller, psutil, cryptography; assert sys.platform == 'win32' and struct.calcsize('P') == 8"
    if ($LASTEXITCODE -ne 0) {
        throw "Use 64-bit Windows Python with Tcl/Tk and requirements-windows-build.txt installed."
    }
    $version = & $Python -c "from release_check import installed_version; print('.'.join(map(str, installed_version())))"
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') {
        throw "Cannot read the project version"
    }

    $null = New-Item -ItemType Directory -Path $output
    $dist = Join-Path $output "dist"
    $options = @(
        "--onedir", "--windowed", "--name", "ServerByte",
        "--paths", $project, "--add-data", "${project}\public;public",
        "--add-data", "${project}\pyproject.toml;.", "--collect-submodules", "cryptography",
        "--workpath", (Join-Path $output "work"), "--distpath", $dist,
        "--specpath", $output, (Join-Path $project "installed_serverbyte.py")
    )
    & $Python -m PyInstaller @options
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed"
    }
    $bundle = Join-Path $dist "ServerByte"
    if ($signBuild) { Set-ServerByteSignature (Join-Path $bundle "ServerByte.exe") }
    & $Iscc "/DAppVersion=$version" "/DBundleDir=$bundle" "/O$output" (Join-Path $PSScriptRoot "ServerByte.iss")
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup failed"
    }
    $installer = Join-Path $output "ServerByte-$version-Windows.exe"
    if (-not (Test-Path -LiteralPath $installer -PathType Leaf)) {
        throw "Inno Setup did not generate the expected installer."
    }
    if ($signBuild) { Set-ServerByteSignature $installer }
    $hash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  ServerByte-$version-Windows.exe" | Set-Content -LiteralPath "$installer.sha256" -Encoding ascii
} finally {
    Pop-Location
}
