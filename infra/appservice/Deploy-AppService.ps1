<#
.SYNOPSIS
  KT Landing Zone & Shared MSP Infrastructure — Contributor-only, zero-Storage-write, idempotent/resumable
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
  [switch]$AutoDiscoverShared,
  [switch]$WhatIfPreview,
  [string[]]$TargetSubscriptionIds = @(),
  [string]$FoundryEndpoint = '',
  [string]$FoundryAgentName = 'azbrief-analysis-hosted',
  [string]$FoundryAgentVersion = '',
  [string]$ScheduleCronExpression = '0 2 * * *',
  [bool]$EnableMail = $false,
  [string]$EmailSenderAddress = '',
  [string]$EmailRecipientAddress = '',
  [string]$MailLogicAppSecretName = 'shared-mail-relay-callback-url',
  [string]$VnetIntegrationSubnetId,
  [string]$VnetIntegrationSubnetName = '',
  [string]$VnetIntegrationSubnetPrefix = '',
  [bool]$VnetRouteAllEnabled = $false,
  [string]$PrivateEndpointSubnetId,
  [string]$PrivateEndpointResourceGroup,
  [bool]$EnableWebAppPrivateEndpoint = $true,
  [bool]$CreateMissingSharedPrivateEndpoints = $true,
  [bool]$ResourceScopedDataPlaneRbac = $true,
  [ValidateSet('3.12', '3.13', '3.14')][string]$PythonVersion = '3.12',
  [ValidateSet('password', 'entra')][string]$AuthProvider = 'password',
  [bool]$UseKeyVaultSecret = $false,
  [string]$AdminUsername = 'admin',
  [string]$AdminPasswordHash = 'scrypt:32768:8:3:6BICPs0umHl3OTzNk91yeg:QPce6VZ1MXMvPuUwoP1-pvUYUIfcuwNmvLevjSBd6h8',
  [securestring]$AdminPassword,
  [switch]$RotateAdminPassword,
  [string]$EntraTenantId,
  [string]$EntraClientId,
  [string[]]$OperatorObjectIds = @(),
  [switch]$OryxBuild,
  [switch]$DisablePrivateNetworking,
  [switch]$NoWaitHealth,
  [string]$PackagePath,
  [string]$PackageUri,
  [switch]$SkipBuild,
  [switch]$AssignRoleAssignments,
  [switch]$SkipRoleAssignments,
  [hashtable]$Tags = @{}
)

$ErrorActionPreference = 'Stop'
$appSlug = 'azbrief'
$parentDir = Split-Path -Parent $PSScriptRoot
$candidateRoot = if ($parentDir) { Split-Path -Parent $parentDir } else { $null }
$repoRoot = if ($candidateRoot -and (Test-Path $candidateRoot) -and ((Test-Path (Join-Path $candidateRoot 'pyproject.toml')) -or (Test-Path (Join-Path $candidateRoot 'requirements.txt')))) {
  (Resolve-Path $candidateRoot).Path
} else {
  $null
}
$tempFiles = New-Object System.Collections.Generic.List[string]

function Write-Step([string]$Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }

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

function Normalize-Location([string]$Value) { return ($Value -replace '\s', '').ToLowerInvariant() }

function Get-ConfigProp($Obj, [string]$PropName) {
  if ($null -eq $Obj) { return $null }
  $prop = $Obj.PSObject.Properties[$PropName]
  if ($null -eq $prop) { return $null }
  return $prop.Value
}

