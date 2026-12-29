param(
    [Parameter(Mandatory = $true)][string]$OutputDirectory,
    [string]$Python = "python",
    [string]$Iscc = "ISCC.exe"
)

$ErrorActionPreference = "Stop"
$project = $PSScriptRoot
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
if (Test-Path -LiteralPath $output) {
    throw "Choose a new output directory. This build does not overwrite existing output."
}
$null = Get-Command $Python
$null = Get-Command $Iscc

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
    & $Iscc "/DAppVersion=$version" "/DBundleDir=$bundle" "/O$output" (Join-Path $PSScriptRoot "ServerByte.iss")
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup failed"
    }
    $installer = Join-Path $output "ServerByte-$version-Windows.exe"
    if (-not (Test-Path -LiteralPath $installer -PathType Leaf)) {
        throw "Inno Setup did not generate the expected installer."
    }
    $hash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  ServerByte-$version-Windows.exe" | Set-Content -LiteralPath "$installer.sha256" -Encoding ascii
} finally {
    Pop-Location
}
