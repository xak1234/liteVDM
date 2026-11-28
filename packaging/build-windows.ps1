[CmdletBinding()]
param(
    [string]$Python = 'python',
    [string]$OutputDirectory = (Join-Path $PSScriptRoot '..\dist')
)
$ErrorActionPreference = 'Stop'
$source = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$destination = [IO.Path]::GetFullPath($OutputDirectory)
$work = Join-Path ([IO.Path]::GetTempPath()) ('liteVDM-build-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($work)
[void][IO.Directory]::CreateDirectory($destination)
try {
    # Dynamic COM wrappers must be importable in a frozen one-file application.
    & $Python -c "from comtypes.client import GetModule; GetModule('UIAutomationCore.dll')"
    if ($LASTEXITCODE) { throw 'Generating the Windows UI Automation bindings failed' }
    $notices = Join-Path $destination 'THIRD-PARTY-NOTICES.txt'
    & $Python (Join-Path $PSScriptRoot 'notices.py') $notices
    if ($LASTEXITCODE) { throw 'Collecting distribution notices failed' }
    $options = @(
        '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed', '--noupx',
        '--version-file', (Join-Path $PSScriptRoot 'windows-version.txt'),
        '--name', 'liteVDM-windows-x64', '--distpath', $destination,
        '--workpath', (Join-Path $work 'objects'), '--specpath', $work, '--paths', $source,
        '--collect-submodules', 'comtypes.gen', '--hidden-import', 'comtypes.client.dynamic',
        '--add-data', ($notices + ';.'), '--add-data', ((Join-Path $source 'LICENSE') + ';.'),
        (Join-Path $source 'vdm.py')
    )
    & $Python @options
    if ($LASTEXITCODE) { throw 'Building the standalone Windows executable failed' }
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force
}
