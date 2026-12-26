
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[0-9a-f]{7,64}$')]
    [string] $Release,

    [switch] $Launch
)

$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'LilaDesktop'
$destination = Join-Path $root "releases\$Release"
$python = Join-Path $root 'speech\Scripts\pythonw.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = Join-Path (Split-Path -Parent (Get-Command python.exe).Source) 'pythonw.exe'
}
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Install Windows Python 3.13 or later with Tcl/Tk.'
}

$package = Join-Path $destination 'desktop\lila_windows'
$sourceFiles = @(Get-ChildItem -LiteralPath $PSScriptRoot -File | Where-Object {
    $_.Extension -in @('.py', '.cs') -or $_.Name -in @('Build-AvatarHost.ps1', 'Get-WebView2Sdk.ps1')
})
if (!$sourceFiles.Count -or $sourceFiles.Name -notcontains 'app.py') {
    throw 'The Desktop application package is missing.'
}
if (!(Test-Path -LiteralPath $destination)) {
    $releases = Join-Path $root 'releases'
    New-Item -ItemType Directory -Path $releases -Force | Out-Null
    $stage = Join-Path $releases ([guid]::NewGuid().ToString('N') + '.staging')
    $stagePackage = Join-Path $stage 'desktop\lila_windows'
    New-Item -ItemType Directory -Path $stagePackage -Force | Out-Null
    $sourceFiles | Copy-Item -Destination $stagePackage
    [IO.Directory]::Move($stage, $destination)
}

foreach ($file in $sourceFiles) {
    $installed = Join-Path $package $file.Name
    if (!(Test-Path -LiteralPath $installed -PathType Leaf) -or
        (Get-FileHash -LiteralPath $file.FullName).Hash -ne (Get-FileHash -LiteralPath $installed).Hash) {
        throw 'This release identifier already refers to a different package.'
    }
}

$menu = [Environment]::GetFolderPath('Programs')
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $menu 'Lila Desktop.lnk'))
$shortcut.TargetPath = $python
$shortcut.Arguments = '-B -m desktop.lila_windows.app'
$shortcut.WorkingDirectory = $destination
$shortcut.Save()
if ($Launch) {
    Start-Process -FilePath $python -ArgumentList '-B','-m','desktop.lila_windows.app' -WorkingDirectory $destination
}
$destination

