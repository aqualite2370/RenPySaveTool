$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $taskRoot
$releaseVersion = (Get-Content -LiteralPath 'package.json' -Raw | ConvertFrom-Json).version
$installer = Join-Path $taskRoot "src-tauri/target/release/bundle/nsis/Ren'Py 存档工具_${releaseVersion}_x64-setup.exe"
python -m pip install -r core/requirements.txt --quiet
if ($LASTEXITCODE -ne 0) { throw 'Python dependencies failed' }
New-Item -ItemType Directory -Path 'src-tauri/binaries' -Force | Out-Null
python -m PyInstaller --noconfirm --onefile --name renpy-save-core --distpath src-tauri/binaries --workpath build/core --specpath build --paths core/third_party/unrpyc --hidden-import unrpyc --hidden-import deobfuscate --collect-submodules decompiler --hidden-import ecdsa core/renpy_core.py
if ($LASTEXITCODE -ne 0) { throw 'Core packaging failed' }
$env:CARGO_HOME = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.cargo'
npm run tauri -- build
if ($LASTEXITCODE -ne 0) {
  $nsisRoot = Join-Path $taskRoot 'src-tauri/target/release/nsis/x64'
  $nsisHelper = Join-Path $nsisRoot 'utils.nsh'
  if (-not (Test-Path -LiteralPath $nsisHelper)) { throw 'Desktop build failed' }
  python scripts/patch_nsis.py $nsisHelper
  if ($LASTEXITCODE -ne 0) { throw 'Desktop build failed' }
  $nsisCompiler = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'tauri/NSIS/makensis.exe'
  Push-Location -LiteralPath $nsisRoot
  try { & $nsisCompiler /V2 /INPUTCHARSET UTF8 'installer.nsi' }
  finally { Pop-Location }
  if ($LASTEXITCODE -ne 0) { throw 'Installer packaging failed' }
  New-Item -ItemType Directory -Path (Split-Path -Parent $installer) -Force | Out-Null
  Copy-Item -LiteralPath (Join-Path $nsisRoot 'nsis-output.exe') -Destination $installer -Force
}
python scripts/collect_release.py
if ($LASTEXITCODE -ne 0) { throw 'Release collection failed' }
