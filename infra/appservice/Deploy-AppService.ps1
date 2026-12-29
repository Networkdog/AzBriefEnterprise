<#
.SYNOPSIS
  KT Landing Zone & Shared MSP Infrastructure - Contributor-only, zero-Storage-write, idempotent/resumable
  Azure App Service (Linux) deployment script for AzBrief Enterprise.
#>
[CmdletBinding()]
param(
  [string]$ConfigFile,
  [string]$Name,
  [string]$ResourceGroup,
  [string]$Location,
  [string]$SubscriptionId,
  [string]$AppServicePlan,
  [string]$AppServicePlanResourceGroup,
  [string]$AppServicePlanSku = 'P0v3',
  [string]$ManagedIdentityName = '',
  [string]$ExistingManagedIdentity = '',
  [string]$ManagedIdentityResourceGroup = '',
  [string]$KeyVaultName,
  [string]$KeyVaultResourceGroup,
  [string]$StorageAccountName,
  [string]$StorageAccountResourceGroup,
  [string]$LogAnalyticsWorkspace,
  [string]$LogAnalyticsWorkspaceResourceGroup,
  [string]$StorageNamespace,
  [ValidateSet('Disabled', 'Enabled')][string]$WebAppPublicNetworkAccess = 'Disabled',
  [string[]]$AllowedIpCidrs = @(),
  [switch]$WhatIfPreview,
  [string[]]$TargetSubscriptionIds = @(),
  [string]$FoundryEndpoint = '',
  [string]$FoundryModelDeployment = 'gpt-6-luna',
  [string]$ScheduleCronExpression = '0 2 * * *',
  [bool]$EnableMail = $false,
  [string]$EmailSenderAddress = '',
  [string]$EmailRecipientAddress = '',
  [string]$MailLogicAppSecretName = '',
  [string]$VnetIntegrationSubnetId,
  [string]$VnetIntegrationSubnetName = '',
  [string]$VnetIntegrationSubnetPrefix = '',
  [bool]$VnetRouteAllEnabled = $true,
  [string]$PrivateEndpointSubnetId,
  [string]$PrivateEndpointResourceGroup,
  [bool]$EnableWebAppPrivateEndpoint = $true,
  [bool]$CreateMissingSharedPrivateEndpoints = $true,
  [ValidateSet('3.12', '3.13', '3.14')][string]$PythonVersion = '3.12',
  [ValidateSet('password', 'entra')][string]$AuthProvider = 'password',
  [bool]$UseKeyVaultSecret = $false,
  [string]$AdminUsername = 'admin',
  [string]$AdminPasswordHash,
  [securestring]$AdminPassword,
  [switch]$RotateAdminPassword,
  [string]$EntraTenantId,
  [string]$EntraClientId,
  [string[]]$OperatorObjectIds = @(),
  [switch]$OryxBuild,
  [switch]$DisablePrivateNetworking,
  [switch]$NoWaitHealth,
  [string]$PackagePath,
  [switch]$SkipBuild,
  [switch]$AssignRoleAssignments,
  [switch]$SkipRoleAssignments,
  [switch]$AllowLabSimulation,
  [hashtable]$Tags = @{}
)

$ErrorActionPreference = 'Stop'
$appSlug = 'azbrief'
$initialPasswordHash = 'pbkdf2_sha256:600000:0505ade079a8a3dabbe87ed5811e57b0:d722e986d4b1494fe3a52cac14a785a4d705238437d31cb462eb8f357b57e475'  # admin / password
$parentDir = Split-Path -Parent $PSScriptRoot
$candidateRoot = if ($parentDir) { Split-Path -Parent $parentDir } else { $null }
$repoRoot = if ($candidateRoot -and (Test-Path $candidateRoot) -and ((Test-Path (Join-Path $candidateRoot 'pyproject.toml')) -or (Test-Path (Join-Path $candidateRoot 'requirements.txt')))) {
  (Resolve-Path $candidateRoot).Path
} else {
  $null
}
$tempFiles = New-Object System.Collections.Generic.List[string]

function Write-Step([string]$Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }

function ConvertTo-Ipv4Int64([string]$Ip) {
  $o = $Ip.Trim().Split('.')
  return ([int64][int]$o[0] -shl 24) -bor ([int64][int]$o[1] -shl 16) -bor ([int64][int]$o[2] -shl 8) -bor ([int64][int]$o[3])
}

function ConvertFrom-Ipv4Int64([int64]$Val) {
  return "$(($Val -shr 24) -band 255).$(($Val -shr 16) -band 255).$(($Val -shr 8) -band 255).$($Val -band 255)"
}

function Get-CidrRangeInt64([string]$Cidr) {
  if ([string]::IsNullOrWhiteSpace($Cidr) -or $Cidr -notmatch '^(\d+\.\d+\.\d+\.\d+)/(\d+)$') { return $null }
  $ipVal = ConvertTo-Ipv4Int64 $Matches[1]
  $pfx = [int]$Matches[2]
  if ($pfx -lt 8 -or $pfx -gt 32) { return $null }
  $size = [int64]1 -shl (32 - $pfx)
  $start = $ipVal -band (-bnot ($size - 1))
  return @{ Start = $start; End = ($start + $size - 1); Prefix = $pfx }
}

function Find-NextFree27Cidr([object]$VnetObj) {
  $usedRanges = @()
  foreach ($s in @($VnetObj.subnets)) {
    $pfxs = @()
    if ($s.addressPrefix) { $pfxs += [string]$s.addressPrefix }
    if ($s.addressPrefixes) { $pfxs += @($s.addressPrefixes | ForEach-Object { [string]$_ }) }
    foreach ($p in $pfxs) {
      $r = Get-CidrRangeInt64 $p
      if ($r) { $usedRanges += $r }
    }
  }
  foreach ($space in @($VnetObj.addressSpace.addressPrefixes | ForEach-Object { [string]$_ })) {
    $spRange = Get-CidrRangeInt64 $space
    if (-not $spRange -or $spRange.Prefix -gt 27) { continue }
    for ($cand = $spRange.Start; ($cand + 31) -le $spRange.End; $cand += 32) {
      $candEnd = $cand + 31
      $overlaps = $false
      foreach ($u in $usedRanges) {
        if (($cand -le $u.End) -and ($candEnd -ge $u.Start)) { $overlaps = $true; break }
      }
      if (-not $overlaps) { return "$(ConvertFrom-Ipv4Int64 $cand)/27" }
    }
  }
  return ''
}

function Get-NextVnetIntegrationSubnetName([object]$VnetObj) {
  $existingNames = @($VnetObj.subnets | ForEach-Object { [string]$_.name })
  $stem = 'sbn-az01-og084902-cloudwiz-msp-app'
  $maxIdx = 0
  foreach ($s in @($VnetObj.subnets)) {
    $hasWebDel = @($s.delegations | Where-Object { $_.serviceName -eq 'Microsoft.Web/serverFarms' }).Count -gt 0
    if ($hasWebDel -and $s.name -notmatch 'logic' -and $s.name -match '^(.*)-(\d{2})$') {
      $stem = $Matches[1]
      $idxVal = [int]$Matches[2]
      if ($idxVal -gt $maxIdx) { $maxIdx = $idxVal }
    }
  }
  if ($VnetObj.name -notlike '*cloudwiz-msp*' -and $stem -eq 'sbn-az01-og084902-cloudwiz-msp-app') {
    $stem = "sbn-$($VnetObj.name -replace '^vnet-','')-app"
  }
  for ($n = [math]::Max(1, $maxIdx + 1); $n -le 99; $n++) {
    $candName = '{0}-{1:D2}' -f $stem, $n
    if ($existingNames -notcontains $candName) { return $candName }
  }
  return "$stem-$(Get-Random -Minimum 100 -Maximum 999)"
}

function Test-PasswordHashFormat([string]$Value) {
  if ([string]::IsNullOrWhiteSpace($Value)) { return $false }
  $trimmed = $Value.Trim()
  return ($trimmed -match '^pbkdf2_sha256:\d+:[0-9a-fA-F]{32,}:[0-9a-fA-F]{64,}$') -or ($trimmed -match '^scrypt:\d+:\d+:\d+:[A-Za-z0-9_-]{20,}:[A-Za-z0-9_-]{40,}$')
}

function New-Pbkdf2PasswordHash([string]$Plaintext, [int]$Iterations = 600000) {
  $salt = New-Object byte[] 16
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($salt)
  $pbkdf2 = New-Object Security.Cryptography.Rfc2898DeriveBytes($Plaintext, $salt, $Iterations, [Security.Cryptography.HashAlgorithmName]::SHA256)
  $dk = $pbkdf2.GetBytes(32)
  $saltHex = ([BitConverter]::ToString($salt) -replace '-', '').ToLowerInvariant()
  $dkHex = ([BitConverter]::ToString($dk) -replace '-', '').ToLowerInvariant()
  return "pbkdf2_sha256:${Iterations}:${saltHex}:${dkHex}"
}

function New-TempFile([string]$Content) {
  $path = [IO.Path]::GetTempFileName()
  [IO.File]::WriteAllText($path, $Content, (New-Object Text.UTF8Encoding($false)))
  $tempFiles.Add($path)
  return $path
}

function Invoke-Az {
  $allowFailure = $args -contains '-AllowFailure'
  $azArguments = @($args | Where-Object { $_ -ne '-AllowFailure' })
  $errFile = [IO.Path]::GetTempFileName()
  $previousPreference = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    $stdout = & az @azArguments 2>$errFile
    $code = $LASTEXITCODE
    $stderr = (Get-Content $errFile -Raw -ErrorAction SilentlyContinue)
  } finally {
    $ErrorActionPreference = $previousPreference
    Remove-Item $errFile -ErrorAction SilentlyContinue
  }
  if ($code -ne 0) {
    if ($allowFailure) { return $null }
    throw "az $($azArguments -join ' ') failed (exit $code): $stderr"
  }
  return ($stdout -join "`n")
}

function Invoke-AzJson {
  $text = Invoke-Az @args -o json
  if ([string]::IsNullOrWhiteSpace($text)) { return $null }
  return ($text | ConvertFrom-Json) | ForEach-Object { $_ }
}

function Get-StableApiVersion([string]$TypeOrId) {
  $lower = $TypeOrId.ToLowerInvariant()
  if ($lower -match 'microsoft\.storage/storageaccounts') { return '2025-06-01' }
  if ($lower -match 'microsoft\.keyvault/vaults') { return '2023-07-01' }
  if ($lower -match 'microsoft\.managedidentity/userassignedidentities') { return '2023-01-31' }
  if ($lower -match 'microsoft\.web/') { return '2023-12-01' }
  if ($lower -match 'microsoft\.network/privateendpoints') { return '2024-05-01' }
  if ($lower -match 'microsoft\.operationalinsights/workspaces') { return '2023-09-01' }
  return ''
}

function Resolve-ResourceId([string]$Value, [string]$Type, [string]$Group) {
  if ([string]::IsNullOrWhiteSpace($Value)) { return '' }
  if ($Value -like '/subscriptions/*') { return $Value.Trim() }
  if ($Group) {
    $apiVer = Get-StableApiVersion $Type
    $extra = if ($apiVer) { @('--api-version', $apiVer) } else { @() }
    $id = Invoke-Az resource show -g $Group -n $Value --resource-type $Type @extra --query id -o tsv -AllowFailure
    if ($id) { return $id.Trim() }
    throw "$Type '$Value' was not found in resource group '$Group'."
  }
  $found = @(Invoke-AzJson resource list --name $Value --resource-type $Type | Where-Object { $_.name -eq $Value })
  if ($found.Count -eq 0) { throw "$Type '$Value' was not found in subscription '$subscription'." }
  if ($found.Count -gt 1) { throw "$Type '$Value' exists in multiple resource groups. Specify its resource group or full ARM ID." }
  return $found[0].id
}

function Wait-ActiveGroupDeployments([string]$GroupName, [string]$Prefix) {
  $exists = Invoke-Az group exists -n $GroupName -AllowFailure
  if (-not $exists -or $exists.Trim() -ne 'true') { return }
  for ($w = 1; $w -le 60; $w++) {
    $running = @(Invoke-AzJson deployment group list -g $GroupName -AllowFailure | Where-Object {
      $_.name -like "$Prefix*" -and $_.properties.provisioningState -in @('Running', 'Accepted', 'Deleting')
    })
    if ($running.Count -eq 0) { return }
    if ($w -eq 1) {
      Write-Host "    Waiting for previous in-progress ARM deployment(s) in '$GroupName' ($($running.name -join ', ')) to settle..." -ForegroundColor Yellow
    }
    Start-Sleep -Seconds 10
  }
}

