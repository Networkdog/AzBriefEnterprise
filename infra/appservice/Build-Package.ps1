<#
.SYNOPSIS
  Builds the offline Azure App Service (Linux) ZIP package (including triggered WebJob + vendored Linux wheels)
  and the single-archive KT customer deployment kits (`azbrief-customer-kit.zip` + `shared-mail-logicapp-kit.zip`).
#>
[CmdletBinding()]
param(
  [string]$OutputPath = '',
  [ValidateSet('3.12', '3.13', '3.14')]
  [string]$PythonVersion = $(if ($env:PYTHON_VERSION) { $env:PYTHON_VERSION } else { '3.12' }),
  [string]$PythonExecutable = $(if ($env:PYTHON) { $env:PYTHON } else { 'python' }),
  [string]$DispatcherSchedule = '0 */5 * * * *',
  [switch]$OryxBuild,
  [switch]$IncludeDeployKit
)

$ErrorActionPreference = 'Stop'
$appSlug = 'azbrief'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$venvPython = Join-Path $repoRoot '.venv\Scripts\python.exe'
if ((-not $PSBoundParameters.ContainsKey('PythonExecutable')) -and (-not $env:PYTHON) -and (Test-Path $venvPython)) {
  $PythonExecutable = $venvPython
}

if (-not $OutputPath) {
  $OutputPath = Join-Path $repoRoot "artifacts\appservice\$appSlug.zip"
} else {
  $OutputPath = [IO.Path]::GetFullPath($OutputPath)
}

# Keep appservice/startup.sh and infra/appservice/startup.sh LF-normalized and synchronized
$startupLf = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'startup.sh')).Replace("`r`n", "`n").Replace("`r", "`n")
[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'startup.sh'), $startupLf, (New-Object Text.UTF8Encoding($false)))
[IO.File]::WriteAllText((Join-Path $repoRoot 'appservice\startup.sh'), $startupLf, (New-Object Text.UTF8Encoding($false)))

$outDir = Split-Path $OutputPath -Parent
if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Path $outDir -Force | Out-Null }
if (Test-Path $OutputPath) { Remove-Item $OutputPath -Force }

Write-Host "[1/3] Building AzBrief App Service + WebJob ZIP (Python $PythonVersion, OryxBuild=$([bool]$OryxBuild))..." -ForegroundColor Cyan
$pkgArgs = @(
  '-m', 'scripts.package_appservice',
  '--output', $OutputPath,
  '--dispatcher-schedule', $DispatcherSchedule,
  '--python-version', $PythonVersion
)
if (-not $OryxBuild) {
  $pkgArgs += '--vendor-dependencies'
}
Push-Location $repoRoot
try {
  & $PythonExecutable @pkgArgs
  if ($LASTEXITCODE -ne 0) { throw 'package_appservice failed.' }
} finally {
  Pop-Location
}

$hashValue = (Get-FileHash -Path $OutputPath -Algorithm SHA256).Hash.ToLowerInvariant()
$shaFile = "$OutputPath.sha256"
$leafName = Split-Path $OutputPath -Leaf
[IO.File]::WriteAllText($shaFile, "$hashValue  $leafName`n", (New-Object Text.UTF8Encoding($false)))
$sizeMb = [math]::Round((Get-Item $OutputPath).Length / 1MB, 2)
Write-Host "[2/3] Package ready: $OutputPath ($sizeMb MB, sha256=$($hashValue.Substring(0, 12))...)" -ForegroundColor Green

