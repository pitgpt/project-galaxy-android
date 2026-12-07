[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string] $OutputDirectory,

    [string] $Revision = 'HEAD'
)

$ErrorActionPreference = 'Stop'
$directory = Get-Item -LiteralPath $OutputDirectory
if (-not $directory.PSIsContainer -or $directory.PSProvider.Name -ne 'FileSystem') {
    throw 'OutputDirectory must be an existing filesystem directory.'
}

$repository = Split-Path -Parent $PSScriptRoot
$commit = git -C $repository rev-parse --verify --end-of-options "$Revision^{commit}"
if ($LASTEXITCODE -ne 0 -or $commit -notmatch '^[0-9a-f]{40,64}$') {
    throw 'Revision must resolve to a Git commit.'
}

$archive = Join-Path $directory.FullName "lila-core-app-$commit.zip"
if (Test-Path -LiteralPath $archive) {
    throw "Archive already exists: $archive"
}

# Leave the destination absent if Git fails. File.Move also refuses an existing destination.
$temporary = Join-Path $directory.FullName ([guid]::NewGuid().ToString('N') + '.tmp')
try {
    git -C $repository archive --format=zip "--output=$temporary" $commit -- backend/galaxy_backend
    if ($LASTEXITCODE -ne 0) {
        throw 'Git could not export the Lila Core application package.'
    }
    [IO.File]::Move($temporary, $archive)
} finally {
    if (Test-Path -LiteralPath $temporary -PathType Leaf) {
        Remove-Item -LiteralPath $temporary
    }
}

Get-FileHash -LiteralPath $archive -Algorithm SHA256