# ConvertFrom-Json turns ISO dates into DateTime, which would come back in another format.
function ConvertTo-TagValue($Value) {
  if ($Value -is [datetime]) { return $Value.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
  return [string]$Value
}

function Normalize-Location([string]$Value) { return ($Value -replace '\s', '').ToLowerInvariant() }

# App settings are text. Everything else in the configuration file is written as JSON.
function ConvertTo-AppSettings($Obj) {
  $result = @{}
  if ($Obj) {
    foreach ($p in $Obj.PSObject.Properties) {
      $result[$p.Name] = if ($p.Value -is [string]) { $p.Value } else { ConvertTo-Json -InputObject $p.Value -Depth 8 -Compress }
    }
  }
  return $result
}

function Get-ConfigProp($Obj, [string]$PropName) {
  if ($null -eq $Obj) { return $null }
  $prop = $Obj.PSObject.Properties[$PropName]
  if ($null -eq $prop) { return $null }
  return $prop.Value
}

# Waits until the new version runs, and says how that was confirmed. The app knows best, but this network
# may not be allowed to open it. ARM answers everywhere; it only keeps reporting a failure when the version
# before this one was broken. ('az webapp show --query state' stays 'Running' even while the app crashes.)
function Wait-AppStart([string]$StatusUrl, [string]$HealthUrl, [datetime]$DeployedAt, [string[]]$ResolveArgs, [int]$Minutes = 12) {
  $deadline = [DateTime]::UtcNow.AddMinutes($Minutes)
  $silent = 0
  $settled = 0
  while ($true) {
    $answer = (& $curlCmd -4 -s -w '%{http_code}' --connect-timeout 8 --max-time 30 @ResolveArgs $HealthUrl 2>$null) -join ''
    $code = if ($answer -match '(\d{3})$') { $Matches[1] } else { '000' }
    # The previous version goes on answering until the new one is up, or has failed for a while.
    if ($code -eq '200' -and $answer -match '"started_at":"([^"]+)"' -and ([datetime]$Matches[1]).ToUniversalTime() -gt $DeployedAt) {
      return 'the new version answers on /api/health'
    }
    # 403 or no connection comes from the network, not from the app.
    $appAnswers = $code -notin @('403', '000')

    $props = Get-ConfigProp (Invoke-AzJson rest --method get --url $StatusUrl -AllowFailure) 'properties'
    $status = [string](Get-ConfigProp $props 'status')
    $silent = if ($status) { 0 } else { $silent + 1 }
    $settled = if ($status -in @('RuntimeSuccessful', 'RuntimeFailed', 'BuildFailed', 'BuildAborted', 'TimedOut')) { $settled + 1 } else { 0 }
    if ($settled -ge 5 -or ($settled -gt 0 -and -not $appAnswers)) { break }
    if ($silent -ge 5 -and -not $appAnswers) { return 'unverified' }
    if ([DateTime]::UtcNow -ge $deadline) { break }
    Start-Sleep -Seconds 8
  }
  if ($status -eq 'RuntimeSuccessful' -and ($code -eq '200' -or -not $appAnswers)) { return 'confirmed by the platform' }

  $details = @(Get-ConfigProp $props 'errors' | Where-Object { $_ } | ForEach-Object { [string](Get-ConfigProp $_ 'message') }) -join ' '
  $message = if ($status -eq 'RuntimeSuccessful') { "The app started, but $HealthUrl answers HTTP $code." }
    elseif ($settled -gt 0) { "The app did not start ($status). $details" }
    else { "The app did not start within $Minutes minutes." }
  if ($settled -gt 0 -and -not $appAnswers) {
    $message += "`nIf the version before this one was broken, this can be wrong: HTTP 200 on $HealthUrl from an allowed network proves that the app runs."
  }
  throw "$message`nRead the log: az webapp log tail -g $ResourceGroup -n $Name. In Log Analytics: AppServiceConsoleLogs | where _ResourceId endswith '/sites/$Name' | order by TimeGenerated desc"
}

# App Service keeps a Key Vault reference that it could not read for 24 hours, even over a restart, and a
# new role takes minutes to apply. The app restarts by itself once a refresh brings another value.
function Wait-VaultReferences([string]$RefreshUrl) {
  for ($try = 1; $try -le 20; $try++) {
    if ($try -gt 1) { Start-Sleep -Seconds 30 }
    $answer = Invoke-AzJson rest --method post --url $RefreshUrl -AllowFailure
    $failed = @(Get-ConfigProp $answer 'value' | Where-Object { $_ -and $_.properties.status -ne 'Resolved' })
    # Waiting does not help when the secret itself is missing.
    if ($answer -and -not ($failed | Where-Object { $_.properties.status -notmatch 'NotFound|InvalidSyntax' })) { break }
  }
  foreach ($item in $failed) { Write-Warning "The app cannot read $($item.name): $($item.properties.status)" }
}

$restorePostChangeAccessPending = $false
$tempScmOpened = $false
$webAppId = ''
$permanentMainRules = @()
$permanentScmRules = @()

try {
  if (-not $ConfigFile) {
    $defaultCfg = Join-Path $PSScriptRoot 'deploy.config.json'
    $exampleCfg = Join-Path $PSScriptRoot 'deploy.config.example.json'
    if (Test-Path $defaultCfg) {
      $ConfigFile = $defaultCfg
    } elseif ((Test-Path $exampleCfg) -and (-not $Name -or -not $ResourceGroup)) {
      $ConfigFile = $exampleCfg
      Write-Host "    deploy.config.json not found; loading pre-filled defaults from deploy.config.example.json" -ForegroundColor Yellow
    }
  }
  if ($ConfigFile) {
    if (-not (Test-Path $ConfigFile)) { throw "Config file not found: $ConfigFile" }
    Write-Step "Loading configuration from '$ConfigFile'"
    $rawJson = (Get-Content -Path $ConfigFile -Encoding UTF8 | Where-Object { $_ -notmatch '^\s*//' }) -join "`n"
    $cfg = $rawJson | ConvertFrom-Json
    $sharedRgCfg = Get-ConfigProp $cfg 'sharedResourceGroup'
    if (-not $PSBoundParameters.ContainsKey('SubscriptionId') -and (Get-ConfigProp $cfg 'subscriptionId')) { $SubscriptionId = [string](Get-ConfigProp $cfg 'subscriptionId') }
    if (-not $PSBoundParameters.ContainsKey('ResourceGroup') -and (Get-ConfigProp $cfg 'resourceGroup')) { $ResourceGroup = [string](Get-ConfigProp $cfg 'resourceGroup') }
    if (-not $PSBoundParameters.ContainsKey('Location') -and (Get-ConfigProp $cfg 'location')) { $Location = [string](Get-ConfigProp $cfg 'location') }
    if (-not $PSBoundParameters.ContainsKey('Name')) {
      $cfgName = Get-ConfigProp $cfg 'webAppName'
      if (-not $cfgName) { $cfgName = Get-ConfigProp $cfg 'name' }
      if ($cfgName) { $Name = [string]$cfgName }
    }
    if (-not $PSBoundParameters.ContainsKey('WebAppPublicNetworkAccess') -and (Get-ConfigProp $cfg 'webAppPublicNetworkAccess')) { $WebAppPublicNetworkAccess = [string](Get-ConfigProp $cfg 'webAppPublicNetworkAccess') }
    if (-not $PSBoundParameters.ContainsKey('AllowedIpCidrs') -and (Get-ConfigProp $cfg 'allowedIpCidrs')) { $AllowedIpCidrs = @((Get-ConfigProp $cfg 'allowedIpCidrs') | ForEach-Object { [string]$_ } | Where-Object { $_ }) }
    if (-not $PSBoundParameters.ContainsKey('PythonVersion') -and (Get-ConfigProp $cfg 'pythonVersion')) { $PythonVersion = [string](Get-ConfigProp $cfg 'pythonVersion') }
    if (-not $PSBoundParameters.ContainsKey('AppServicePlanSku') -and (Get-ConfigProp $cfg 'appServicePlanSku')) { $AppServicePlanSku = [string](Get-ConfigProp $cfg 'appServicePlanSku') }
    if (-not $PSBoundParameters.ContainsKey('AppServicePlan')) {
      $aspVal = Get-ConfigProp $cfg 'appServicePlan'; if (-not $aspVal) { $aspVal = Get-ConfigProp $cfg 'appServicePlanId' }
      if ($aspVal) { $AppServicePlan = [string]$aspVal }
    }
    if (-not $PSBoundParameters.ContainsKey('AppServicePlanResourceGroup')) {
      $aspRgVal = Get-ConfigProp $cfg 'appServicePlanResourceGroup'; if (-not $aspRgVal) { $aspRgVal = $sharedRgCfg }
      if ($aspRgVal) { $AppServicePlanResourceGroup = [string]$aspRgVal }
    }
    if (-not $PSBoundParameters.ContainsKey('ManagedIdentityName') -and (Get-ConfigProp $cfg 'managedIdentityName')) { $ManagedIdentityName = [string](Get-ConfigProp $cfg 'managedIdentityName') }
    if (-not $PSBoundParameters.ContainsKey('ExistingManagedIdentity')) {
      $miVal = Get-ConfigProp $cfg 'existingManagedIdentityId'; if (-not $miVal) { $miVal = Get-ConfigProp $cfg 'existingManagedIdentity' }
      if ($miVal) { $ExistingManagedIdentity = [string]$miVal }
    }
    if (-not $PSBoundParameters.ContainsKey('ManagedIdentityResourceGroup') -and (Get-ConfigProp $cfg 'managedIdentityResourceGroup')) { $ManagedIdentityResourceGroup = [string](Get-ConfigProp $cfg 'managedIdentityResourceGroup') }
    if (-not $PSBoundParameters.ContainsKey('StorageAccountName')) {
      $stVal = Get-ConfigProp $cfg 'storageAccount'; if (-not $stVal) { $stVal = Get-ConfigProp $cfg 'storageAccountName' }
      if ($stVal) { $StorageAccountName = [string]$stVal }
    }
    if (-not $PSBoundParameters.ContainsKey('StorageAccountResourceGroup')) {
      $stRgVal = Get-ConfigProp $cfg 'storageAccountResourceGroup'; if (-not $stRgVal) { $stRgVal = $sharedRgCfg }
      if ($stRgVal) { $StorageAccountResourceGroup = [string]$stRgVal }
    }
    if (-not $PSBoundParameters.ContainsKey('KeyVaultName')) {
      $kvVal = Get-ConfigProp $cfg 'keyVault'; if (-not $kvVal) { $kvVal = Get-ConfigProp $cfg 'keyVaultName' }
      if ($kvVal) { $KeyVaultName = [string]$kvVal }
    }
    if (-not $PSBoundParameters.ContainsKey('KeyVaultResourceGroup')) {
      $kvRgVal = Get-ConfigProp $cfg 'keyVaultResourceGroup'
      if ($kvRgVal) { $KeyVaultResourceGroup = [string]$kvRgVal }
    }
    if (-not $PSBoundParameters.ContainsKey('LogAnalyticsWorkspace')) {
      $lawVal = Get-ConfigProp $cfg 'logAnalyticsWorkspace'; if (-not $lawVal) { $lawVal = Get-ConfigProp $cfg 'logAnalyticsWorkspaceId' }
      if ($lawVal) { $LogAnalyticsWorkspace = [string]$lawVal }
    }
    if (-not $PSBoundParameters.ContainsKey('LogAnalyticsWorkspaceResourceGroup')) {
      $lawRgVal = Get-ConfigProp $cfg 'logAnalyticsWorkspaceResourceGroup'; if (-not $lawRgVal) { $lawRgVal = $sharedRgCfg }
      if ($lawRgVal) { $LogAnalyticsWorkspaceResourceGroup = [string]$lawRgVal }
    }
    if (-not $PSBoundParameters.ContainsKey('StorageNamespace') -and (Get-ConfigProp $cfg 'storageNamespace')) { $StorageNamespace = [string](Get-ConfigProp $cfg 'storageNamespace') }
    if (-not $PSBoundParameters.ContainsKey('VnetIntegrationSubnetId') -and (Get-ConfigProp $cfg 'vnetIntegrationSubnetId')) { $VnetIntegrationSubnetId = [string](Get-ConfigProp $cfg 'vnetIntegrationSubnetId') }
    if (-not $PSBoundParameters.ContainsKey('VnetIntegrationSubnetName') -and (Get-ConfigProp $cfg 'vnetIntegrationSubnetName')) { $VnetIntegrationSubnetName = [string](Get-ConfigProp $cfg 'vnetIntegrationSubnetName') }
    if (-not $PSBoundParameters.ContainsKey('VnetIntegrationSubnetPrefix') -and (Get-ConfigProp $cfg 'vnetIntegrationSubnetPrefix')) { $VnetIntegrationSubnetPrefix = [string](Get-ConfigProp $cfg 'vnetIntegrationSubnetPrefix') }
    if (-not $PSBoundParameters.ContainsKey('VnetRouteAllEnabled') -and $null -ne (Get-ConfigProp $cfg 'vnetRouteAllEnabled')) { $VnetRouteAllEnabled = [bool](Get-ConfigProp $cfg 'vnetRouteAllEnabled') }
    if (-not $PSBoundParameters.ContainsKey('PrivateEndpointSubnetId') -and (Get-ConfigProp $cfg 'privateEndpointSubnetId')) { $PrivateEndpointSubnetId = [string](Get-ConfigProp $cfg 'privateEndpointSubnetId') }
    if (-not $PSBoundParameters.ContainsKey('PrivateEndpointResourceGroup') -and (Get-ConfigProp $cfg 'privateEndpointResourceGroup')) { $PrivateEndpointResourceGroup = [string](Get-ConfigProp $cfg 'privateEndpointResourceGroup') }
    if (-not $PSBoundParameters.ContainsKey('EnableWebAppPrivateEndpoint') -and $null -ne (Get-ConfigProp $cfg 'enableWebAppPrivateEndpoint')) { $EnableWebAppPrivateEndpoint = [bool](Get-ConfigProp $cfg 'enableWebAppPrivateEndpoint') }
    if (-not $PSBoundParameters.ContainsKey('CreateMissingSharedPrivateEndpoints') -and $null -ne (Get-ConfigProp $cfg 'createMissingSharedPrivateEndpoints')) { $CreateMissingSharedPrivateEndpoints = [bool](Get-ConfigProp $cfg 'createMissingSharedPrivateEndpoints') }
    if (-not $PSBoundParameters.ContainsKey('TargetSubscriptionIds') -and (Get-ConfigProp $cfg 'targetSubscriptionIds')) { $TargetSubscriptionIds = @((Get-ConfigProp $cfg 'targetSubscriptionIds') | ForEach-Object { [string]$_ } | Where-Object { $_ }) }
    if (-not $PSBoundParameters.ContainsKey('FoundryEndpoint') -and (Get-ConfigProp $cfg 'foundryEndpoint')) { $FoundryEndpoint = [string](Get-ConfigProp $cfg 'foundryEndpoint') }
    if (-not $PSBoundParameters.ContainsKey('FoundryModelDeployment') -and (Get-ConfigProp $cfg 'foundryModelDeployment')) { $FoundryModelDeployment = [string](Get-ConfigProp $cfg 'foundryModelDeployment') }
    if (-not $PSBoundParameters.ContainsKey('ScheduleCronExpression') -and (Get-ConfigProp $cfg 'scheduleCronExpression')) { $ScheduleCronExpression = [string](Get-ConfigProp $cfg 'scheduleCronExpression') }
    if (-not $PSBoundParameters.ContainsKey('EnableMail') -and $null -ne (Get-ConfigProp $cfg 'enableMail')) { $EnableMail = [bool](Get-ConfigProp $cfg 'enableMail') }
    if (-not $PSBoundParameters.ContainsKey('EmailSenderAddress') -and (Get-ConfigProp $cfg 'emailSenderAddress')) { $EmailSenderAddress = [string](Get-ConfigProp $cfg 'emailSenderAddress') }
    if (-not $PSBoundParameters.ContainsKey('EmailRecipientAddress') -and (Get-ConfigProp $cfg 'emailRecipientAddress')) { $EmailRecipientAddress = [string](Get-ConfigProp $cfg 'emailRecipientAddress') }
    if (-not $PSBoundParameters.ContainsKey('MailLogicAppSecretName') -and (Get-ConfigProp $cfg 'mailLogicAppSecretName')) { $MailLogicAppSecretName = [string](Get-ConfigProp $cfg 'mailLogicAppSecretName') }
    if (-not $PSBoundParameters.ContainsKey('AuthProvider') -and (Get-ConfigProp $cfg 'authProvider')) { $AuthProvider = [string](Get-ConfigProp $cfg 'authProvider') }
    if (-not $PSBoundParameters.ContainsKey('UseKeyVaultSecret') -and $null -ne (Get-ConfigProp $cfg 'useKeyVaultSecret')) { $UseKeyVaultSecret = [bool](Get-ConfigProp $cfg 'useKeyVaultSecret') }
    if (-not $PSBoundParameters.ContainsKey('AdminUsername') -and (Get-ConfigProp $cfg 'adminUsername')) { $AdminUsername = [string](Get-ConfigProp $cfg 'adminUsername') }
    if (-not $PSBoundParameters.ContainsKey('AdminPasswordHash') -and (Get-ConfigProp $cfg 'adminPasswordHash')) { $AdminPasswordHash = [string](Get-ConfigProp $cfg 'adminPasswordHash') }
    if (-not $PSBoundParameters.ContainsKey('EntraTenantId') -and (Get-ConfigProp $cfg 'entraTenantId')) { $EntraTenantId = [string](Get-ConfigProp $cfg 'entraTenantId') }
    if (-not $PSBoundParameters.ContainsKey('EntraClientId') -and (Get-ConfigProp $cfg 'entraClientId')) { $EntraClientId = [string](Get-ConfigProp $cfg 'entraClientId') }
    if (-not $PSBoundParameters.ContainsKey('OperatorObjectIds') -and (Get-ConfigProp $cfg 'operatorObjectIds')) { $OperatorObjectIds = @((Get-ConfigProp $cfg 'operatorObjectIds') | ForEach-Object { [string]$_ } | Where-Object { $_ }) }
    if (-not $PSBoundParameters.ContainsKey('AssignRoleAssignments') -and $null -ne (Get-ConfigProp $cfg 'assignRoleAssignments')) { if ([bool](Get-ConfigProp $cfg 'assignRoleAssignments')) { $AssignRoleAssignments = [switch]::Present } }
    if (-not $PSBoundParameters.ContainsKey('SkipRoleAssignments') -and $null -ne (Get-ConfigProp $cfg 'skipRoleAssignments')) { if ([bool](Get-ConfigProp $cfg 'skipRoleAssignments')) { $SkipRoleAssignments = [switch]::Present } }
    if (-not $PSBoundParameters.ContainsKey('PackagePath') -and (Get-ConfigProp $cfg 'packagePath')) { $PackagePath = [string](Get-ConfigProp $cfg 'packagePath') }
    $cfgTags = Get-ConfigProp $cfg 'tags'
    if ($cfgTags) {
      $mergedCfgTags = @{}
      foreach ($p in $cfgTags.PSObject.Properties) {
        if (-not $p.Name.StartsWith('_')) { $mergedCfgTags[$p.Name] = ConvertTo-TagValue $p.Value }
      }
      foreach ($k in $Tags.Keys) { $mergedCfgTags[$k] = [string]$Tags[$k] }
      $Tags = $mergedCfgTags
    }
  }

  $isInteractivePrompt = [Environment]::UserInteractive -and (-not $env:CI) -and (-not $env:GITHUB_ACTIONS)
  if ([string]::IsNullOrWhiteSpace($ResourceGroup) -and $isInteractivePrompt) {
    $ResourceGroup = (Read-Host 'Enter target per-app Resource Group name (resourceGroup)').Trim()
  }
  if ([string]::IsNullOrWhiteSpace($Name) -and $isInteractivePrompt) {
    $Name = (Read-Host 'Enter target Linux App Service name (webAppName)').Trim()
  }
  if ($AuthProvider -eq 'entra' -and [string]::IsNullOrWhiteSpace($EntraClientId) -and $isInteractivePrompt) {
    $EntraClientId = (Read-Host 'Enter Entra App Registration Client ID (entraClientId)').Trim()
  }
  if ($EnableMail -and [string]::IsNullOrWhiteSpace($MailLogicAppSecretName) -and [string]::IsNullOrWhiteSpace($EmailSenderAddress) -and $isInteractivePrompt -and (-not $WhatIfPreview)) {
    $enteredSender = (Read-Host 'Enter KT M365 E5 sender email address for Microsoft Graph sendMail (emailSenderAddress, or press Enter to configure later)').Trim()
    if ($enteredSender) { $EmailSenderAddress = $enteredSender }
  }

  if ([string]::IsNullOrWhiteSpace($Name) -or $Name -notmatch '^[a-zA-Z0-9][a-zA-Z0-9-]{1,54}[a-zA-Z0-9]$') {
    throw 'Specify a valid Web App name (-Name or webAppName in deploy.config.json, 3-56 alphanumeric/hyphen chars).'
  }
  if ([string]::IsNullOrWhiteSpace($ResourceGroup)) {
    throw 'Specify -ResourceGroup (or resourceGroup in deploy.config.json).'
  }
  if ($AuthProvider -eq 'entra' -and -not $EntraClientId) {
    throw '-EntraClientId is required when -AuthProvider is entra.'
  }

  if ($VnetIntegrationSubnetId -and ($VnetIntegrationSubnetId.Trim() -notmatch '^/')) {
    if (-not $VnetIntegrationSubnetName) { $VnetIntegrationSubnetName = $VnetIntegrationSubnetId.Trim() }
    $VnetIntegrationSubnetId = ''
  }
  $hasExplicitVnetSubnet = [bool]($VnetIntegrationSubnetId -or $VnetIntegrationSubnetName)

  Write-Step 'Checking Azure CLI context'
  if (-not (Get-Command az -ErrorAction SilentlyContinue)) { throw 'Azure CLI (az) was not found.' }
  if ($SubscriptionId) { Invoke-Az account set --subscription $SubscriptionId | Out-Null }
  $account = Invoke-AzJson account show
  if (-not $account) { throw "Run 'az login' first." }
  $subscription = $account.id
  $ktTenantId = 'e6c9ec09-8430-4a99-bf15-242bc089b409'
  $ktStgCloudwizSubId = '85917d52-02ad-493b-a2f7-d6180b0750aa'
  $ktRequiredIpCidrs = @('211.47.20.25/32', '211.47.20.26/32')
  $foundryUserRoleId = '53ca6127-db72-4b80-b1b0-d745d6d5456d'
  $readerRoleId = 'acdd72a7-3385-48ef-bd42-f606fba81ae7'
  $blobContributorRoleId = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  $secretsUserRoleId = '4633458b-17de-408a-b874-0445c86b69e6'
  Write-Host "    Subscription: $($account.name) ($subscription)"

  if ($ResourceGroup -match '-(common|network|ai)-\d+$') {
    throw "Dedicated app resources must be placed in a dedicated per-app Resource Group (got shared RG '$ResourceGroup')."
  }
  if ($StorageAccountName -match '(^|/)staz01stgcloudwizmsprt01$') {
    throw "Storage Account 'staz01stgcloudwizmsprt01' is reserved exclusively for Logic App Standard runtime. Use shared app data Storage 'staz01stgcloudwizmsp01' instead."
  }
  if ($AppServicePlan -match '(^|/)asp-az01-stg-cloudwiz-msp-logic-01$') {
    throw "App Service Plan 'asp-az01-stg-cloudwiz-msp-logic-01' is reserved for Logic App Standard workflows. Use 'asp-az01-stg-cloudwiz-msp-web-01' for Web/API apps."
  }
  if ($KeyVaultName -match '(^|/)kv-az01-stg-cloudwiz-msp$' -or $KeyVaultName -match '/resourceGroups/[^/]*-(common|network|ai)-\d+/providers/Microsoft\.KeyVault/vaults/' -or ($KeyVaultResourceGroup -and $KeyVaultResourceGroup -match '-(common|network|ai)-\d+$')) {
    throw "Shared hosting Key Vault ('kv-az01-stg-cloudwiz-msp') must NOT be used. Leave 'keyVault' empty ('') so a dedicated Key Vault is auto-provisioned in '$ResourceGroup' when needed, or specify a dedicated Key Vault in '$ResourceGroup'."
  }

  $hasAllowedIps = (@($AllowedIpCidrs | Where-Object { $_ }).Count -gt 0)
  $isKtTenant = ($account.tenantId -and $account.tenantId.ToLowerInvariant() -eq $ktTenantId)
  $isKtStgCloudwiz = ($subscription.ToLowerInvariant() -eq $ktStgCloudwizSubId)
  $isDevCiRbacMode = ([bool]$AssignRoleAssignments -and (-not $SkipRoleAssignments))
  $allowAppServiceIpRules = $isKtStgCloudwiz -or (-not $isKtTenant) -or [bool]$AllowLabSimulation
  if ($hasAllowedIps -and (-not $allowAppServiceIpRules)) {
    throw "Adding allowed IPs (allowedIpCidrs) to App Service is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($ktStgCloudwizSubId). Keep webAppPublicNetworkAccess='Disabled' and allowedIpCidrs=[] in subscription '$subscription'."
  }
  if ((-not $isDevCiRbacMode) -and ($WebAppPublicNetworkAccess -ne 'Disabled') -and (-not $allowAppServiceIpRules)) {
    throw "Enabling App Service publicNetworkAccess is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($ktStgCloudwizSubId). Keep webAppPublicNetworkAccess='Disabled' in subscription '$subscription'."
  }

  $existingPlanId = Resolve-ResourceId $AppServicePlan 'Microsoft.Web/serverfarms' $AppServicePlanResourceGroup
  $existingMiId = Resolve-ResourceId $ExistingManagedIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities' $ManagedIdentityResourceGroup
  $existingStId = Resolve-ResourceId $StorageAccountName 'Microsoft.Storage/storageAccounts' $StorageAccountResourceGroup
  $existingLawId = Resolve-ResourceId $LogAnalyticsWorkspace 'Microsoft.OperationalInsights/workspaces' $LogAnalyticsWorkspaceResourceGroup

  $rgExists = ((Invoke-Az group exists -n $ResourceGroup).Trim() -eq 'true')
  $existingKvId = ''
  $dedicatedKvName = ''
  if (-not [string]::IsNullOrWhiteSpace($KeyVaultName)) {
    if ($KeyVaultName -like '/subscriptions/*') {
      $existingKvId = $KeyVaultName.Trim()
    } else {
      $targetKvRg = if ($KeyVaultResourceGroup) { $KeyVaultResourceGroup } else { $ResourceGroup }
      if ($rgExists -or $KeyVaultResourceGroup) {
        $probeKvId = Invoke-Az resource show -g $targetKvRg -n $KeyVaultName --resource-type 'Microsoft.KeyVault/vaults' --api-version '2023-07-01' --query id -o tsv -AllowFailure
        if ($probeKvId) { $existingKvId = $probeKvId.Trim() }
      }
      if (-not $existingKvId) {
        $foundVaults = @(Invoke-AzJson resource list --name $KeyVaultName --resource-type 'Microsoft.KeyVault/vaults' | Where-Object { $_.name -eq $KeyVaultName })
        if ($foundVaults.Count -eq 1) {
          if ($foundVaults[0].resourceGroup -match '-(common|network|ai)-\d+$') {
            throw "Key Vault '$KeyVaultName' belongs to shared RG '$($foundVaults[0].resourceGroup)'. Use a dedicated Key Vault in '$ResourceGroup' instead."
          }
          $existingKvId = [string]$foundVaults[0].id
        } elseif ($foundVaults.Count -eq 0) {
          $dedicatedKvName = $KeyVaultName.Trim()
        } else {
          throw "Key Vault '$KeyVaultName' exists in multiple resource groups. Specify its full ARM ID."
        }
      }
    }
  } elseif ($rgExists) {
    $rgVaults = @(Invoke-AzJson resource list -g $ResourceGroup --resource-type 'Microsoft.KeyVault/vaults' -AllowFailure)
    if ($rgVaults.Count -eq 1) {
      $existingKvId = [string]$rgVaults[0].id
      Write-Host "    Reusing existing dedicated Key Vault in '$ResourceGroup': $($rgVaults[0].name)"
    }
  }

  Wait-ActiveGroupDeployments $ResourceGroup "$appSlug-appservice-"
  if ($existingStId) { Wait-ActiveGroupDeployments (($existingStId -split '/')[4]) 'app-' }
  if ($existingKvId) { Wait-ActiveGroupDeployments (($existingKvId -split '/')[4]) 'app-' }

  $webAppId = "/subscriptions/$subscription/resourceGroups/$ResourceGroup/providers/Microsoft.Web/sites/$Name"
  $existingSite = if ($rgExists) { Invoke-AzJson resource show --ids $webAppId --api-version 2023-12-01 -AllowFailure } else { $null }
  $existingMainVnetRules = @()
  $existingScmVnetRules = @()
  if ($existingSite) {
    Write-Host "    Existing Web App '$Name' detected (state=$($existingSite.properties.state)); resuming idempotently."
    if (-not $existingPlanId -and $existingSite.properties.serverFarmId) {
      $existingPlanId = [string]$existingSite.properties.serverFarmId
      Write-Host "    Reusing existing App Service Plan on '$Name': $existingPlanId"
    }
    if (-not $hasExplicitVnetSubnet -and -not $VnetIntegrationSubnetId -and $existingSite.properties.virtualNetworkSubnetId) {
      $VnetIntegrationSubnetId = [string]$existingSite.properties.virtualNetworkSubnetId
      Write-Host "    Reusing existing VNet integration subnet on '$Name': $VnetIntegrationSubnetId"
    }
    $existingWebCfg = Invoke-AzJson rest --method get --url "https://management.azure.com$webAppId/config/web?api-version=2023-12-01" -AllowFailure
    if ($existingWebCfg -and $existingWebCfg.properties) {
      $existingMainAllowIps = @($existingWebCfg.properties.ipSecurityRestrictions | Where-Object {
        $_.action -eq 'Allow' -and $_.ipAddress -and $_.ipAddress -notin @('Any', '0.0.0.0/0', '::/0') -and $_.ipAddress -notlike '*:*' -and $_.name -notlike 'temp-deployer-scm*'
      } | ForEach-Object { [string]$_.ipAddress })
      $existingScmAllowIps = @($existingWebCfg.properties.scmIpSecurityRestrictions | Where-Object {
        $_.action -eq 'Allow' -and $_.ipAddress -and $_.ipAddress -notin @('Any', '0.0.0.0/0', '::/0') -and $_.ipAddress -notlike '*:*' -and $_.name -notlike 'temp-deployer-scm*'
      } | ForEach-Object { [string]$_.ipAddress })
      $preservedIps = @($existingMainAllowIps + $existingScmAllowIps | Where-Object { $_ })
      if ($preservedIps.Count -gt 0) { $AllowedIpCidrs = @($AllowedIpCidrs) + $preservedIps }
      $existingMainVnetRules = @($existingWebCfg.properties.ipSecurityRestrictions | Where-Object {
        $_.action -eq 'Allow' -and $_.vnetSubnetResourceId
      } | ForEach-Object {
        @{ name = $(if ($_.name) { [string]$_.name } else { 'allow-vnet' }); vnetSubnetResourceId = [string]$_.vnetSubnetResourceId; action = 'Allow'; priority = $(if ($_.priority) { [int]$_.priority } else { 300 }) }
      })
      $existingScmVnetRules = @($existingWebCfg.properties.scmIpSecurityRestrictions | Where-Object {
        $_.action -eq 'Allow' -and $_.vnetSubnetResourceId
      } | ForEach-Object {
        @{ name = $(if ($_.name) { [string]$_.name } else { 'allow-vnet-scm' }); vnetSubnetResourceId = [string]$_.vnetSubnetResourceId; action = 'Allow'; priority = $(if ($_.priority) { [int]$_.priority } else { 300 }) }
      })
    }
  }

  if ($isKtStgCloudwiz) {
    if (-not ($PSBoundParameters.ContainsKey('WebAppPublicNetworkAccess') -and $WebAppPublicNetworkAccess -eq 'Disabled')) {
      $WebAppPublicNetworkAccess = 'Enabled'
    }
    $AllowedIpCidrs = @($ktRequiredIpCidrs) + @($AllowedIpCidrs)
  }

  $dedupAllowedCidrs = New-Object System.Collections.Generic.List[string]
  $seenCidrs = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
  foreach ($rawCidr in @($AllowedIpCidrs | Where-Object { $_ })) {
    $trimmedCidr = ([string]$rawCidr).Trim()
    if (-not $trimmedCidr) { continue }
    $normCidr = if ($trimmedCidr -match '/') { $trimmedCidr } else { "$trimmedCidr/32" }
    if ($seenCidrs.Add($normCidr)) { $dedupAllowedCidrs.Add($normCidr) }
  }
  $AllowedIpCidrs = @($dedupAllowedCidrs)
  if ($AllowedIpCidrs.Count -gt 0 -and -not $PSBoundParameters.ContainsKey('WebAppPublicNetworkAccess') -and $WebAppPublicNetworkAccess -eq 'Disabled') {
    $WebAppPublicNetworkAccess = 'Enabled'
  }

  $enableAlwaysOn = $true
  if ($existingPlanId) {
    $plan = Invoke-AzJson resource show --ids $existingPlanId --api-version 2023-12-01
    $isLinuxPlan = ($plan.properties.reserved -eq $true) -or ($plan.kind -match 'linux')
    if (-not $isLinuxPlan) { throw "App Service Plan '$($plan.name)' is not a Linux plan." }
    if (-not $Location) { $Location = Normalize-Location $plan.location }
    elseif ((Normalize-Location $plan.location) -ne (Normalize-Location $Location)) {
      throw "Location '$Location' does not match shared App Service Plan region '$($plan.location)'."
    }
    if ($plan.sku -and $plan.sku.tier -in @('Free', 'Shared')) { $enableAlwaysOn = $false }
    Write-Host "    Shared App Service Plan: $($plan.name) ($($plan.sku.name), $($plan.location))"
    if (-not $hasExplicitVnetSubnet -and -not $VnetIntegrationSubnetId) {
      $rawConns = Invoke-AzJson rest --method get --url "https://management.azure.com$existingPlanId/virtualNetworkConnections?api-version=2023-12-01" -AllowFailure
      $planVnetConns = if ($rawConns -and $rawConns.PSObject.Properties['value']) { @($rawConns.value) } else { @($rawConns) }
      $validPlanConns = @($planVnetConns | Where-Object { $_ -and $_.properties -and $_.properties.vnetResourceId })
      if ($validPlanConns.Count -ge 1) {
        $VnetIntegrationSubnetId = [string]$validPlanConns[0].properties.vnetResourceId
        Write-Host "    Auto-detected existing VNet integration on shared App Service Plan: $VnetIntegrationSubnetId"
      }
    }
  }
  if (-not $Location) { $Location = 'koreacentral' }

  if ($isKtStgCloudwiz -and -not $VnetRouteAllEnabled) {
    Write-Warning 'vnetRouteAllEnabled=false is ignored: in the KT environment all internet egress must flow through the VNet. External domains must be allowed on the Hub Firewall.'
    $VnetRouteAllEnabled = $true
  }
  $needsVnetIntegration = [bool]($isKtStgCloudwiz -or $hasExplicitVnetSubnet -or $VnetIntegrationSubnetId -or $existingStId -or $existingKvId -or $dedicatedKvName -or $UseKeyVaultSecret -or $EnableMail -or $FoundryEndpoint -or ($existingSite -and $existingSite.properties.virtualNetworkSubnetId))
  $defaultKtSharedVnetId = "/subscriptions/$ktStgCloudwizSubId/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-network-01/providers/Microsoft.Network/virtualNetworks/vnet-az01-og084902-cloudwiz-msp-01"
  $defaultKtPeSubnetId = "$defaultKtSharedVnetId/subnets/sbn-az01-og084902-cloudwiz-msp-pe"
  if ($isKtStgCloudwiz -and (-not $PrivateEndpointSubnetId) -and ($EnableWebAppPrivateEndpoint -or $CreateMissingSharedPrivateEndpoints)) {
    $PrivateEndpointSubnetId = $defaultKtPeSubnetId
  }

  $newSubnetName = ''
  if (-not $VnetIntegrationSubnetId -and $needsVnetIntegration) {
    $peVnetId = if ($PrivateEndpointSubnetId) { ($PrivateEndpointSubnetId -split '/subnets/')[0] } elseif ($isKtStgCloudwiz) { $defaultKtSharedVnetId } else { '' }
    $peVnetObj = if ($peVnetId) { Invoke-AzJson network vnet show --ids $peVnetId -AllowFailure } else { $null }
    if ($peVnetObj) {
      $delegatedSubs = @($peVnetObj.subnets | Where-Object { $_.delegations | Where-Object { $_.serviceName -eq 'Microsoft.Web/serverFarms' } })
      $unusedDelegated = @($delegatedSubs | Where-Object {
        # A missing property counted as an array has one entry, which would call every empty subnet used.
        -not $_.serviceAssociationLinks -and -not $_.ipConfigurations -and -not $_.privateEndpoints
      } | Sort-Object name)
      $unusedSubnet = @(@($unusedDelegated | Where-Object { $_.name -notmatch 'logic' }) + $unusedDelegated) | Select-Object -First 1

      if ($VnetIntegrationSubnetName) {
        $existingNamedSub = @($peVnetObj.subnets | Where-Object { $_.name -ieq $VnetIntegrationSubnetName }) | Select-Object -First 1
        if ($existingNamedSub) {
          $VnetIntegrationSubnetId = [string]$existingNamedSub.id
          Write-Host "    Using specified VNet Integration subnet: $($existingNamedSub.name)"
        } else {
          $newSubnetName = $VnetIntegrationSubnetName
        }
      } elseif ($unusedSubnet) {
        $VnetIntegrationSubnetId = [string]$unusedSubnet.id
        Write-Host "    Selected unused VNet Integration subnet in $($peVnetObj.name): $($unusedSubnet.name)"
      } else {
        $newSubnetName = Get-NextVnetIntegrationSubnetName $peVnetObj
      }

      if ($newSubnetName) {
        $newCidr = if ($VnetIntegrationSubnetName -and $VnetIntegrationSubnetPrefix) { $VnetIntegrationSubnetPrefix } else { Find-NextFree27Cidr $peVnetObj }
        if (-not $newCidr) { throw "No free /27 block remains in '$($peVnetObj.name)' ($($peVnetObj.addressSpace.addressPrefixes -join ', ')) for the VNet Integration subnet '$newSubnetName'." }
        if ($WhatIfPreview) {
          Write-Host "    [What-If] No unused VNet Integration subnet in $($peVnetObj.name); '$newSubnetName' ($newCidr) will be created on deployment."
        } else {
          $sibling = @(@($delegatedSubs | Where-Object { $_.name -notmatch 'logic' }) + $delegatedSubs) | Select-Object -First 1
          $vnetPartsArr = $peVnetId -split '/'
          $createArgs = @('network', 'vnet', 'subnet', 'create', '-g', $vnetPartsArr[4], '--vnet-name', $vnetPartsArr[8], '-n', $newSubnetName, '--address-prefixes', $newCidr, '--delegations', 'Microsoft.Web/serverFarms')
          if ($sibling -and $sibling.routeTable -and $sibling.routeTable.id) { $createArgs += @('--route-table', [string]$sibling.routeTable.id) }
          if ($sibling -and $sibling.networkSecurityGroup -and $sibling.networkSecurityGroup.id) { $createArgs += @('--network-security-group', [string]$sibling.networkSecurityGroup.id) }
          Write-Step "Creating /27 VNet Integration subnet '$newSubnetName' ($newCidr) in $($peVnetObj.name)"
          $VnetIntegrationSubnetId = [string](Invoke-AzJson @createArgs).id
        }
      }
    }
  }

  if ($isKtStgCloudwiz -and -not $VnetIntegrationSubnetId -and -not ($WhatIfPreview -and $newSubnetName)) {
    throw "No VNet Integration subnet was found, and KT apps must send all egress through the VNet. Check read access to '$defaultKtSharedVnetId' or set vnetIntegrationSubnetId."
  }

  if ($VnetIntegrationSubnetId) {
    $subnetObj = Invoke-AzJson network vnet subnet show --ids $VnetIntegrationSubnetId
    $addrPrefix = if ($subnetObj.addressPrefix) { [string]$subnetObj.addressPrefix } elseif ($subnetObj.addressPrefixes) { [string]$subnetObj.addressPrefixes[0] } else { '' }
    if ($addrPrefix -match '/(\d+)$' -and ([int]$Matches[1] -gt 28)) {
      throw "VNet integration subnet '$($subnetObj.name)' ($addrPrefix) is smaller than /28."
    }
    $delegations = @($subnetObj.delegations | Where-Object { $_.serviceName -eq 'Microsoft.Web/serverFarms' })
    if ($delegations.Count -eq 0) {
      if ($subnetObj.delegations -or $subnetObj.ipConfigurations -or $subnetObj.privateEndpoints) {
        throw "Subnet '$($subnetObj.name)' cannot be delegated to Microsoft.Web/serverFarms because it already contains resources or another delegation."
      }
      if ($WhatIfPreview) {
        Write-Host "    [What-If] Subnet '$($subnetObj.name)' will be delegated to Microsoft.Web/serverFarms on deployment."
      } else {
        Invoke-Az network vnet subnet update --ids $VnetIntegrationSubnetId --delegations 'Microsoft.Web/serverFarms' -o none | Out-Null
      }
    }
  }

  if ($PrivateEndpointSubnetId) {
    $peSubId = ($PrivateEndpointSubnetId -split '/')[2]
    if ($peSubId.ToLowerInvariant() -ne $subscription.ToLowerInvariant()) {
      throw "Private Endpoint subnet '$PrivateEndpointSubnetId' is in subscription '$peSubId', violating Cross-Subscription Private Endpoint Deny policies."
    }
  }

  $foundryAccountResourceId = ''
  if ($FoundryEndpoint -match '^https://([^./]+)\.services\.ai\.azure\.com/api/projects/([^/?#]+)') {
    $fdAccountName = $Matches[1]
    $fdProjectName = $Matches[2]
    $fdAccounts = @(Invoke-AzJson resource list --resource-type 'Microsoft.CognitiveServices/accounts' -AllowFailure | Where-Object { $_.name -ieq $fdAccountName })
    if ($fdAccounts.Count -ge 1) {
      $fdAccount = $fdAccounts[0]
      $foundryAccountResourceId = [string]$fdAccount.id
      $fdProjUrl = "https://management.azure.com$foundryAccountResourceId/projects/$fdProjectName`?api-version=2025-04-01-preview"
      $existingFdProj = Invoke-AzJson rest --method get --url $fdProjUrl -AllowFailure
      if ($existingFdProj -and $existingFdProj.id) {
        Write-Host "    Shared Foundry '$($fdAccount.name)': project '$fdProjectName' exists."
      } elseif ($WhatIfPreview) {
        Write-Host "    [What-If] Foundry project '$fdProjectName' does not exist yet under '$($fdAccount.name)'; will create on deployment."
      } else {
        Write-Step "Creating AzBrief Foundry project '$fdProjectName' under shared Foundry '$($fdAccount.name)'"
        $aiRgObj = Invoke-AzJson group show -n $fdAccount.resourceGroup -AllowFailure
        $projTags = @{}
        if ($aiRgObj -and $aiRgObj.tags) {
          foreach ($tp in $aiRgObj.tags.PSObject.Properties) {
            if (-not $tp.Name.StartsWith('hidden-', [System.StringComparison]::OrdinalIgnoreCase)) {
              $projTags[$tp.Name] = ConvertTo-TagValue $tp.Value
            }
          }
        }
        foreach ($tk in $Tags.Keys) {
          if (-not $tk.StartsWith('hidden-', [System.StringComparison]::OrdinalIgnoreCase)) {
            $projTags[$tk] = [string]$Tags[$tk]
          }
        }
        $projTags['Application'] = $appSlug
        if ($projTags.ContainsKey('Name')) { $projTags['Name'] = $fdProjectName }
        $projBodyFile = New-TempFile (@{
          kind       = 'AIServices'
          location   = [string]$fdAccount.location
          tags       = $projTags
          identity   = @{ type = 'SystemAssigned' }
          properties = @{
            displayName = 'AzBrief Enterprise'
            description = 'Azure Update Intelligence Agent project on shared Foundry'
          }
        } | ConvertTo-Json -Depth 6 -Compress)
        $createdProj = Invoke-AzJson rest --method put --url $fdProjUrl --body "@$projBodyFile" -AllowFailure
        if ($createdProj -and $createdProj.id) {
          Write-Host "    Created Foundry project '$fdProjectName' ($($createdProj.id))."
        } else {
          Write-Warning "Could not create Foundry project '$fdProjectName' under '$($fdAccount.name)' with current permissions. Ask the AI RG owner to create '$fdProjectName'."
        }
      }

      $fdModel = Invoke-AzJson cognitiveservices account deployment show -g $fdAccount.resourceGroup -n $fdAccount.name --deployment-name $FoundryModelDeployment -AllowFailure
      if ($fdModel -and $fdModel.id) {
        Write-Host "    Model deployment '$FoundryModelDeployment' exists ($($fdModel.properties.model.name) $($fdModel.properties.model.version), $($fdModel.sku.name), capacity=$($fdModel.sku.capacity))."
        if ($fdModel.sku.name -notmatch 'Provisioned' -and [int]$fdModel.sku.capacity -lt 100) {
          Write-Warning "Raise the capacity of '$FoundryModelDeployment' to at least 100 (100,000 tokens per minute). Updates with long documents fail below that."
        }
      } elseif ($FoundryModelDeployment -notmatch '(^|-)gpt-6-luna$') {
        Write-Warning "Model deployment '$FoundryModelDeployment' was not found under '$($fdAccount.name)'. Create it or set 'foundryModelDeployment' to an existing deployment."
      } elseif ($WhatIfPreview) {
        Write-Host "    [What-If] Model deployment '$FoundryModelDeployment' does not exist yet; will create it on deployment."
      } else {
        # A deployment below 100,000 tokens per minute rejects updates with long documents.
        $createdModel = $null
        foreach ($capacity in 200, 100) {
          Write-Step "Creating model deployment '$FoundryModelDeployment' (2026-09-22, GlobalStandard, capacity=$capacity) under '$($fdAccount.name)'"
          $createdModel = Invoke-AzJson cognitiveservices account deployment create -g $fdAccount.resourceGroup -n $fdAccount.name --deployment-name $FoundryModelDeployment --model-name gpt-6-luna --model-version 2026-09-22 --model-format OpenAI --sku-name GlobalStandard --sku-capacity $capacity -AllowFailure
          if ($createdModel -and $createdModel.id) { break }
        }
        if (-not ($createdModel -and $createdModel.id)) {
          Write-Warning "Could not create the model deployment (permission or quota). Ask the AI RG owner to create '$FoundryModelDeployment' with a capacity of at least 100, or set 'foundryModelDeployment' to an existing deployment."
        }
      }
    } else {
      Write-Warning "Foundry account '$fdAccountName' is not visible in this subscription. Its project '$fdProjectName' and the model deployment '$FoundryModelDeployment' must exist already."
    }
  }

  $createStoragePe = $false
  $createKvPe = $false
  $allPes = if ($existingStId -or $existingKvId -or $PrivateEndpointSubnetId) { @(Invoke-AzJson network private-endpoint list) } else { @() }

  if ($existingStId) {
    $stObj = Invoke-AzJson resource show --ids $existingStId --api-version 2025-06-01
    $stBlocksPublic = ($stObj.properties.publicNetworkAccess -eq 'Disabled') -or ($stObj.properties.networkAcls.defaultAction -eq 'Deny')
    if ($stBlocksPublic) {
      $haveGroups = @()
      foreach ($pe in $allPes) {
        if ($pe.provisioningState -and $pe.provisioningState -ne 'Succeeded') { continue }
        foreach ($conn in (@($pe.privateLinkServiceConnections) + @($pe.manualPrivateLinkServiceConnections))) {
          if ($conn -and $conn.privateLinkServiceId -and ($conn.privateLinkServiceId.ToLowerInvariant() -eq $existingStId.ToLowerInvariant())) {
            $haveGroups += @($conn.groupIds | ForEach-Object { ([string]$_).ToLowerInvariant() })
          }
        }
      }
      $createStoragePe = ($haveGroups -notcontains 'blob') -and [bool]$PrivateEndpointSubnetId -and $CreateMissingSharedPrivateEndpoints
    }
  }

  if ($existingKvId) {
    $kvObj = Invoke-AzJson resource show --ids $existingKvId --api-version 2023-07-01
    $kvBlocksPublic = ($kvObj.properties.publicNetworkAccess -eq 'Disabled') -or ($kvObj.properties.networkAcls.defaultAction -eq 'Deny')
    if ($kvBlocksPublic -and $PrivateEndpointSubnetId -and $CreateMissingSharedPrivateEndpoints) {
      $hasKvPe = $false
      foreach ($pe in $allPes) {
        if ($pe.provisioningState -and $pe.provisioningState -ne 'Succeeded') { continue }
        foreach ($conn in (@($pe.privateLinkServiceConnections) + @($pe.manualPrivateLinkServiceConnections))) {
          if ($conn -and $conn.privateLinkServiceId -and ($conn.privateLinkServiceId.ToLowerInvariant() -eq $existingKvId.ToLowerInvariant()) -and (@($conn.groupIds | ForEach-Object { ([string]$_).ToLowerInvariant() }) -contains 'vault')) {
            $hasKvPe = $true
          }
        }
      }
      if (-not $hasKvPe) { $createKvPe = $true }
    }
  }

  $skipDiagSettings = $false
  if ($existingLawId -and $existingSite) {
    $existingDiagsRaw = Invoke-AzJson rest --method get --url "https://management.azure.com$webAppId/providers/Microsoft.Insights/diagnosticSettings?api-version=2021-05-01-preview" -AllowFailure
    $existingDiags = if ($existingDiagsRaw -and $existingDiagsRaw.PSObject.Properties['value']) { @($existingDiagsRaw.value) } else { @($existingDiagsRaw) }
    foreach ($diag in $existingDiags) {
      if ($diag -and $diag.properties -and $diag.properties.workspaceId -and ($diag.properties.workspaceId.ToLowerInvariant() -eq $existingLawId.ToLowerInvariant()) -and ($diag.name.ToLowerInvariant() -ne "diag-$Name".ToLowerInvariant())) {
        $skipDiagSettings = $true
        break
      }
    }
  }

  $dnsZoneIds = @{ sites = ''; blob = ''; vault = '' }
  $targetVnetId = if ($PrivateEndpointSubnetId) { ($PrivateEndpointSubnetId -split '/subnets/')[0] } elseif ($VnetIntegrationSubnetId) { ($VnetIntegrationSubnetId -split '/subnets/')[0] } else { '' }
  if ($targetVnetId -and $PrivateEndpointSubnetId) {
    $subZones = @(Invoke-AzJson network private-dns zone list -AllowFailure)
    $zoneMap = @{
      sites = 'privatelink.azurewebsites.net'
      blob  = 'privatelink.blob.core.windows.net'
      vault = 'privatelink.vaultcore.azure.net'
    }
    foreach ($key in $zoneMap.Keys) {
      $zName = $zoneMap[$key]
      foreach ($z in @($subZones | Where-Object { $_.name -eq $zName })) {
        $links = @(Invoke-AzJson network private-dns link vnet list -g $z.resourceGroup -z $zName -AllowFailure)
        if ($links | Where-Object { $_.virtualNetwork.id -and ($_.virtualNetwork.id.ToLowerInvariant() -eq $targetVnetId.ToLowerInvariant()) }) {
          $dnsZoneIds[$key] = $z.id
          break
        }
      }
    }
  }

  $deployWebAppPeInTemplate = $EnableWebAppPrivateEndpoint
  $preExistingWebAppPeId = ''
  $existingWebPeObj = $null
  foreach ($pe in $allPes) {
    foreach ($conn in (@($pe.privateLinkServiceConnections) + @($pe.manualPrivateLinkServiceConnections))) {
      if ($conn -and $conn.privateLinkServiceId -and ($conn.privateLinkServiceId.ToLowerInvariant() -eq $webAppId.ToLowerInvariant()) -and (@($conn.groupIds | ForEach-Object { ([string]$_).ToLowerInvariant() }) -contains 'sites')) {
        $existingWebPeObj = $pe; break
      }
    }
    if ($existingWebPeObj) { break }
  }
  if ($existingWebPeObj -and $existingWebPeObj.provisioningState -eq 'Succeeded') {
    $preExistingWebAppPeId = [string]$existingWebPeObj.id
    $peDnsGroups = @(Invoke-AzJson network private-endpoint dns-zone-group list -g $existingWebPeObj.resourceGroup --endpoint-name $existingWebPeObj.name -AllowFailure)
    if ($peDnsGroups.Count -gt 0 -or [string]::IsNullOrEmpty($dnsZoneIds['sites'])) {
      $deployWebAppPeInTemplate = $false
      Write-Host "    Existing Web App Private Endpoint '$($existingWebPeObj.name)' is healthy; preserving as-is."
    }
  }

  Write-Step "Preparing resource group '$ResourceGroup' in $Location"
  $effectiveTags = @{ Application = $appSlug; HostingPlatform = 'app-service' }
  if ($rgExists) {
    $rgObj = Invoke-AzJson group show -n $ResourceGroup
    if ($rgObj.tags) {
      foreach ($p in $rgObj.tags.PSObject.Properties) {
        if (-not $p.Name.StartsWith('hidden-')) { $effectiveTags[$p.Name] = ConvertTo-TagValue $p.Value }
      }
    }
  }
  if ($existingSite -and $existingSite.tags) {
    foreach ($p in $existingSite.tags.PSObject.Properties) {
      if (-not $p.Name.StartsWith('hidden-') -and $p.Name -ne 'Name') { $effectiveTags[$p.Name] = ConvertTo-TagValue $p.Value }
    }
  }
  foreach ($k in $Tags.Keys) { $effectiveTags[$k] = [string]$Tags[$k] }
  if (($effectiveTags.ContainsKey('Service') -or $effectiveTags.ContainsKey('ServiceGrade') -or $effectiveTags.ContainsKey('Name')) -and (-not $Tags.ContainsKey('Name'))) {
    $effectiveTags['Name'] = $Name
  }
  if (-not $rgExists) {
    $tagArgs = @($effectiveTags.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" })
    Invoke-Az group create -n $ResourceGroup -l $Location --tags @tagArgs -o none | Out-Null
  }

  $generatedBicepPw = $false
  $bicepPw = ''
  if (-not $AdminPasswordHash) { $AdminPasswordHash = $initialPasswordHash }
  if ($AuthProvider -eq 'password') {
    if ($UseKeyVaultSecret) {
      if ($AdminPassword) {
        $bicepPw = [Net.NetworkCredential]::new('', $AdminPassword).Password
      } elseif ($RotateAdminPassword) {
        $bytes = New-Object byte[] 24
        [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $alphabet = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'
        $bicepPw = -join ($bytes | ForEach-Object { $alphabet[$_ % $alphabet.Length] })
        $generatedBicepPw = $true
      } else {
        $vaultSecrets = if ($existingKvId) { @((Invoke-AzJson rest --method get --url "https://management.azure.com$existingKvId/secrets?api-version=2023-07-01").value | ForEach-Object { $_.name }) } else { @() }
        if ($vaultSecrets -notcontains "$Name-admin-password") { $bicepPw = 'password' }
      }
    } elseif ($AdminPassword) {
      $AdminPasswordHash = New-Pbkdf2PasswordHash ([Net.NetworkCredential]::new('', $AdminPassword).Password)
    } elseif ($AdminPasswordHash -eq $initialPasswordHash -and $existingSite) {
      # The shipped hash belongs to the first sign-in. An update must not bring it back.
      $currentSettings = Invoke-AzJson rest --method post --url "https://management.azure.com$webAppId/config/appsettings/list?api-version=2023-12-01"
      $currentHash = [string](Get-ConfigProp $currentSettings.properties 'ADMIN_PASSWORD_HASH')
      if (Test-PasswordHashFormat $currentHash) { $AdminPasswordHash = $currentHash }
    }
    if (-not (Test-PasswordHashFormat $AdminPasswordHash)) {
      throw "Invalid adminPasswordHash. Use 'pbkdf2_sha256:<iterations>:<salt_hex>:<dk_hex>' or 'scrypt:N:r:p:salt:digest'."
    }
    $AdminPasswordHash = $AdminPasswordHash.Trim()
  }

  $inboundRulesForRestore = @()
  $idxRule = 0
  foreach ($cidrItem in @($AllowedIpCidrs | Where-Object { $_ })) {
    $idxRule++
    $normCidr = if ($cidrItem -match '/') { [string]$cidrItem } else { "$cidrItem/32" }
    $inboundRulesForRestore += @{ name = "allow-client-$idxRule"; ipAddress = $normCidr; action = 'Allow'; priority = (100 + (($idxRule - 1) * 10)) }
  }
  $permanentMainRules = @($inboundRulesForRestore) + @($existingMainVnetRules)
  $permanentScmRules = @($inboundRulesForRestore) + @($existingScmVnetRules)

  # KT Azure Policy compliance: all App Service configuration changes must run with Public Network Access = 'Disabled',
  # then switch back to 'Select Virtual Network and IP Addresses' (Enabled + DefaultAction=Deny + KT Cloud outbound IPs).
  $useDisabledSandwich = ($WebAppPublicNetworkAccess -eq 'Enabled') -and ($isKtStgCloudwiz -or $permanentMainRules.Count -gt 0 -or $permanentScmRules.Count -gt 0)
  $armWebAppPublicNetworkAccess = if ($useDisabledSandwich) { 'Disabled' } else { $WebAppPublicNetworkAccess }

  function Set-WebAppSelectVnetAndIps([switch]$AllowFailureSwitch) {
    $patchBody = New-TempFile (@{
      location   = $Location
      properties = @{
        publicNetworkAccess = 'Enabled'
        siteConfig          = @{
          publicNetworkAccess                    = 'Enabled'
          ipSecurityRestrictions                 = $permanentMainRules
          ipSecurityRestrictionsDefaultAction    = 'Deny'
          scmIpSecurityRestrictions              = $permanentScmRules
          scmIpSecurityRestrictionsDefaultAction = 'Deny'
          scmIpSecurityRestrictionsUseMain       = $false
        }
      }
    } | ConvertTo-Json -Depth 8 -Compress)
    if ($AllowFailureSwitch) {
      Invoke-Az rest --method patch --url "https://management.azure.com$webAppId`?api-version=2023-12-01" --body "@$patchBody" -o none -AllowFailure | Out-Null
    } else {
      Invoke-Az rest --method patch --url "https://management.azure.com$webAppId`?api-version=2023-12-01" --body "@$patchBody" -o none | Out-Null
      for ($pnaWait = 1; $pnaWait -le 8; $pnaWait++) {
        $curSitePna = Invoke-AzJson resource show --ids $webAppId --api-version 2023-12-01 -AllowFailure
        if ($curSitePna -and $curSitePna.properties -and $curSitePna.properties.publicNetworkAccess -eq 'Enabled') { break }
        Start-Sleep -Seconds 3
      }
    }
  }

  $compiledJson = Join-Path $PSScriptRoot 'azuredeploy.json'
  $bicepSource = Join-Path $PSScriptRoot 'main.bicep'
  if ($repoRoot -and (Test-Path $bicepSource)) {
    if ((-not (Test-Path $compiledJson)) -or ((Get-Item $bicepSource).LastWriteTimeUtc -gt (Get-Item $compiledJson).LastWriteTimeUtc)) {
      Invoke-Az bicep build --file $bicepSource --outfile $compiledJson | Out-Null
    }
  }
  $templateFile = if (Test-Path $compiledJson) { $compiledJson } elseif (Test-Path $bicepSource) { $bicepSource } else { throw 'Neither azuredeploy.json nor main.bicep found.' }

  $doRoleAssignments = [bool]$AssignRoleAssignments -and (-not $SkipRoleAssignments)
  $paramObj = @{
    '$schema'      = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'
    contentVersion = '1.0.0.0'
    parameters     = @{
      location                        = @{ value = $Location }
      webAppName                      = @{ value = $Name }
      pythonVersion                   = @{ value = $PythonVersion }
      appServicePlanSku               = @{ value = $AppServicePlanSku }
      enableAlwaysOn                  = @{ value = $enableAlwaysOn }
      existingAppServicePlanId        = @{ value = $existingPlanId }
      managedIdentityName             = @{ value = $(if ($ManagedIdentityName) { $ManagedIdentityName } else { '' }) }
      existingManagedIdentityId       = @{ value = $existingMiId }
      existingStorageAccountId        = @{ value = $existingStId }
      existingKeyVaultId              = @{ value = $existingKvId }
      dedicatedKeyVaultName           = @{ value = $dedicatedKvName }
      existingLogAnalyticsWorkspaceId = @{ value = $existingLawId }
      skipDiagnosticSettings          = @{ value = $skipDiagSettings }
      storageNamespaceOverride        = @{ value = $(if ($StorageNamespace) { $StorageNamespace } else { '' }) }
      webAppPublicNetworkAccess       = @{ value = $armWebAppPublicNetworkAccess }
      allowedIpCidrs                  = @{ value = @($AllowedIpCidrs | Where-Object { $_ }) }
      useOryxBuild                    = @{ value = [bool]$OryxBuild }
      enablePrivateNetworking         = @{ value = (-not $DisablePrivateNetworking) }
      authProvider                    = @{ value = $AuthProvider }
      useKeyVaultSecret               = @{ value = $UseKeyVaultSecret }
      adminUsername                   = @{ value = $AdminUsername }
      adminPasswordHash               = @{ value = $AdminPasswordHash }
      adminPassword                   = @{ value = $bicepPw }
      entraTenantId                   = @{ value = $(if ($EntraTenantId) { $EntraTenantId } else { $account.tenantId }) }
      entraClientId                   = @{ value = $(if ($EntraClientId) { $EntraClientId } else { '' }) }
      operatorObjectIds               = @{ value = (($OperatorObjectIds | Where-Object { $_ }) -join ',') }
      targetSubscriptionIds           = @{ value = ($TargetSubscriptionIds -join ',') }
      foundryEndpoint                 = @{ value = $FoundryEndpoint }
      foundryModelDeployment          = @{ value = $FoundryModelDeployment }
      scheduleCronExpression          = @{ value = $ScheduleCronExpression }
      enableMail                      = @{ value = $EnableMail }
      emailSenderAddress              = @{ value = $EmailSenderAddress }
      emailRecipientAddress           = @{ value = $EmailRecipientAddress }
      mailLogicAppSecretName          = @{ value = $MailLogicAppSecretName }
      vnetIntegrationSubnetId         = @{ value = $(if ($VnetIntegrationSubnetId) { $VnetIntegrationSubnetId } else { '' }) }
      vnetRouteAllEnabled             = @{ value = $VnetRouteAllEnabled }
      privateEndpointSubnetId         = @{ value = $(if ($PrivateEndpointSubnetId) { $PrivateEndpointSubnetId } else { '' }) }
      privateEndpointResourceGroup    = @{ value = $(if ($PrivateEndpointResourceGroup) { $PrivateEndpointResourceGroup } else { '' }) }
      enableWebAppPrivateEndpoint     = @{ value = $deployWebAppPeInTemplate }
      createStoragePrivateEndpoint    = @{ value = $createStoragePe }
      createKeyVaultPrivateEndpoint   = @{ value = $createKvPe }
      sitesPrivateDnsZoneId           = @{ value = $dnsZoneIds['sites'] }
      blobPrivateDnsZoneId            = @{ value = $dnsZoneIds['blob'] }
      vaultPrivateDnsZoneId           = @{ value = $dnsZoneIds['vault'] }
      tags                            = @{ value = $effectiveTags }
      appSettings                     = @{ value = ConvertTo-AppSettings (Get-ConfigProp $cfg 'appSettings') }
    }
  }
  $paramFile = New-TempFile ($paramObj | ConvertTo-Json -Depth 8)

  Write-Step "Validating infrastructure changes with ARM what-if ($(Split-Path $templateFile -Leaf))"
  Write-Host (Invoke-Az deployment group what-if -g $ResourceGroup --name "$appSlug-appservice-preview" --template-file $templateFile --parameters "@$paramFile")
  if ($WhatIfPreview) { return }

  if ($useDisabledSandwich) {
    $restorePostChangeAccessPending = $true
    if ($existingSite -and $existingSite.properties -and $existingSite.properties.publicNetworkAccess -ne 'Disabled') {
      Write-Step "Switching App Service Public Network Access to 'Disabled' before configuration changes (Azure Policy compliance)"
      $disablePatchBody = New-TempFile (@{
        location   = $Location
        properties = @{
          publicNetworkAccess = 'Disabled'
          siteConfig          = @{
            publicNetworkAccess                    = 'Disabled'
            ipSecurityRestrictions                 = $permanentMainRules
            ipSecurityRestrictionsDefaultAction    = 'Deny'
            scmIpSecurityRestrictions              = $permanentScmRules
            scmIpSecurityRestrictionsDefaultAction = 'Deny'
            scmIpSecurityRestrictionsUseMain       = $false
          }
        }
      } | ConvertTo-Json -Depth 8 -Compress)
      Invoke-Az rest --method patch --url "https://management.azure.com$webAppId`?api-version=2023-12-01" --body "@$disablePatchBody" -o none | Out-Null
      for ($disWait = 1; $disWait -le 8; $disWait++) {
        $curDisPna = Invoke-AzJson resource show --ids $webAppId --api-version 2023-12-01 -AllowFailure
        if ($curDisPna -and $curDisPna.properties -and $curDisPna.properties.publicNetworkAccess -eq 'Disabled') { break }
        Start-Sleep -Seconds 3
      }
    }
  }

  Write-Step 'Deploying App Service ARM template (with Public Network Access = Disabled)'
  $deployName = "$appSlug-appservice-$(Get-Date -Format 'yyyyMMddHHmmss')"
  $deployOutputs = Invoke-AzJson deployment group create -g $ResourceGroup --name $deployName --template-file $templateFile --parameters "@$paramFile" --query properties.outputs
  $principalId = $deployOutputs.principalId.value
  $miNameOut = if ($deployOutputs.PSObject.Properties['managedIdentityName']) { $deployOutputs.managedIdentityName.value } else { '' }
  $miClientIdOut = if ($deployOutputs.PSObject.Properties['managedIdentityClientId']) { $deployOutputs.managedIdentityClientId.value } else { '' }
  $hostName = $deployOutputs.webAppHostName.value
  $KeyVaultName = $deployOutputs.keyVaultName.value
  $StorageAccountName = $deployOutputs.storageAccountName.value
  $storageContainerName = $deployOutputs.storageContainerName.value
  $webAppPeId = if ($deployOutputs.PSObject.Properties['webAppPrivateEndpointId'] -and $deployOutputs.webAppPrivateEndpointId.value) { $deployOutputs.webAppPrivateEndpointId.value } else { $preExistingWebAppPeId }

  # The roles of the managed identity: assigned here on request, otherwise printed as commands at the end.
  $appRoles = @($TargetSubscriptionIds | ForEach-Object { @{ name = 'Reader'; id = $readerRoleId; scope = "/subscriptions/$_" } })
  if ($appRoles.Count -eq 0 -and $doRoleAssignments) {
    $appRoles += @{ name = 'Reader'; id = $readerRoleId; scope = "/subscriptions/$subscription" }
  } elseif ($appRoles.Count -eq 0) {
    $appRoles += @{ name = 'Reader (or once for each subscription: /subscriptions/<ID>)'; id = $readerRoleId; scope = '/providers/Microsoft.Management/managementGroups/<management group>' }
  }
  $foundryScope = if ($foundryAccountResourceId) { $foundryAccountResourceId } else { '<Foundry account>' }
  $projectScope = if ($fdProjectName) { "$foundryScope/projects/$fdProjectName" } else { "$foundryScope/projects/<project>" }
  # On the account, Foundry User would also open the projects of other applications.
  $appRoles += @{ name = 'Foundry User (formerly Azure AI User)'; id = $foundryUserRoleId; scope = $projectScope }
  $appRoles += @{ name = 'Reader'; id = $readerRoleId; scope = $foundryScope }
  $appRoles += @{ name = 'Storage Blob Data Contributor'; id = $blobContributorRoleId; scope = "$($deployOutputs.storageAccountId.value)/blobServices/default/containers/$storageContainerName" }
  if ($KeyVaultName) { $appRoles += @{ name = 'Key Vault Secrets User'; id = $secretsUserRoleId; scope = $deployOutputs.keyVaultId.value } }
  if ($doRoleAssignments) {
    # The CLI accepts an assignment that an administrator made before; an ARM deployment fails on it.
    Write-Step "Assigning roles to '$miNameOut'"
    foreach ($appRole in @($appRoles | Where-Object { $_.scope -notmatch '<' })) {
      try {
        Invoke-Az role assignment create --assignee-object-id $principalId --assignee-principal-type ServicePrincipal --role $appRole.id --scope $appRole.scope -o none | Out-Null
        Write-Host "    $($appRole.name) on $($appRole.scope)"
      } catch {
        Write-Warning "Could not assign $($appRole.name) on $($appRole.scope): $($_.Exception.Message)"
      }
    }
  }

  # Changes of the configuration belong here, while public access is off (KT Azure Policy).
  $refreshUrl = "https://management.azure.com$webAppId/config/configreferences/appsettings/refresh?api-version=2023-12-01"
  Invoke-Az rest --method post --url $refreshUrl -o none -AllowFailure | Out-Null

  if ($generatedBicepPw) {
    Write-Host "    Generated admin password (stored in dedicated Key Vault '$KeyVaultName', shown once): $bicepPw" -ForegroundColor Yellow
  }

  Write-Step 'Preparing the ZIP package'
  if (-not $PackagePath) {
    $bundledZip = Join-Path $PSScriptRoot "$appSlug.zip"
    if (Test-Path $bundledZip) {
      $PackagePath = $bundledZip
    } elseif ($repoRoot) {
      $PackagePath = Join-Path $repoRoot "artifacts\appservice\$appSlug.zip"
      if (-not $SkipBuild -or -not (Test-Path $PackagePath)) {
        & (Join-Path $PSScriptRoot 'Build-Package.ps1') -OutputPath $PackagePath -PythonVersion $PythonVersion
      }
    } else {
      throw "No prebuilt $appSlug.zip found beside Deploy-AppService.ps1."
    }
  }
  $shaPath = "$PackagePath.sha256"
  if (Test-Path $shaPath) {
    $expectedSha = ((Get-Content $shaPath -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
    $actualSha = (Get-FileHash -Path $PackagePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($expectedSha -and $expectedSha -ne $actualSha) { throw "SHA-256 mismatch for '$PackagePath'." }
  }

  $webAppPeIp = ''
  if ($webAppPeId) {
    $peDetail = Invoke-AzJson resource show --ids $webAppPeId --api-version 2024-05-01 -AllowFailure
    if ($peDetail -and $peDetail.properties.customDnsConfigs -and $peDetail.properties.customDnsConfigs.Count -gt 0 -and $peDetail.properties.customDnsConfigs[0].ipAddresses.Count -gt 0) {
      $webAppPeIp = [string]$peDetail.properties.customDnsConfigs[0].ipAddresses[0]
    }
  }

  $preState = (Invoke-Az webapp show -g $ResourceGroup -n $Name --query state -o tsv -AllowFailure)
  if ($preState -and $preState.Trim() -eq 'Stopped') {
    Invoke-Az webapp start -g $ResourceGroup -n $Name -o none | Out-Null
    Start-Sleep -Seconds 5
  }

  # curl stays silent (-s without -S): one line on stderr would end this script on PowerShell 5.1, even with 2>$null.
  $curlCmd = if (Get-Command curl.exe -ErrorAction SilentlyContinue) { 'curl.exe' } elseif (Get-Command curl -ErrorAction SilentlyContinue) { 'curl' } else { $null }
  $nullDevice = if ($env:OS -eq 'Windows_NT') { 'NUL' } else { '/dev/null' }
  $deployMode = 'arm_onedeploy'
  $useCurlResolve = $false

  if ($useDisabledSandwich) {
    Write-Step "Restoring App Service Public Network Access to 'Select Virtual Network and IP Addresses' ($($AllowedIpCidrs -join ', ')) after configuration changes"
    Set-WebAppSelectVnetAndIps
    $restorePostChangeAccessPending = $false
  }

  # A proxy can leave through several addresses, and IP services may report another one than App
  # Service sees. App Service names the address it refuses, so that address counts as well.
  $callerPublicIps = [System.Collections.Generic.List[string]]::new()
  $scmStatus = '000'
  function Add-CallerIp([string]$Address) {
    if ($Address -match '^\d{1,3}(\.\d{1,3}){3}$' -and -not $callerPublicIps.Contains($Address)) { $callerPublicIps.Add($Address) }
  }
  function Test-ScmReachable {
    $token = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
    $reachable = $true
    foreach ($try in 1..5) {
      $answer = (& $curlCmd -4 -s -D - -o $nullDevice -w 'status=%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $token" "https://$Name.scm.azurewebsites.net/api/deployments" 2>$null) -join "`n"
      if ($answer -match '(?im)^x-ms-forbidden-ip:\s*([\d.]+)') { Add-CallerIp $Matches[1] }
      $script:scmStatus = if ($answer -match 'status=(\d{3})') { $Matches[1] } else { '000' }
      if ($script:scmStatus -ne '200') { $reachable = $false }
      if ($script:scmStatus -eq '000') { break }
    }
    return $reachable
  }

  if ($curlCmd) {
    $maxProbes = if ($WebAppPublicNetworkAccess -eq 'Enabled' -or $isKtStgCloudwiz) { 8 } else { 4 }
    for ($pAttempt = 1; $pAttempt -le $maxProbes; $pAttempt++) {
      if (Test-ScmReachable) { $deployMode = 'kudu_direct'; break }
      $directHttpCode = $scmStatus
      $resolveHttpCode = ''
      if ($webAppPeIp) {
        $probeToken = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
        $resolveHttpCode = ((& $curlCmd -s -o $nullDevice -w '%{http_code}' --connect-timeout 4 --max-time 15 --resolve "$Name.scm.azurewebsites.net:443:$webAppPeIp" -H "Authorization: Bearer $probeToken" "https://$Name.scm.azurewebsites.net/api/deployments" 2>$null) -join '').Trim()
        if ($resolveHttpCode -eq '200') { $deployMode = 'kudu_resolve'; $useCurlResolve = $true; break }
      }
      if ($WebAppPublicNetworkAccess -eq 'Disabled' -and (-not $isKtStgCloudwiz) -and $directHttpCode -eq '403' -and ($resolveHttpCode -in @('', '000'))) { break }
      Start-Sleep -Seconds 6
    }
  }

  try {
    if ($deployMode -notin @('kudu_direct', 'kudu_resolve')) {
      if (-not $allowAppServiceIpRules) {
        $peHint = if ($webAppPeIp) { " ($webAppPeIp)" } else { '' }
        throw "Cannot reach Kudu Private Endpoint$peHint for '$Name' from this network. Temporary SCM IP allowlisting is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($ktStgCloudwizSubId); run Deploy-AppService.ps1 from an internal VNet/Jumpbox."
      }
      foreach ($ipSvc in @('https://api.ipify.org', 'https://ifconfig.me/ip', 'https://checkip.amazonaws.com')) {
        Add-CallerIp ((& $curlCmd -4 -fs --connect-timeout 4 --max-time 8 $ipSvc 2>$null) -join '').Trim()
      }
      if ($callerPublicIps.Count -eq 0) { throw "Cannot reach Kudu SCM for '$Name' and could not detect caller IPv4." }

      function Open-ScmForDeployer {
        Write-Step "Temporarily allowing deployer IP ($(($callerPublicIps | ForEach-Object { "$_/32" }) -join ', ')) on Kudu SCM alongside permanent IP allowlist (DefaultAction=Deny)"
        $scmTempRules = @()
        $tempIdx = 0
        foreach ($cip in $callerPublicIps) {
          $scmTempRules += @{ name = "temp-deployer-scm-$($tempIdx + 1)"; ipAddress = "$cip/32"; action = 'Allow'; priority = (80 + $tempIdx) }
          $tempIdx++
        }
        $scmTempRules += $permanentScmRules
        $openScmBody = New-TempFile (@{
          location   = $Location
          properties = @{
            publicNetworkAccess = 'Enabled'
            siteConfig          = @{
              publicNetworkAccess                    = 'Enabled'
              ipSecurityRestrictions                 = $permanentMainRules
              ipSecurityRestrictionsDefaultAction    = 'Deny'
              scmIpSecurityRestrictions              = $scmTempRules
              scmIpSecurityRestrictionsDefaultAction = 'Deny'
              scmIpSecurityRestrictionsUseMain       = $false
            }
          }
        } | ConvertTo-Json -Depth 8 -Compress)
        Invoke-Az rest --method patch --url "https://management.azure.com$webAppId`?api-version=2023-12-01" --body "@$openScmBody" -o none | Out-Null
        $script:tempScmOpened = $true
      }

      Open-ScmForDeployer
      $scmReady = $false
      for ($scmWait = 1; $scmWait -le 15; $scmWait++) {
        $knownIps = $callerPublicIps.Count
        if (Test-ScmReachable) { $scmReady = $true; break }
        if ($callerPublicIps.Count -gt $knownIps) { Open-ScmForDeployer } else { Start-Sleep -Seconds 6 }
      }
      if (-not $scmReady) { throw "Kudu SCM did not become reachable for $(($callerPublicIps | ForEach-Object { "$_/32" }) -join ', ')." }
      $deployMode = 'kudu_temp_scm_ip'
    }

    $kudu = "https://$Name.scm.azurewebsites.net/api/deployments"
    function Get-KuduDeployments {
      $tok = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
      $cArgs = @('-4', '-fs', '--connect-timeout', '8', '--max-time', '25')
      if ($useCurlResolve) { $cArgs += @('--resolve', "$Name.scm.azurewebsites.net:443:$webAppPeIp") }
      $cArgs += @('-H', "Authorization: Bearer $tok", $kudu)
      $rawJson = (& $curlCmd @cArgs 2>$null) -join "`n"
      $list = @()
      if ($rawJson) { foreach ($entry in @($rawJson | ConvertFrom-Json)) { $list += @($entry) } }
      return ,$list
    }

    for ($lockWait = 1; $lockWait -le 24; $lockWait++) {
      $inProgress = @(Get-KuduDeployments | Where-Object { $_ -and ($_.complete -eq $false) })
      if ($inProgress.Count -eq 0) { break }
      Start-Sleep -Seconds 8
    }

    $beforeDeployIds = @(Get-KuduDeployments | Where-Object { $_.id } | ForEach-Object { [string]$_.id })
    $uploadStartUtc = [DateTime]::UtcNow.AddSeconds(-5)

    Write-Step "Deploying the ZIP directly to App Service Kudu ($deployMode - zero Storage Account access)"
    function Send-Package {
      $deployToken = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
      $curlArgs = @('-4', '-s', '-o', $nullDevice, '-w', '%{http_code}', '--connect-timeout', '15', '--max-time', '900')
      if ($useCurlResolve) { $curlArgs += @('--resolve', "$Name.scm.azurewebsites.net:443:$webAppPeIp") }
      $curlArgs += @('-X', 'POST', '-H', "Authorization: Bearer $deployToken", '-H', 'Content-Type: application/octet-stream', '--data-binary', "@$PackagePath", "https://$Name.scm.azurewebsites.net/api/publish?type=zip&clean=true&restart=true&async=true")
      return ((& $curlCmd @curlArgs 2>$null) -join '').Trim()
    }
    $uploaded = $false
    for ($attempt = 1; $attempt -le 5 -and -not $uploaded; $attempt++) {
      $httpCode = Send-Package
      if ($LASTEXITCODE -eq 0 -and $httpCode -match '^20\d$') { $uploaded = $true }
      else {
        if ($attempt -eq 5) { throw "ZIP upload to Kudu failed after 5 attempts (last HTTP=$httpCode)." }
        if ($tempScmOpened) {
          $knownIps = $callerPublicIps.Count
          if (-not (Test-ScmReachable) -and $callerPublicIps.Count -gt $knownIps) { Open-ScmForDeployer }
        }
        Start-Sleep -Seconds 15
      }
    }

    Write-Step 'Waiting for Kudu extraction to finish'
    $deployed = $false
    for ($i = 1; $i -le 90 -and -not $deployed; $i++) {
      Start-Sleep -Seconds 8
      $items = Get-KuduDeployments
      if ($beforeDeployIds.Count -gt 0) {
        $items = @($items | Where-Object { $_.id -and ([string]$_.id -notin $beforeDeployIds) })
      } else {
        $items = @($items | Where-Object { $_.id -and $_.received_time -and ([DateTime]$_.received_time).ToUniversalTime() -ge $uploadStartUtc })
      }
      $latest = $items | Select-Object -First 1
      if ($latest -and $latest.complete) {
        if ($latest.status -ne 4) { throw "ZIP deployment $($latest.id) failed: $($latest.status_text)." }
        $deployed = $true
      } elseif ($i -in 30, 60) {
        # Kudu can restart once more after a change of the settings. The deployment it was unpacking then
        # never ends. While one is really running, Kudu refuses another upload.
        Write-Host '    No result yet; uploading the package again.'
        Send-Package | Out-Null
      }
    }
    if (-not $deployed) { throw "The ZIP deployment did not finish. Its state: https://$Name.scm.azurewebsites.net/api/deployments" }
  } finally {
    if ($tempScmOpened) {
      Write-Step "Removing temporary caller SCM rule while preserving configured access (publicNetworkAccess=$WebAppPublicNetworkAccess)"
      $defaultAct = if ($WebAppPublicNetworkAccess -eq 'Disabled' -or $permanentMainRules.Count -gt 0 -or $permanentScmRules.Count -gt 0) { 'Deny' } else { 'Allow' }
      $closeScmBody = New-TempFile (@{
        location   = $Location
        properties = @{
          publicNetworkAccess = $WebAppPublicNetworkAccess
          siteConfig          = @{
            publicNetworkAccess                    = $WebAppPublicNetworkAccess
            ipSecurityRestrictions                 = $permanentMainRules
            ipSecurityRestrictionsDefaultAction    = $defaultAct
            scmIpSecurityRestrictions              = $permanentScmRules
            scmIpSecurityRestrictionsDefaultAction = $defaultAct
            scmIpSecurityRestrictionsUseMain       = $false
          }
        }
      } | ConvertTo-Json -Depth 8 -Compress)
      Invoke-Az rest --method patch --url "https://management.azure.com$webAppId`?api-version=2023-12-01" --body "@$closeScmBody" -o none -AllowFailure | Out-Null
    }
  }

  $healthUrl = "https://$hostName/api/health"
  $startResult = 'unverified'
  if (-not $NoWaitHealth) {
    Write-Step 'Waiting until the new version runs'
    $statusUrl = "https://management.azure.com$webAppId/deploymentStatus/$($latest.id)?api-version=2023-12-01"
    $appResolveArgs = if ($useCurlResolve) { @('--resolve', "${hostName}:443:$webAppPeIp") } else { @() }
    $startResult = Wait-AppStart $statusUrl $healthUrl ([DateTime]$latest.start_time).ToUniversalTime() $appResolveArgs
  }
  if ($KeyVaultName -and $doRoleAssignments) {
    Write-Step "Waiting until the app can read the secrets in '$KeyVaultName'"
    Wait-VaultReferences $refreshUrl
  }

  if ($startResult -eq 'unverified') {
    Write-Host "`nDeployment finished, but the app start is NOT verified." -ForegroundColor Yellow
    Write-Host "  Open $healthUrl from an allowed network. HTTP 200 means that the app is running."
  } else {
    Write-Host "`nDeployment succeeded ($startResult)." -ForegroundColor Green
  }
  Write-Host "  URL:             https://$hostName"
  if ($webAppPeIp) { Write-Host "  Private IP:      $webAppPeIp (groupIds: sites)" }
  Write-Host "  Public Access:   $WebAppPublicNetworkAccess"
  Write-Host "  Auth Provider:   $AuthProvider (Admin user: $AdminUsername)"
  Write-Host "  Identity Type:   UserAssigned (SystemAssigned=Disabled)"
  Write-Host "  Managed ID:      $miNameOut (principalId=$principalId, clientId=$miClientIdOut)"
  Write-Host "  Storage:         $StorageAccountName (container=$storageContainerName)"
  if ($EnableMail -and [string]::IsNullOrWhiteSpace($MailLogicAppSecretName)) {
    Write-Host "  Mail Transport:  Microsoft Graph sendMail (sender=$(if ($EmailSenderAddress) { $EmailSenderAddress } else { '<set EMAIL_SENDER_ADDRESS>' }))"
  } elseif ($EnableMail) {
    Write-Host "  Mail Transport:  Shared Logic App Relay (secret=$MailLogicAppSecretName)"
  } else {
    Write-Host "  Mail Transport:  Disabled (MAIL_ENABLED=false)"
  }
  if ($KeyVaultName) { Write-Host "  Dedicated KV:    $KeyVaultName" }
  if (-not $doRoleAssignments) {
    Write-Host "`n[For the RBAC administrator] Assign the roles of the managed identity '$miNameOut' (principalId=$principalId), then restart the app:" -ForegroundColor Yellow
    foreach ($appRole in $appRoles) {
      Write-Host "  # $($appRole.name)"
      Write-Host "  az role assignment create --assignee-object-id $principalId --assignee-principal-type ServicePrincipal --role $($appRole.id) --scope '$($appRole.scope)'"
    }
    if ($KeyVaultName) {
      Write-Host '  # About 10 minutes later. A restart alone does not read the secrets again.'
      Write-Host "  az rest --method post --url '$refreshUrl'"
    }
    Write-Host "  az webapp restart -g $ResourceGroup -n $Name"
  } elseif ($TargetSubscriptionIds.Count -eq 0) {
    Write-Host "`nThe app reads only '$($account.name)' so far. Assign Reader on further subscriptions or their management group to inspect them." -ForegroundColor Yellow
  }
  if ($EnableMail -and [string]::IsNullOrWhiteSpace($MailLogicAppSecretName)) {
    Write-Host "`n[For the Microsoft 365 administrator] Grant the Microsoft Graph application permission Mail.Send (b633e1c5-b582-4048-a93e-9f11b44c7e96) to principalId=$principalId, optionally limited to the sender mailbox '$EmailSenderAddress' with Exchange Online Application RBAC." -ForegroundColor Yellow
  }
  Write-Host "`nOpen https://$hostName/admin and select 'Run diagnostics' to publish the agents and verify every connection." -ForegroundColor Green
} finally {
  if (($restorePostChangeAccessPending -and $existingSite -and $webAppId) -and (-not $tempScmOpened)) {
    Write-Step "Restoring App Service Public Network Access to 'Select Virtual Network and IP Addresses' after interrupted change"
    Set-WebAppSelectVnetAndIps -AllowFailureSwitch
  }
  foreach ($file in $tempFiles) { Remove-Item $file -ErrorAction SilentlyContinue }
}