if ($IncludeDeployKit) {
  Write-Host '[3/3] Building pre-compiled ARM JSON and KT customer deployment kits...' -ForegroundColor Cyan
  $bicepMain = Join-Path $PSScriptRoot 'main.bicep'
  $compiledArm = Join-Path $PSScriptRoot 'azuredeploy.json'
  $compiledMainJson = Join-Path $PSScriptRoot 'main.json'
  if (Get-Command az -ErrorAction SilentlyContinue) {
    & az bicep build --file $bicepMain --outfile $compiledArm 2>$null
    if ($LASTEXITCODE -ne 0 -and -not (Test-Path $compiledArm)) {
      throw 'Failed to compile main.bicep to azuredeploy.json.'
    }
    Copy-Item $compiledArm $compiledMainJson -Force
  } elseif (-not (Test-Path $compiledArm)) {
    throw 'azuredeploy.json is missing and Azure CLI (az bicep) is unavailable.'
  }

  $promptAgentsJson = Join-Path $PSScriptRoot 'foundry-prompt-agents.json'
  $hostedSourcePkg = Join-Path $outDir "$appSlug-hosted-source.pkg"
  Push-Location $repoRoot
  try {
    & $PythonExecutable -m scripts.export_foundry_kit_assets --prompt-json $promptAgentsJson --hosted-zip $hostedSourcePkg
    if ($LASTEXITCODE -ne 0) { throw 'export_foundry_kit_assets failed.' }
  } finally {
    Pop-Location
  }
  Copy-Item (Join-Path $repoRoot 'scripts\recreate_kt_foundry.ps1') (Join-Path $PSScriptRoot 'Recreate-KtFoundry.ps1') -Force

  $kitZip = Join-Path $outDir "$appSlug-customer-kit.zip"
  $kitStage = Join-Path $outDir 'customer-kit-stage'
  if (Test-Path $kitStage) { Remove-Item $kitStage -Recurse -Force }
  New-Item -ItemType Directory -Path $kitStage -Force | Out-Null
  Copy-Item $OutputPath (Join-Path $kitStage "$appSlug.zip") -Force
  [IO.File]::WriteAllText((Join-Path $kitStage "$appSlug.zip.sha256"), "$hashValue  $appSlug.zip`n", (New-Object Text.UTF8Encoding($false)))
  Copy-Item $hostedSourcePkg (Join-Path $kitStage "$appSlug-hosted-source.pkg") -Force
  Copy-Item (Join-Path $repoRoot 'scripts\recreate_kt_foundry.ps1') (Join-Path $kitStage 'recreate_kt_foundry.ps1') -Force

  foreach ($kitFile in @(
    'Deploy-AppService.ps1',
    'Recreate-KtFoundry.ps1',
    'foundry-prompt-agents.json',
    'deploy-appservice.sh',
    'deploy.config.example.json',
    'azuredeploy.json',
    'main.bicep',
    'shared-private-endpoints.bicep',
    'storage-setup.bicep',
    'keyvault-setup.bicep',
    'CUSTOMER_DEPLOY_KO.md'
  )) {
    $srcPath = Join-Path $PSScriptRoot $kitFile
    if (-not (Test-Path $srcPath)) { continue }
    if ($kitFile.EndsWith('.sh')) {
      $lfContent = [IO.File]::ReadAllText($srcPath).Replace("`r`n", "`n").Replace("`r", "`n")
      [IO.File]::WriteAllText((Join-Path $kitStage $kitFile), $lfContent, (New-Object Text.UTF8Encoding($false)))
    } else {
      Copy-Item $srcPath (Join-Path $kitStage $kitFile) -Force
    }
  }

  if (Test-Path $kitZip) { Remove-Item $kitZip -Force }
  & $PythonExecutable -c "
import pathlib, time, zipfile
stage = pathlib.Path(r'$kitStage')
out = pathlib.Path(r'$kitZip')
now_utc = time.gmtime()[:6]
with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
    for item in sorted(stage.rglob('*')):
        if item.is_file():
            arcname = item.relative_to(stage).as_posix()
            info = zipfile.ZipInfo(arcname, date_time=now_utc)
            info.create_system = 3
            info.external_attr = (0o100755 if arcname.endswith('.sh') else 0o100644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, item.read_bytes())
"
  Remove-Item $kitStage -Recurse -Force
  Write-Host "Customer deployment kit ready: $kitZip" -ForegroundColor Green

  # Also build the standalone shared KT Email Relay Logic App kit
  $logicRoot = Join-Path $repoRoot 'logicapp'
  if (Test-Path (Join-Path $logicRoot 'infra\main.bicep')) {
    if (Get-Command az -ErrorAction SilentlyContinue) {
      & az bicep build --file (Join-Path $logicRoot 'infra\main.bicep') --outfile (Join-Path $logicRoot 'infra\azuredeploy.json') 2>$null
    }
    $logicKitZip = Join-Path $outDir 'shared-mail-logicapp-kit.zip'
    if (Test-Path $logicKitZip) { Remove-Item $logicKitZip -Force }
    & $PythonExecutable -c "
import hashlib, io, pathlib, time, zipfile
logic_root = pathlib.Path(r'$logicRoot')
out = pathlib.Path(r'$logicKitZip')
now_utc = time.gmtime()[:6]

wf_buf = io.BytesIO()
with zipfile.ZipFile(wf_buf, 'w', compression=zipfile.ZIP_DEFLATED) as wz:
    for rel in ('host.json', 'connections.json', 'send-mail/workflow.json'):
        info = zipfile.ZipInfo(rel, date_time=now_utc)
        info.create_system = 3
        info.external_attr = 0o100644 << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        wz.writestr(info, (logic_root / rel).read_bytes())
wf_bytes = wf_buf.getvalue()
wf_sha = hashlib.sha256(wf_bytes).hexdigest().lower()

with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED) as kz:
    for arc, data, mode in [
        ('shared-mail-logicapp.zip', wf_bytes, 0o100644),
        ('shared-mail-logicapp.zip.sha256', f'{wf_sha}  shared-mail-logicapp.zip\n'.encode('utf-8'), 0o100644),
        ('README.md', (logic_root / 'README.md').read_bytes(), 0o100644),
        ('host.json', (logic_root / 'host.json').read_bytes(), 0o100644),
        ('connections.json', (logic_root / 'connections.json').read_bytes(), 0o100644),
        ('send-mail/workflow.json', (logic_root / 'send-mail/workflow.json').read_bytes(), 0o100644),
        ('Deploy-MailLogicApp.ps1', (logic_root / 'infra/Deploy-MailLogicApp.ps1').read_bytes(), 0o100644),
        ('deploy_mail_logicapp.ps1', (logic_root / 'infra/Deploy-MailLogicApp.ps1').read_bytes(), 0o100644),
        ('deploy-mail-logicapp.sh', (logic_root / 'infra/deploy-mail-logicapp.sh').read_bytes().replace(b'\r\n', b'\n'), 0o100755),
        ('deploy.mail-logicapp.example.json', (logic_root / 'infra/deploy.mail-logicapp.example.json').read_bytes(), 0o100644),
        ('main.bicep', (logic_root / 'infra/main.bicep').read_bytes(), 0o100644),
        ('azuredeploy.json', (logic_root / 'infra/azuredeploy.json').read_bytes(), 0o100644),
    ]:
        zi = zipfile.ZipInfo(arc, date_time=now_utc)
        zi.create_system = 3
        zi.external_attr = mode << 16
        zi.compress_type = zipfile.ZIP_DEFLATED
        kz.writestr(zi, data)
"
    Write-Host "Shared Mail Logic App kit ready: $logicKitZip" -ForegroundColor Green
  }
}
