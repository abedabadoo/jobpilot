param(
    [string]$SourceRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$BuildPython = '',
    [string]$WorkRoot = ''
)
$ErrorActionPreference = 'Stop'
$SourceRoot = [IO.Path]::GetFullPath($SourceRoot)
if (-not $WorkRoot) { $WorkRoot = Join-Path $SourceRoot 'build' }
if (-not $BuildPython) { $BuildPython = Join-Path $SourceRoot '.venv\Scripts\python.exe' }
$WorkRoot = [IO.Path]::GetFullPath($WorkRoot)
if (-not (Test-Path -LiteralPath $BuildPython)) { throw "Build Python missing: $BuildPython" }
$distRoot = Join-Path $WorkRoot 'desktop-dist'
$buildRoot = Join-Path $WorkRoot 'desktop-build'
$specRoot = Join-Path $WorkRoot 'desktop-spec'
New-Item -ItemType Directory -Path $distRoot,$buildRoot,$specRoot -Force | Out-Null
$env:PYINSTALLER_CONFIG_DIR = Join-Path $WorkRoot 'pyinstaller-cache'
$arguments = @('-m','PyInstaller','--noconfirm','--clean','--onedir','--windowed','--name','JobPilot',
    '--distpath',$distRoot,'--workpath',$buildRoot,'--specpath',$specRoot,
    '--collect-all','webview','--collect-all','pystray','--collect-all','clr_loader','--collect-all','pythonnet',
    '--collect-all','resumeforge','--collect-all','pypdfium2',
    '--exclude-module','jobpilot.browser','--exclude-module','jobpilot.documents',
    '--exclude-module','jobpilot.interventions','--exclude-module','jobpilot.remote',
    '--exclude-module','jobpilot.remote_auth','--exclude-module','jobpilot.remote_gateway',
    '--exclude-module','jobpilot.remote_notifications','--exclude-module','jobpilot.remote_runtime',
    '--exclude-module','pytest','--exclude-module','_pytest','--exclude-module','pygments',
    '--exclude-module','qrcode',
    '--exclude-module','resumeforge.server','--exclude-module','resumeforge.cli',
    '--exclude-module','resumeforge.mac_updates','--exclude-module','resumeforge.windows_updates',
    '--hidden-import','PySide6.QtCore','--hidden-import','PySide6.QtGui','--hidden-import','PySide6.QtWidgets',
    '--hidden-import','PySide6.QtNetwork',
    '--hidden-import','pystray._win32','--icon',(Join-Path $SourceRoot 'assets\jobpilot.ico'),(Join-Path $SourceRoot 'launcher.py'))
& $BuildPython @arguments
if ($LASTEXITCODE -ne 0) { throw "Executable build failed with exit code $LASTEXITCODE" }
$built = Join-Path $distRoot 'JobPilot'
# Qt6Core needs the Windows ICU API. PyInstaller can pick up a third-party
# icuuc.dll from PATH (for example Poppler), which shadows the system DLL.
$conflictingIcu = Join-Path $built '_internal\icuuc.dll'
if (Test-Path -LiteralPath $conflictingIcu) {
    $buildPath = [IO.Path]::GetFullPath($built).TrimEnd([IO.Path]::DirectorySeparatorChar)
    $icuPath = (Resolve-Path -LiteralPath $conflictingIcu).Path
    if (-not $icuPath.StartsWith($buildPath + [IO.Path]::DirectorySeparatorChar,
                                  [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Refusing to remove an ICU DLL outside the build output.'
    }
    Remove-Item -LiteralPath $conflictingIcu -Force
}
Write-Output "Built: $(Join-Path $built 'JobPilot.exe')"
