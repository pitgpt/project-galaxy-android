[CmdletBinding()]
param([Parameter(Mandatory)][string] $DestinationDirectory)
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $DestinationDirectory) { throw 'Destination must not exist.' }
New-Item -ItemType Directory -Path $DestinationDirectory | Out-Null
$package = Join-Path $DestinationDirectory 'webview2.zip'
$url = 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.3124.44/microsoft.web.webview2.1.0.3124.44.nupkg'
$sha512 = '396BC9E8A45A43C3D3BECBCB5CF63816DBAC02ACBC3E69D4A05A4FF2C2D480E985CC3127C2250C98A9AF4BF1F726455650BE7DE7BADE242340B6664BA715B08F'
Invoke-WebRequest -Uri $url -OutFile $package
if ((Get-FileHash -LiteralPath $package -Algorithm SHA512).Hash -ne $sha512) { throw 'WebView2 SDK hash mismatch.' }
Expand-Archive -LiteralPath $package -DestinationPath $DestinationDirectory -Force
Write-Output $DestinationDirectory
