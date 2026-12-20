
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

$sourceFiles = @(Get-ChildItem -LiteralPath $PSScriptRoot -File -Filter '*.py')
if (!$sourceFiles.Count -or $sourceFiles.Name -notcontains 'app.py') {
    throw 'The Desktop application package is missing.'
}
# These helpers are deliberately top-level: the Desktop consumes their
# absolute imports and the local report reader invokes a sibling file.
$sourceRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$helperNames = @(
    'm01_snapshot_binding.py'
    'operator_candidate_handoff.py'
    'operator_readiness.py'
    'portable_backup_manifest.py'
    'readonly_backup_operator.py'
    'ready_staging_reader.py'
    'staging_report_cli.py'
    'staging_report_summary.py'
    'staging_verified_adapter.py'
)
$helperFiles = @(
    foreach ($name in $helperNames) {
        $path = Join-Path $sourceRoot $name
        if (!(Test-Path -LiteralPath $path -PathType Leaf)) {
            throw "Required M01 release file is missing: $name"
        }
        Get-Item -LiteralPath $path
    }
)

function Assert-ReleaseContents([string] $candidateRoot) {
    $package = Join-Path $candidateRoot 'desktop\lila_windows'
    foreach ($file in $sourceFiles) {
        $installed = Join-Path $package $file.Name
        if (!(Test-Path -LiteralPath $installed -PathType Leaf) -or
            (Get-FileHash -LiteralPath $file.FullName).Hash -ne (Get-FileHash -LiteralPath $installed).Hash) {
            throw 'This release identifier already refers to a different package.'
        }
    }

    foreach ($helper in $helperFiles) {
        $installed = Join-Path $candidateRoot $helper.Name
        if (!(Test-Path -LiteralPath $installed -PathType Leaf) -or
            (Get-FileHash -LiteralPath $helper.FullName).Hash -ne (Get-FileHash -LiteralPath $installed).Hash) {
            throw 'This release identifier already refers to a different or incomplete M01 package.'
        }
    }
}

if (!(Test-Path -LiteralPath $destination)) {
    $releases = Join-Path $root 'releases'
    New-Item -ItemType Directory -Path $releases -Force | Out-Null
    $stage = Join-Path $releases ([guid]::NewGuid().ToString('N') + '.staging')
    $stagePackage = Join-Path $stage 'desktop\lila_windows'
    New-Item -ItemType Directory -Path $stagePackage -Force | Out-Null
    $sourceFiles | Copy-Item -Destination $stagePackage
    foreach ($helper in $helperFiles) {
        Copy-Item -LiteralPath $helper.FullName -Destination $stage
    }
    Assert-ReleaseContents $stage
    [IO.Directory]::Move($stage, $destination)
}

Assert-ReleaseContents $destination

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