try {
  if (-not $ConfigFile) {
    $defaultCfg = Join-Path $PSScriptRoot 'deploy.config.json'
    if (Test-Path $defaultCfg) { $ConfigFile = $defaultCfg }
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
    if (-not $PSBoundParameters.ContainsKey('AutoDiscoverShared') -and $null -ne (Get-ConfigProp $cfg 'autoDiscoverShared')) {
      if ([bool](Get-ConfigProp $cfg 'autoDiscoverShared')) { $AutoDiscoverShared = [switch]::Present }
    }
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
      $kvRgVal = Get-ConfigProp $cfg 'keyVaultResourceGroup'; if (-not $kvRgVal) { $kvRgVal = $sharedRgCfg }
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
    if (-not $PSBoundParameters.ContainsKey('FoundryAgentName') -and (Get-ConfigProp $cfg 'foundryAgentName')) { $FoundryAgentName = [string](Get-ConfigProp $cfg 'foundryAgentName') }
    if (-not $PSBoundParameters.ContainsKey('FoundryAgentVersion') -and (Get-ConfigProp $cfg 'foundryAgentVersion')) { $FoundryAgentVersion = [string](Get-ConfigProp $cfg 'foundryAgentVersion') }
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
    if (-not $PSBoundParameters.ContainsKey('PackageUri') -and (Get-ConfigProp $cfg 'packageUri')) { $PackageUri = [string](Get-ConfigProp $cfg 'packageUri') }
    $cfgTags = Get-ConfigProp $cfg 'tags'
    if ($cfgTags) {
      $mergedCfgTags = @{}
      foreach ($p in $cfgTags.PSObject.Properties) {
        if (-not $p.Name.StartsWith('_')) { $mergedCfgTags[$p.Name] = [string]$p.Value }
      }
      foreach ($k in $Tags.Keys) { $mergedCfgTags[$k] = [string]$Tags[$k] }
      $Tags = $mergedCfgTags
    }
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

  Write-Step 'Checking Azure CLI context'
  if (-not (Get-Command az -ErrorAction SilentlyContinue)) { throw 'Azure CLI (az) was not found.' }
  if ($SubscriptionId) { Invoke-Az account set --subscription $SubscriptionId | Out-Null }
  $account = Invoke-AzJson account show
  if (-not $account) { throw "Run 'az login' first." }
  $subscription = $account.id
  $ktTenantId = 'e6c9ec09-8430-4a99-bf15-242bc089b409'
  $ktStgCloudwizSubId = '85917d52-02ad-493b-a2f7-d6180b0750aa'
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
  $hasAllowedIps = (@($AllowedIpCidrs | Where-Object { $_ }).Count -gt 0)
  $isKtTenant = ($account.tenantId -and $account.tenantId.ToLowerInvariant() -eq $ktTenantId)
  $isKtStgCloudwiz = ($subscription.ToLowerInvariant() -eq $ktStgCloudwizSubId)
  $isDevCiRbacMode = ([bool]$AssignRoleAssignments -and (-not $SkipRoleAssignments))
  $allowAppServiceIpRules = $isKtStgCloudwiz -or (-not $isKtTenant)
  if ($hasAllowedIps -and (-not $allowAppServiceIpRules)) {
    throw "Adding allowed IPs (allowedIpCidrs) to App Service is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($ktStgCloudwizSubId). Keep webAppPublicNetworkAccess='Disabled' and allowedIpCidrs=[] in subscription '$subscription'."
  }
  if ((-not $isDevCiRbacMode) -and ($WebAppPublicNetworkAccess -ne 'Disabled') -and (-not $allowAppServiceIpRules)) {
    throw "Enabling App Service publicNetworkAccess is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($ktStgCloudwizSubId). Keep webAppPublicNetworkAccess='Disabled' in subscription '$subscription'."
  }

  $existingPlanId = Resolve-ResourceId $AppServicePlan 'Microsoft.Web/serverfarms' $AppServicePlanResourceGroup
  $existingMiId = Resolve-ResourceId $ExistingManagedIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities' $ManagedIdentityResourceGroup
  $existingKvId = Resolve-ResourceId $KeyVaultName 'Microsoft.KeyVault/vaults' $KeyVaultResourceGroup
  $existingStId = Resolve-ResourceId $StorageAccountName 'Microsoft.Storage/storageAccounts' $StorageAccountResourceGroup
  $existingLawId = Resolve-ResourceId $LogAnalyticsWorkspace 'Microsoft.OperationalInsights/workspaces' $LogAnalyticsWorkspaceResourceGroup

  Wait-ActiveGroupDeployments $ResourceGroup "$appSlug-appservice-"
  if ($existingStId) { Wait-ActiveGroupDeployments (($existingStId -split '/')[4]) 'app-' }
  if ($existingKvId) { Wait-ActiveGroupDeployments (($existingKvId -split '/')[4]) 'app-' }

  $webAppId = "/subscriptions/$subscription/resourceGroups/$ResourceGroup/providers/Microsoft.Web/sites/$Name"
  $rgExists = ((Invoke-Az group exists -n $ResourceGroup).Trim() -eq 'true')
  $existingSite = if ($rgExists) { Invoke-AzJson resource show --ids $webAppId --api-version 2023-12-01 -AllowFailure } else { $null }
  if ($existingSite) {
    Write-Host "    Existing Web App '$Name' detected (state=$($existingSite.properties.state)); resuming idempotently."
    if (-not $existingPlanId -and $existingSite.properties.serverFarmId) {
      $existingPlanId = [string]$existingSite.properties.serverFarmId
      Write-Host "    Reusing existing App Service Plan on '$Name': $existingPlanId"
    }
    if (-not $VnetIntegrationSubnetId -and $existingSite.properties.virtualNetworkSubnetId) {
      $VnetIntegrationSubnetId = [string]$existingSite.properties.virtualNetworkSubnetId
      Write-Host "    Reusing existing VNet integration subnet on '$Name': $VnetIntegrationSubnetId"
    }
    if ($WebAppPublicNetworkAccess -eq 'Enabled' -and (-not $AllowedIpCidrs -or $AllowedIpCidrs.Count -eq 0)) {
      $existingWebCfg = Invoke-AzJson rest --method get --url "https://management.azure.com$webAppId/config/web?api-version=2023-12-01" -AllowFailure
      if ($existingWebCfg -and $existingWebCfg.properties -and $existingWebCfg.properties.ipSecurityRestrictions) {
        $preservedIps = @($existingWebCfg.properties.ipSecurityRestrictions | Where-Object {
          $_.action -eq 'Allow' -and $_.ipAddress -and $_.ipAddress -ne 'Any' -and $_.ipAddress -notlike '*:*'
        } | ForEach-Object { [string]$_.ipAddress })
        if ($preservedIps.Count -gt 0) { $AllowedIpCidrs = $preservedIps }
      }
    }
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
    if (-not $VnetIntegrationSubnetId) {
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

  if (-not $VnetIntegrationSubnetId -and $PrivateEndpointSubnetId) {
    $peVnetId = ($PrivateEndpointSubnetId -split '/subnets/')[0]
    $peVnetObj = Invoke-AzJson network vnet show --ids $peVnetId -AllowFailure
    if ($peVnetObj) {
      $delegatedSubs = @($peVnetObj.subnets | Where-Object { $_.delegations | Where-Object { $_.serviceName -eq 'Microsoft.Web/serverFarms' } })
      $preferred = @($delegatedSubs | Where-Object { $_.name -notmatch 'logic' })
      if ($VnetIntegrationSubnetName -and $VnetIntegrationSubnetPrefix) {
        $existingNamedSub = @($peVnetObj.subnets | Where-Object { $_.name -eq $VnetIntegrationSubnetName }) | Select-Object -First 1
        if ($existingNamedSub) {
          $VnetIntegrationSubnetId = [string]$existingNamedSub.id
        } else {
          $vnetPartsArr = $peVnetId -split '/'
          $createdSub = Invoke-AzJson network vnet subnet create -g $vnetPartsArr[4] --vnet-name $vnetPartsArr[8] -n $VnetIntegrationSubnetName --address-prefixes $VnetIntegrationSubnetPrefix --delegations 'Microsoft.Web/serverFarms'
          $VnetIntegrationSubnetId = [string]$createdSub.id
        }
      } elseif ($preferred.Count -ge 1) {
        $VnetIntegrationSubnetId = [string]$preferred[0].id
      } elseif ($delegatedSubs.Count -ge 1) {
        $VnetIntegrationSubnetId = [string]$delegatedSubs[0].id
      }
    }
  }

  if ($VnetIntegrationSubnetId) {
    $subnetObj = Invoke-AzJson network vnet subnet show --ids $VnetIntegrationSubnetId
    $addrPrefix = if ($subnetObj.addressPrefix) { [string]$subnetObj.addressPrefix } elseif ($subnetObj.addressPrefixes) { [string]$subnetObj.addressPrefixes[0] } else { '' }
    if ($addrPrefix -match '/(\d+)$' -and ([int]$Matches[1] -gt 28)) {
      throw "VNet integration subnet '$($subnetObj.name)' ($addrPrefix) is smaller than /28."
    }
    $delegations = @($subnetObj.delegations | Where-Object { $_.serviceName -eq 'Microsoft.Web/serverFarms' })
    if ($delegations.Count -eq 0) {
      $usedIpConfigs = @($subnetObj.ipConfigurations).Count + @($subnetObj.privateEndpoints).Count
      if (@($subnetObj.delegations).Count -gt 0 -or $usedIpConfigs -gt 0) {
        throw "Subnet '$($subnetObj.name)' cannot be delegated to Microsoft.Web/serverFarms because it already contains resources or another delegation."
      }
      Invoke-Az network vnet subnet update --ids $VnetIntegrationSubnetId --delegations 'Microsoft.Web/serverFarms' -o none | Out-Null
    }
  }

  if ($PrivateEndpointSubnetId) {
    $peSubId = ($PrivateEndpointSubnetId -split '/')[2]
    if ($peSubId.ToLowerInvariant() -ne $subscription.ToLowerInvariant()) {
      throw "Private Endpoint subnet '$PrivateEndpointSubnetId' is in subscription '$peSubId', violating Cross-Subscription Private Endpoint Deny policies."
    }
  }

  $missingStorageGroups = @()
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
      $missingStorageGroups = @('blob' | Where-Object { $haveGroups -notcontains $_ })
      if (-not ($PrivateEndpointSubnetId -and $CreateMissingSharedPrivateEndpoints)) { $missingStorageGroups = @() }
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

  $dnsZoneIds = @{ sites = ''; blob = ''; table = ''; queue = ''; vault = '' }
  $targetVnetId = if ($PrivateEndpointSubnetId) { ($PrivateEndpointSubnetId -split '/subnets/')[0] } elseif ($VnetIntegrationSubnetId) { ($VnetIntegrationSubnetId -split '/subnets/')[0] } else { '' }
  if ($targetVnetId -and $PrivateEndpointSubnetId) {
    $subZones = @(Invoke-AzJson network private-dns zone list -AllowFailure)
    $zoneMap = @{
      sites = 'privatelink.azurewebsites.net'
      blob  = 'privatelink.blob.core.windows.net'
      table = 'privatelink.table.core.windows.net'
      queue = 'privatelink.queue.core.windows.net'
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
        if (-not $p.Name.StartsWith('hidden-')) { $effectiveTags[$p.Name] = [string]$p.Value }
      }
    }
  }
  if ($existingSite -and $existingSite.tags) {
    foreach ($p in $existingSite.tags.PSObject.Properties) {
      if (-not $p.Name.StartsWith('hidden-') -and $p.Name -ne 'Name') { $effectiveTags[$p.Name] = [string]$p.Value }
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
  if ($AuthProvider -eq 'password') {
    if ($AdminPassword) {
      $bicepPw = [Net.NetworkCredential]::new('', $AdminPassword).Password
    } elseif ($UseKeyVaultSecret) {
      $existingSecretFound = $false
      if (-not $RotateAdminPassword) {
        if ($existingKvId -and ($null -ne (Invoke-Az rest --method get --url "https://management.azure.com$existingKvId/secrets/$Name-admin-password?api-version=2023-07-01" -o none -AllowFailure))) {
          $existingSecretFound = $true
        }
      }
      if (-not $existingSecretFound) {
        $bytes = New-Object byte[] 24
        [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $alphabet = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'
        $bicepPw = -join ($bytes | ForEach-Object { $alphabet[$_ % $alphabet.Length] })
        $generatedBicepPw = $true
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
      existingLogAnalyticsWorkspaceId = @{ value = $existingLawId }
      skipDiagnosticSettings          = @{ value = $skipDiagSettings }
      storageNamespaceOverride        = @{ value = $(if ($StorageNamespace) { $StorageNamespace } else { '' }) }
      webAppPublicNetworkAccess       = @{ value = $WebAppPublicNetworkAccess }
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
      foundryAgentName                = @{ value = $FoundryAgentName }
      foundryAgentVersion             = @{ value = $FoundryAgentVersion }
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
      storagePrivateEndpointGroups    = @{ value = @($missingStorageGroups) }
      createKeyVaultPrivateEndpoint   = @{ value = $createKvPe }
      sitesPrivateDnsZoneId           = @{ value = $dnsZoneIds['sites'] }
      blobPrivateDnsZoneId            = @{ value = $dnsZoneIds['blob'] }
      tablePrivateDnsZoneId           = @{ value = $dnsZoneIds['table'] }
      queuePrivateDnsZoneId           = @{ value = $dnsZoneIds['queue'] }
      vaultPrivateDnsZoneId           = @{ value = $dnsZoneIds['vault'] }
      assignDataPlaneRbac             = @{ value = $doRoleAssignments }
      resourceScopedDataPlaneRbac     = @{ value = $ResourceScopedDataPlaneRbac }
      tags                            = @{ value = $effectiveTags }
    }
  }
  $paramFile = New-TempFile ($paramObj | ConvertTo-Json -Depth 8)

  Write-Step "Validating infrastructure changes with ARM what-if ($(Split-Path $templateFile -Leaf))"
  Write-Host (Invoke-Az deployment group what-if -g $ResourceGroup --name "$appSlug-appservice-preview" --template-file $templateFile --parameters "@$paramFile")
  if ($WhatIfPreview) { return }

  Write-Step 'Deploying App Service ARM template'
  $deployName = "$appSlug-appservice-$(Get-Date -Format 'yyyyMMddHHmmss')"
  $deployOutputs = Invoke-AzJson deployment group create -g $ResourceGroup --name $deployName --template-file $templateFile --parameters "@$paramFile" --query properties.outputs
  $principalId = $deployOutputs.principalId.value
  $miNameOut = if ($deployOutputs.PSObject.Properties['managedIdentityName']) { $deployOutputs.managedIdentityName.value } else { '' }
  $miClientIdOut = if ($deployOutputs.PSObject.Properties['managedIdentityClientId']) { $deployOutputs.managedIdentityClientId.value } else { '' }
  $hostName = $deployOutputs.webAppHostName.value
  $KeyVaultName = $deployOutputs.keyVaultName.value
  $StorageAccountName = $deployOutputs.storageAccountName.value
  $storageContainerName = $deployOutputs.storageContainerName.value
  $secretName = $deployOutputs.keyVaultEntryName.value
  $webAppPeId = if ($deployOutputs.PSObject.Properties['webAppPrivateEndpointId'] -and $deployOutputs.webAppPrivateEndpointId.value) { $deployOutputs.webAppPrivateEndpointId.value } else { $preExistingWebAppPeId }

  if ($generatedBicepPw) {
    Write-Host "    Generated admin password (stored in Key Vault '$KeyVaultName', shown once): $bicepPw" -ForegroundColor Yellow
  }

  if (-not $PackageUri) {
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

  $curlCmd = if (Get-Command curl.exe -ErrorAction SilentlyContinue) { 'curl.exe' } elseif (Get-Command curl -ErrorAction SilentlyContinue) { 'curl' } else { $null }
  $nullDevice = if ($env:OS -eq 'Windows_NT') { 'NUL' } else { '/dev/null' }
  $deployMode = 'arm_onedeploy'
  $useCurlResolve = $false

  if (-not $PackageUri -and $curlCmd) {
    for ($pAttempt = 1; $pAttempt -le 4; $pAttempt++) {
      $probeToken = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
      $directHttpCode = ((& $curlCmd -sS -o $nullDevice -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $probeToken" "https://$Name.scm.azurewebsites.net/api/deployments" 2>$null) -join '').Trim()
      if ($directHttpCode -eq '200') { $deployMode = 'kudu_direct'; break }
      $resolveHttpCode = ''
      if ($webAppPeIp) {
        $resolveHttpCode = ((& $curlCmd -sS -o $nullDevice -w '%{http_code}' --connect-timeout 4 --max-time 15 --resolve "$Name.scm.azurewebsites.net:443:$webAppPeIp" -H "Authorization: Bearer $probeToken" "https://$Name.scm.azurewebsites.net/api/deployments" 2>$null) -join '').Trim()
        if ($resolveHttpCode -eq '200') { $deployMode = 'kudu_resolve'; $useCurlResolve = $true; break }
      }
      if ($WebAppPublicNetworkAccess -eq 'Disabled' -and $directHttpCode -eq '403' -and ($resolveHttpCode -in @('', '000'))) { break }
      Start-Sleep -Seconds 6
    }
  }

  $tempScmOpened = $false
  $inboundRulesForRestore = @()
  $idxRule = 0
  foreach ($cidrItem in @($AllowedIpCidrs | Where-Object { $_ })) {
    $idxRule++
    $normCidr = if ($cidrItem -match '/') { [string]$cidrItem } else { "$cidrItem/32" }
    $inboundRulesForRestore += @{ name = "allow-client-$idxRule"; ipAddress = $normCidr; action = 'Allow'; priority = (100 + (($idxRule - 1) * 10)) }
  }

  try {
    if (-not $PackageUri -and $deployMode -notin @('kudu_direct', 'kudu_resolve')) {
      if (-not $allowAppServiceIpRules) {
        $peHint = if ($webAppPeIp) { " ($webAppPeIp)" } else { '' }
        throw "Cannot reach Kudu Private Endpoint$peHint for '$Name' from this network. Temporary SCM IP allowlisting is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($ktStgCloudwizSubId); run Deploy-AppService.ps1 from an internal VNet/Jumpbox."
      }
      $callerPublicIp = ''
      foreach ($ipSvc in @('https://api.ipify.org', 'https://ifconfig.me/ip')) {
        $candidateIp = ((& $curlCmd -4 -fsS --connect-timeout 4 --max-time 8 $ipSvc 2>$null) -join '').Trim()
        if ($candidateIp -match '^\d{1,3}(\.\d{1,3}){3}$') { $callerPublicIp = $candidateIp; break }
      }
      if (-not $callerPublicIp) { throw "Cannot reach Kudu SCM for '$Name' and could not detect caller IPv4." }

      Write-Step "Temporarily allowing deployer IP ($callerPublicIp/32) on Kudu SCM only (DefaultAction=Deny)"
      $scmTempRules = @(@{ name = 'temp-deployer-scm'; ipAddress = "$callerPublicIp/32"; action = 'Allow'; priority = 90 }) + $inboundRulesForRestore
      $openScmBody = New-TempFile (@{
        location   = $Location
        properties = @{
          publicNetworkAccess = 'Enabled'
          siteConfig          = @{
            publicNetworkAccess                    = 'Enabled'
            ipSecurityRestrictions                 = $inboundRulesForRestore
            ipSecurityRestrictionsDefaultAction    = 'Deny'
            scmIpSecurityRestrictions              = $scmTempRules
            scmIpSecurityRestrictionsDefaultAction = 'Deny'
            scmIpSecurityRestrictionsUseMain       = $false
          }
        }
      } | ConvertTo-Json -Depth 8 -Compress)
      Invoke-Az rest --method patch --url "https://management.azure.com$webAppId`?api-version=2023-12-01" --body "@$openScmBody" -o none | Out-Null
      $tempScmOpened = $true

      $scmReady = $false
      for ($scmWait = 1; $scmWait -le 15; $scmWait++) {
        $probeToken = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
        $c = ((& $curlCmd -4 -sS -o $nullDevice -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $probeToken" "https://$Name.scm.azurewebsites.net/api/deployments" 2>$null) -join '').Trim()
        if ($c -eq '200') { $scmReady = $true; break }
        Start-Sleep -Seconds 6
      }
      if (-not $scmReady) { throw "Kudu SCM did not become reachable for $callerPublicIp/32 within 90 seconds." }
      $deployMode = 'kudu_temp_scm_ip'
    }

    $kudu = "https://$Name.scm.azurewebsites.net/api/deployments"
    function Get-KuduDeployments {
      $tok = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
      $cArgs = @('-4', '-fsS', '--connect-timeout', '8', '--max-time', '25')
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

    Write-Step "Deploying the ZIP directly to App Service Kudu ($deployMode — zero Storage Account access)"
    $publishUrl = "https://$Name.scm.azurewebsites.net/api/publish?type=zip&clean=true&restart=true&async=true"
    $uploaded = $false
    for ($attempt = 1; $attempt -le 5 -and -not $uploaded; $attempt++) {
      $deployToken = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
      $curlArgs = @('-4', '-sS', '-o', $nullDevice, '-w', '%{http_code}', '--connect-timeout', '15', '--max-time', '900')
      if ($useCurlResolve) { $curlArgs += @('--resolve', "$Name.scm.azurewebsites.net:443:$webAppPeIp") }
      $curlArgs += @('-X', 'POST', '-H', "Authorization: Bearer $deployToken", '-H', 'Content-Type: application/octet-stream', '--data-binary', "@$PackagePath", $publishUrl)
      $httpCode = ((& $curlCmd @curlArgs 2>$null) -join '').Trim()
      if ($LASTEXITCODE -eq 0 -and $httpCode -match '^20\d$') { $uploaded = $true }
      else {
        if ($attempt -eq 5) { throw "ZIP upload to Kudu failed after 5 attempts (last HTTP=$httpCode)." }
        Start-Sleep -Seconds 15
      }
    }

    Write-Step 'Waiting for Kudu extraction to finish'
    $deployed = $false
    for ($i = 1; $i -le 60 -and -not $deployed; $i++) {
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
      }
    }
    if (-not $deployed) { throw 'The ZIP deployment did not finish within 8 minutes.' }
  } finally {
    if ($tempScmOpened) {
      Write-Step "Restoring Web App & SCM network lockdown (publicNetworkAccess=$WebAppPublicNetworkAccess)"
      $defaultAct = if ($WebAppPublicNetworkAccess -eq 'Disabled' -or $inboundRulesForRestore.Count -gt 0) { 'Deny' } else { 'Allow' }
      $closeScmBody = New-TempFile (@{
        location   = $Location
        properties = @{
          publicNetworkAccess = $WebAppPublicNetworkAccess
          siteConfig          = @{
            publicNetworkAccess                    = $WebAppPublicNetworkAccess
            ipSecurityRestrictions                 = $inboundRulesForRestore
            ipSecurityRestrictionsDefaultAction    = $defaultAct
            scmIpSecurityRestrictions              = $inboundRulesForRestore
            scmIpSecurityRestrictionsDefaultAction = $defaultAct
            scmIpSecurityRestrictionsUseMain       = $false
          }
        }
      } | ConvertTo-Json -Depth 8 -Compress)
      Invoke-Az rest --method patch --url "https://management.azure.com$webAppId`?api-version=2023-12-01" --body "@$closeScmBody" -o none -AllowFailure | Out-Null
    }
  }

  Write-Step 'Restarting Web App and refreshing Key Vault secret references'
  Invoke-Az webapp restart -g $ResourceGroup -n $Name -o none | Out-Null
  Invoke-Az rest --method post --url "https://management.azure.com/subscriptions/$subscription/resourceGroups/$ResourceGroup/providers/Microsoft.Web/sites/$Name/config/configreferences/appsettings/refresh?api-version=2023-12-01" -o none -AllowFailure | Out-Null

  Write-Host "`nDeployment succeeded." -ForegroundColor Green
  Write-Host "  URL:             https://$hostName"
  if ($webAppPeIp) { Write-Host "  Private IP:      $webAppPeIp (groupIds: sites)" }
  Write-Host "  Public Access:   $WebAppPublicNetworkAccess"
  Write-Host "  Auth Provider:   $AuthProvider (Admin user: $AdminUsername)"
  Write-Host "  Identity Type:   UserAssigned (SystemAssigned=Disabled)"
  Write-Host "  Managed ID:      $miNameOut (principalId=$principalId, clientId=$miClientIdOut)"
  Write-Host "  Storage:         $StorageAccountName (container=$storageContainerName)"
  if (-not $doRoleAssignments) {
    Write-Host "`n[Next Step for RBAC Administrator] Grant roles to User-Assigned Managed Identity '$miNameOut' (principalId=$principalId, clientId=$miClientIdOut) then restart '$Name':" -ForegroundColor Yellow
    Write-Host "  1. Storage '$StorageAccountName': Storage Blob Data Contributor"
    if ($KeyVaultName) { Write-Host "  2. Key Vault '$KeyVaultName': Key Vault Secrets User (for '$MailLogicAppSecretName' / '$secretName')" }
    Write-Host "  3. Microsoft Foundry Account: Azure AI User (Foundry User)"
    Write-Host "  4. Restart after RBAC propagation: az webapp restart -g $ResourceGroup -n $Name"
  }
} finally {
  foreach ($file in $tempFiles) { Remove-Item $file -ErrorAction SilentlyContinue }
}
