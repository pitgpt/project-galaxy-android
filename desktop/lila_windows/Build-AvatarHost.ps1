[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $WebViewSdkDirectory,
    [Parameter(Mandatory)][string] $OutputDirectory
)
$ErrorActionPreference = 'Stop'
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$compiler = Join-Path $framework 'csc.exe'
$wpf = Join-Path $framework 'WPF'
$lib = Join-Path $WebViewSdkDirectory 'lib\net462'
$loader = Join-Path $WebViewSdkDirectory 'runtimes\win-x64\native\WebView2Loader.dll'
$references = @(
    (Join-Path $wpf 'PresentationCore.dll'),
    (Join-Path $wpf 'PresentationFramework.dll'),
    (Join-Path $wpf 'WindowsBase.dll'),
    (Join-Path $framework 'System.Xaml.dll'),
    (Join-Path $framework 'System.Drawing.dll'),
    (Join-Path $lib 'Microsoft.Web.WebView2.Core.dll'),
    (Join-Path $lib 'Microsoft.Web.WebView2.Wpf.dll')
)
foreach ($file in @($compiler, $loader) + $references) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing build dependency: $file" }
}
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$out = Join-Path $OutputDirectory 'LilaAvatarHost.exe'
$args = @('/nologo','/target:winexe','/platform:x64',("/out:" + $out))
$args += $references | ForEach-Object { "/reference:$_" }
$args += (Join-Path $PSScriptRoot 'AvatarHost.cs')
& $compiler @args
if ($LASTEXITCODE) { throw 'Avatar host compilation failed.' }
Copy-Item -LiteralPath (Join-Path $lib 'Microsoft.Web.WebView2.Core.dll'),(Join-Path $lib 'Microsoft.Web.WebView2.Wpf.dll'),$loader -Destination $OutputDirectory
Write-Output $out
Copy-Item -LiteralPath (Join-Path $WebViewSdkDirectory 'LICENSE.txt'),(Join-Path $WebViewSdkDirectory 'NOTICE.txt') -Destination $OutputDirectory
