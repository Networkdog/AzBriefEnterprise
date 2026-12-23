<#
.SYNOPSIS
  KT 전용 리소스 그룹(rg-az01-og084902-stg-cloudwiz-msp-mail-01) 다중 도구 공유용 메일 발송 Logic App Standard 배포 스크립트.

.DESCRIPTION
  AzBriefEnterprise뿐 아니라 azfirewallagent, armbackup(ConfigVault), 운영 자동화 스크립트 등 KT 내 여러 도구가
  공통으로 호출할 수 있는 사설 메일 발송 릴레이(Logic App Standard)를 KT 6대 아키텍처 원칙(공용 리소스 우선 활용,
  전용 RG 격리, VM·컨테이너·DB 배제, UAMI 전용·Role Assignment 미수행, 무 Storage 쓰기, 85917d52 구독 한정 IP 허용)에
  맞춰 배포합니다.
#>
[CmdletBinding()]
param(
  [string]$ConfigFile,
  [string]$SubscriptionId,
  [string]$ResourceGroup = 'rg-az01-og084902-stg-cloudwiz-msp-mail-01',
  [string]$Location = 'koreacentral',
  [string]$LogicAppName = 'logic-az01-stg-cloudwiz-msp-mail-01',
  [string]$WorkflowPlanName = 'wsp-az01-stg-cloudwiz-msp-mail-01',
  [ValidateSet('WS1', 'WS2', 'WS3')][string]$WorkflowPlanSku = 'WS1',
  [string]$ExistingWorkflowPlanId = '/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-common-01/providers/Microsoft.Web/serverfarms/asp-az01-stg-cloudwiz-msp-logic-01',
  [string]$ManagedIdentityName = 'umi-az01-stg-cloudwiz-msp-mail-01',
  [string]$StorageAccount = '/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-common-01/providers/Microsoft.Storage/storageAccounts/staz01stgcloudwizmsprt01',
  [string]$KeyVault = '',
  [string]$CallbackUrlKeyVaultSecretName = 'shared-mail-relay-callback-url',
  [string]$LogAnalyticsWorkspace = '/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-common-01/providers/Microsoft.OperationalInsights/workspaces/law-az01-stg-cloudwiz-msp',
  [ValidateSet('Disabled', 'Enabled')][string]$LogicAppPublicNetworkAccess = 'Disabled',
  [string[]]$AllowedIpCidrs = @(),
  [string]$VnetIntegrationSubnetId = '',
  [string]$VnetIntegrationSubnetName = '',
  [string]$VnetIntegrationSubnetPrefix = '',
  [bool]$VnetRouteAllEnabled = $false,
  [string]$PrivateEndpointSubnetId = '',
  [bool]$EnableLogicAppPrivateEndpoint = $true,
  [string]$MailAllowedSenders = '',
  [string]$MailDefaultSender = '',
  [string]$MailAllowedCallers = '',
  [string]$MailAcsEndpoint = '',
  [string]$CallerEntraClientId = '',
  [switch]$WhatIfPreview,
  [switch]$AssignRoleAssignments,
  [hashtable]$Tags = @{}
)

$ErrorActionPreference = 'Stop'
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
  $prev = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    $stdout = & az @azArguments 2>$errFile
    $code = $LASTEXITCODE
    $stderr = (Get-Content $errFile -Raw -ErrorAction SilentlyContinue)
  } finally {
    $ErrorActionPreference = $prev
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

function Has-ConfigProp($Obj, [string]$PropName) {
  if ($null -eq $Obj) { return $false }
  return ($null -ne $Obj.PSObject.Properties[$PropName])
}

function Get-ConfigProp($Obj, [string]$PropName) {
  if ($null -eq $Obj) { return $null }
  $prop = $Obj.PSObject.Properties[$PropName]
  if ($null -eq $prop) { return $null }
  return $prop.Value
}

$explicitExistingPlan = $PSBoundParameters.ContainsKey('ExistingWorkflowPlanId')

try {
  if (-not $ConfigFile) {
    $defaultCfg = Join-Path $PSScriptRoot 'deploy.mail-logicapp.json'
    if (Test-Path $defaultCfg) { $ConfigFile = $defaultCfg }
  }
  if ($ConfigFile) {
    if (-not (Test-Path $ConfigFile)) { throw "Config file not found: $ConfigFile" }
    Write-Step "Loading shared mail Logic App configuration from '$ConfigFile'"
    $rawJson = (Get-Content -Path $ConfigFile -Encoding UTF8 | Where-Object { $_ -notmatch '^\s*//' }) -join "`n"
    $cfg = $rawJson | ConvertFrom-Json
    if (-not $PSBoundParameters.ContainsKey('SubscriptionId') -and (Get-ConfigProp $cfg 'subscriptionId')) { $SubscriptionId = [string](Get-ConfigProp $cfg 'subscriptionId') }
    if (-not $PSBoundParameters.ContainsKey('ResourceGroup') -and (Get-ConfigProp $cfg 'resourceGroup')) { $ResourceGroup = [string](Get-ConfigProp $cfg 'resourceGroup') }
    if (-not $PSBoundParameters.ContainsKey('Location') -and (Get-ConfigProp $cfg 'location')) { $Location = [string](Get-ConfigProp $cfg 'location') }
    if (-not $PSBoundParameters.ContainsKey('LogicAppName') -and (Get-ConfigProp $cfg 'logicAppName')) { $LogicAppName = [string](Get-ConfigProp $cfg 'logicAppName') }
    if (-not $PSBoundParameters.ContainsKey('WorkflowPlanName') -and (Get-ConfigProp $cfg 'workflowPlanName')) { $WorkflowPlanName = [string](Get-ConfigProp $cfg 'workflowPlanName') }
    if (-not $PSBoundParameters.ContainsKey('WorkflowPlanSku') -and (Get-ConfigProp $cfg 'workflowPlanSku')) { $WorkflowPlanSku = [string](Get-ConfigProp $cfg 'workflowPlanSku') }
    if (-not $PSBoundParameters.ContainsKey('ExistingWorkflowPlanId') -and (Has-ConfigProp $cfg 'existingWorkflowPlanId')) {
      $ExistingWorkflowPlanId = [string](Get-ConfigProp $cfg 'existingWorkflowPlanId')
      $explicitExistingPlan = $true
    }
    if (-not $PSBoundParameters.ContainsKey('ManagedIdentityName') -and (Get-ConfigProp $cfg 'managedIdentityName')) { $ManagedIdentityName = [string](Get-ConfigProp $cfg 'managedIdentityName') }
    if (-not $PSBoundParameters.ContainsKey('StorageAccount') -and (Has-ConfigProp $cfg 'storageAccount')) { $StorageAccount = [string](Get-ConfigProp $cfg 'storageAccount') }
    if (-not $PSBoundParameters.ContainsKey('KeyVault') -and (Has-ConfigProp $cfg 'keyVault')) { $KeyVault = [string](Get-ConfigProp $cfg 'keyVault') }
    if (-not $PSBoundParameters.ContainsKey('CallbackUrlKeyVaultSecretName') -and (Has-ConfigProp $cfg 'callbackUrlKeyVaultSecretName')) { $CallbackUrlKeyVaultSecretName = [string](Get-ConfigProp $cfg 'callbackUrlKeyVaultSecretName') }
    if (-not $PSBoundParameters.ContainsKey('LogAnalyticsWorkspace') -and (Has-ConfigProp $cfg 'logAnalyticsWorkspace')) { $LogAnalyticsWorkspace = [string](Get-ConfigProp $cfg 'logAnalyticsWorkspace') }
    if (-not $PSBoundParameters.ContainsKey('LogicAppPublicNetworkAccess') -and (Get-ConfigProp $cfg 'logicAppPublicNetworkAccess')) { $LogicAppPublicNetworkAccess = [string](Get-ConfigProp $cfg 'logicAppPublicNetworkAccess') }
    if (-not $PSBoundParameters.ContainsKey('AllowedIpCidrs') -and (Has-ConfigProp $cfg 'allowedIpCidrs')) { $AllowedIpCidrs = @((Get-ConfigProp $cfg 'allowedIpCidrs') | ForEach-Object { [string]$_ } | Where-Object { $_ }) }
    if (-not $PSBoundParameters.ContainsKey('VnetIntegrationSubnetId') -and (Has-ConfigProp $cfg 'vnetIntegrationSubnetId')) { $VnetIntegrationSubnetId = [string](Get-ConfigProp $cfg 'vnetIntegrationSubnetId') }
    if (-not $PSBoundParameters.ContainsKey('VnetIntegrationSubnetName') -and (Has-ConfigProp $cfg 'vnetIntegrationSubnetName')) { $VnetIntegrationSubnetName = [string](Get-ConfigProp $cfg 'vnetIntegrationSubnetName') }
    if (-not $PSBoundParameters.ContainsKey('VnetIntegrationSubnetPrefix') -and (Has-ConfigProp $cfg 'vnetIntegrationSubnetPrefix')) { $VnetIntegrationSubnetPrefix = [string](Get-ConfigProp $cfg 'vnetIntegrationSubnetPrefix') }
    if (-not $PSBoundParameters.ContainsKey('VnetRouteAllEnabled') -and $null -ne (Get-ConfigProp $cfg 'vnetRouteAllEnabled')) { $VnetRouteAllEnabled = [bool](Get-ConfigProp $cfg 'vnetRouteAllEnabled') }
    if (-not $PSBoundParameters.ContainsKey('PrivateEndpointSubnetId') -and (Get-ConfigProp $cfg 'privateEndpointSubnetId')) { $PrivateEndpointSubnetId = [string](Get-ConfigProp $cfg 'privateEndpointSubnetId') }
    if (-not $PSBoundParameters.ContainsKey('EnableLogicAppPrivateEndpoint') -and $null -ne (Get-ConfigProp $cfg 'enableLogicAppPrivateEndpoint')) { $EnableLogicAppPrivateEndpoint = [bool](Get-ConfigProp $cfg 'enableLogicAppPrivateEndpoint') }
    if (-not $PSBoundParameters.ContainsKey('MailAllowedSenders') -and (Has-ConfigProp $cfg 'mailAllowedSenders')) { $MailAllowedSenders = [string](Get-ConfigProp $cfg 'mailAllowedSenders') }
    if (-not $PSBoundParameters.ContainsKey('MailDefaultSender') -and (Has-ConfigProp $cfg 'mailDefaultSender')) { $MailDefaultSender = [string](Get-ConfigProp $cfg 'mailDefaultSender') }
    if (-not $PSBoundParameters.ContainsKey('MailAllowedCallers') -and (Has-ConfigProp $cfg 'mailAllowedCallers')) { $MailAllowedCallers = [string](Get-ConfigProp $cfg 'mailAllowedCallers') }
    if (-not $PSBoundParameters.ContainsKey('MailAcsEndpoint') -and (Has-ConfigProp $cfg 'mailAcsEndpoint')) { $MailAcsEndpoint = [string](Get-ConfigProp $cfg 'mailAcsEndpoint') }
    if (-not $PSBoundParameters.ContainsKey('CallerEntraClientId') -and (Has-ConfigProp $cfg 'callerEntraClientId')) { $CallerEntraClientId = [string](Get-ConfigProp $cfg 'callerEntraClientId') }
    $cfgTags = Get-ConfigProp $cfg 'tags'
    if ($cfgTags) {
      $merged = @{}
      foreach ($p in $cfgTags.PSObject.Properties) {
        if (-not $p.Name.StartsWith('_')) { $merged[$p.Name] = [string]$p.Value }
      }
      foreach ($k in $Tags.Keys) { $merged[$k] = [string]$Tags[$k] }
      $Tags = $merged
    }
  }

  if ([string]::IsNullOrWhiteSpace($StorageAccount)) {
    throw 'Specify storageAccount in deploy.mail-logicapp.json or -StorageAccount (ARM ID).'
  }

  Write-Step 'Checking Azure CLI context'
  if ($SubscriptionId) { Invoke-Az account set --subscription $SubscriptionId | Out-Null }
  $account = Invoke-AzJson account show
  $subscription = $account.id
  $ktTenantId = 'e6c9ec09-8430-4a99-bf15-242bc089b409'
  $ktStgCloudwizSubId = '85917d52-02ad-493b-a2f7-d6180b0750aa'
  $isKtTenant = ($account.tenantId -and $account.tenantId.ToLowerInvariant() -eq $ktTenantId)
  $isKtStgCloudwiz = ($subscription.ToLowerInvariant() -eq $ktStgCloudwizSubId)
  $allowAppServiceIpRules = $isKtStgCloudwiz -or (-not $isKtTenant)
  Write-Host "    Subscription: $($account.name) ($subscription)"

  if ($ResourceGroup -match '-(common|network|ai)-\d+$') {
    throw "Logic App resources (site, UAMI, pe-sites-*) must be placed in a dedicated Resource Group such as 'rg-az01-og084902-stg-cloudwiz-msp-mail-01' (got shared RG '$ResourceGroup')."
  }
  if ($StorageAccount -match '/staz01stgcloudwizmsp01$') {
    throw "staz01stgcloudwizmsp01 is reserved for general Web/Agent app data. Use Logic App runtime Storage Account 'staz01stgcloudwizmsprt01' instead."
  }
  if ($KeyVault -and ($KeyVault -match '(^|/)kv-az01-stg-cloudwiz-msp$' -or $KeyVault -match '/resourceGroups/[^/]*-(common|network|ai)-\d+/providers/Microsoft\.KeyVault/vaults/')) {
    throw "Shared hosting Key Vault ('kv-az01-stg-cloudwiz-msp') must NOT be used. Specify the consumer app's dedicated Key Vault ARM ID (or leave 'keyVault' empty)."
  }
  $hasAllowedIps = (@($AllowedIpCidrs | Where-Object { $_ }).Count -gt 0)
  if (($hasAllowedIps -or $LogicAppPublicNetworkAccess -ne 'Disabled') -and (-not $allowAppServiceIpRules)) {
    throw "Adding allowed IPs or enabling publicNetworkAccess is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($ktStgCloudwizSubId)."
  }

  $rgExists = ((Invoke-Az group exists -n $ResourceGroup).Trim() -eq 'true')
  $logicAppId = "/subscriptions/$subscription/resourceGroups/$ResourceGroup/providers/Microsoft.Web/sites/$LogicAppName"
  $existingSite = if ($rgExists) { Invoke-AzJson resource show --ids $logicAppId --api-version 2023-12-01 -AllowFailure } else { $null }
  if ($existingSite) {
    if (-not $ExistingWorkflowPlanId -and $existingSite.properties.serverFarmId) {
      $ExistingWorkflowPlanId = [string]$existingSite.properties.serverFarmId
    }
    if (-not $VnetIntegrationSubnetId -and $existingSite.properties.virtualNetworkSubnetId) {
      $VnetIntegrationSubnetId = [string]$existingSite.properties.virtualNetworkSubnetId
    }
  }

  $isWorkflowStandardPlan = $true
  if ($ExistingWorkflowPlanId -and (-not $explicitExistingPlan) -and ($ExistingWorkflowPlanId -notlike "/subscriptions/$subscription/*")) {
    $ExistingWorkflowPlanId = ''
  }
  if ($ExistingWorkflowPlanId) {
    $planObj = Invoke-AzJson resource show --ids $ExistingWorkflowPlanId --api-version 2023-12-01 -AllowFailure
    if (-not $planObj) {
      throw "Existing Workflow Plan '$ExistingWorkflowPlanId' was not found in subscription '$subscription'. Set 'existingWorkflowPlanId' to empty string ('') in deploy.mail-logicapp.json to provision '$WorkflowPlanName' ($WorkflowPlanSku), or specify a valid plan ARM ID in the active subscription."
    }
    if ($planObj.properties.reserved -eq $true) {
      Write-Warning "Shared plan '$($planObj.name)' is a Linux Dedicated plan (reserved=true), whereas non-container Logic App Standard requires a WorkflowStandard (WS1+) or Windows plan. Provisioning dedicated WS1 plan '$WorkflowPlanName' in '$ResourceGroup'."
      $ExistingWorkflowPlanId = ''
    } else {
      $isWorkflowStandardPlan = ($planObj.sku -and $planObj.sku.tier -eq 'WorkflowStandard')
      if (-not $VnetIntegrationSubnetId) {
        $rawConns = Invoke-AzJson rest --method get --url "https://management.azure.com$ExistingWorkflowPlanId/virtualNetworkConnections?api-version=2023-12-01" -AllowFailure
        $conns = if ($rawConns -and $rawConns.PSObject.Properties['value']) { @($rawConns.value) } else { @($rawConns) }
        $validConn = @($conns | Where-Object { $_ -and $_.properties -and $_.properties.vnetResourceId }) | Select-Object -First 1
        if ($validConn) { $VnetIntegrationSubnetId = [string]$validConn.properties.vnetResourceId }
      }
    }
  }

  if (-not $VnetIntegrationSubnetId -and $PrivateEndpointSubnetId) {
    $peVnetId = ($PrivateEndpointSubnetId -split '/subnets/')[0]
    $peVnetObj = Invoke-AzJson network vnet show --ids $peVnetId -AllowFailure
    if ($peVnetObj) {
      if ($VnetIntegrationSubnetName) {
        $namedSub = @($peVnetObj.subnets | Where-Object { $_.name -eq $VnetIntegrationSubnetName }) | Select-Object -First 1
        if ($namedSub) {
          $VnetIntegrationSubnetId = [string]$namedSub.id
        } elseif ($VnetIntegrationSubnetPrefix) {
          $vnetParts = $peVnetId -split '/'
          $createdSub = Invoke-AzJson network vnet subnet create -g $vnetParts[4] --vnet-name $vnetParts[8] -n $VnetIntegrationSubnetName --address-prefixes $VnetIntegrationSubnetPrefix --delegations 'Microsoft.Web/serverFarms'
          $VnetIntegrationSubnetId = [string]$createdSub.id
        }
      }
      if (-not $VnetIntegrationSubnetId) {
        $freeLogicSub = @($peVnetObj.subnets | Where-Object {
          ($_.delegations | Where-Object { $_.serviceName -eq 'Microsoft.Web/serverFarms' }) -and (@($_.serviceAssociationLinks).Count -eq 0)
        }) | Select-Object -First 1
        if ($freeLogicSub) { $VnetIntegrationSubnetId = [string]$freeLogicSub.id }
      }
    }
  }

  $deployPeInTemplate = $EnableLogicAppPrivateEndpoint
  $preExistingPeId = ''
  if ($PrivateEndpointSubnetId) {
    $allPes = @(Invoke-AzJson network private-endpoint list -AllowFailure)
    foreach ($pe in $allPes) {
      if ($pe.provisioningState -ne 'Succeeded') { continue }
      foreach ($conn in (@($pe.privateLinkServiceConnections) + @($pe.manualPrivateLinkServiceConnections))) {
        if ($conn -and $conn.privateLinkServiceId -and ($conn.privateLinkServiceId.ToLowerInvariant() -eq $logicAppId.ToLowerInvariant())) {
          $preExistingPeId = [string]$pe.id
          $deployPeInTemplate = $false
          break
        }
      }
    }
  }

  $effectiveTags = @{ Application = 'shared-mail-relay'; HostingPlatform = 'logic-app-standard' }
  $rgObj = Invoke-AzJson group show -n $ResourceGroup -AllowFailure
  if ($rgObj -and $rgObj.tags) {
    foreach ($p in $rgObj.tags.PSObject.Properties) {
      if (-not $p.Name.StartsWith('hidden-')) { $effectiveTags[$p.Name] = [string]$p.Value }
    }
  }
  foreach ($k in $Tags.Keys) { $effectiveTags[$k] = [string]$Tags[$k] }
  if (($effectiveTags.ContainsKey('Service') -or $effectiveTags.ContainsKey('ServiceGrade')) -and (-not $Tags.ContainsKey('Name'))) {
    $effectiveTags['Name'] = $LogicAppName
  }
  if (-not $rgExists) {
    $tagArgs = @($effectiveTags.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" })
    Invoke-Az group create -n $ResourceGroup -l $Location --tags @tagArgs -o none | Out-Null
  }

  $templateFile = Join-Path $PSScriptRoot 'azuredeploy.json'
  if (-not (Test-Path $templateFile)) { $templateFile = Join-Path $PSScriptRoot 'main.bicep' }

  $paramObj = @{
    '$schema'      = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'
    contentVersion = '1.0.0.0'
    parameters     = @{
      location                        = @{ value = $Location }
      logicAppName                    = @{ value = $LogicAppName }
      workflowPlanName                = @{ value = $WorkflowPlanName }
      workflowPlanSku                 = @{ value = $WorkflowPlanSku }
      existingWorkflowPlanId          = @{ value = $ExistingWorkflowPlanId }
      isWorkflowStandardPlan          = @{ value = $isWorkflowStandardPlan }
      managedIdentityName             = @{ value = $ManagedIdentityName }
      existingStorageAccountId        = @{ value = $StorageAccount }
      existingLogAnalyticsWorkspaceId = @{ value = $LogAnalyticsWorkspace }
      logicAppPublicNetworkAccess     = @{ value = $LogicAppPublicNetworkAccess }
      allowedIpCidrs                  = @{ value = @($AllowedIpCidrs | Where-Object { $_ }) }
      vnetIntegrationSubnetId         = @{ value = $VnetIntegrationSubnetId }
      vnetRouteAllEnabled             = @{ value = $VnetRouteAllEnabled }
      privateEndpointSubnetId         = @{ value = $PrivateEndpointSubnetId }
      enableLogicAppPrivateEndpoint   = @{ value = $deployPeInTemplate }
      mailAllowedSenders              = @{ value = $MailAllowedSenders }
      mailDefaultSender               = @{ value = $MailDefaultSender }
      mailAllowedCallers              = @{ value = $MailAllowedCallers }
      mailAcsEndpoint                 = @{ value = $MailAcsEndpoint }
      callerEntraClientId             = @{ value = $CallerEntraClientId }
      assignDataPlaneRbac             = @{ value = [bool]$AssignRoleAssignments }
      tags                            = @{ value = $effectiveTags }
    }
  }
  $paramFile = New-TempFile ($paramObj | ConvertTo-Json -Depth 8)

  Write-Step "Validating shared Logic App Standard infrastructure with ARM what-if"
  Write-Host (Invoke-Az deployment group what-if -g $ResourceGroup --name 'shared-mail-logicapp-preview' --template-file $templateFile --parameters "@$paramFile")
  if ($WhatIfPreview) { return }

  Write-Step "Deploying shared Logic App Standard ($LogicAppName)"
  $deployName = "shared-mail-logicapp-$(Get-Date -Format 'yyyyMMddHHmmss')"
  $outputs = Invoke-AzJson deployment group create -g $ResourceGroup --name $deployName --template-file $templateFile --parameters "@$paramFile" --query properties.outputs
  $principalId = $outputs.principalId.value
  $miClientId = $outputs.managedIdentityClientId.value
  $miNameOut = $outputs.managedIdentityName.value
  $hostName = $outputs.logicAppHostName.value
  $peId = if ($outputs.logicAppPrivateEndpointId.value) { $outputs.logicAppPrivateEndpointId.value } else { $preExistingPeId }

  $workflowRoot = if (Test-Path (Join-Path $PSScriptRoot '..\host.json')) { (Resolve-Path (Join-Path $PSScriptRoot '..')).Path } else { $PSScriptRoot }
  $zipPath = Join-Path ([IO.Path]::GetTempPath()) "shared-mail-logicapp-$([Guid]::NewGuid().ToString('N')).zip"
  $tempFiles.Add($zipPath)

  Write-Step 'Packaging send-mail workflow archive'
  $pyCmd = if (Get-Command python -ErrorAction SilentlyContinue) { 'python' } elseif (Get-Command python3 -ErrorAction SilentlyContinue) { 'python3' } else { throw 'python is required to build workflow zip.' }
  & $pyCmd -c "
import pathlib, time, zipfile
root = pathlib.Path(r'$workflowRoot')
out = pathlib.Path(r'$zipPath')
now_utc = time.gmtime()[:6]
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
    for rel in ('host.json', 'connections.json', 'send-mail/workflow.json'):
        src = root / rel
        info = zipfile.ZipInfo(rel, date_time=now_utc)
        info.external_attr = 0o644 << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, src.read_bytes())
"

  $peIp = ''
  if ($peId) {
    $peDetail = Invoke-AzJson resource show --ids $peId --api-version 2024-05-01 -AllowFailure
    if ($peDetail -and $peDetail.properties.customDnsConfigs -and $peDetail.properties.customDnsConfigs.Count -gt 0) {
      $peIp = [string]$peDetail.properties.customDnsConfigs[0].ipAddresses[0]
    }
  }

  $curlCmd = if (Get-Command curl.exe -ErrorAction SilentlyContinue) { 'curl.exe' } else { 'curl' }
  $nullDevice = if ($env:OS -eq 'Windows_NT') { 'NUL' } else { '/dev/null' }
  $deployMode = 'kudu_temp_scm_ip'
  $useResolve = $false

  $tok = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
  $dirCode = ((& $curlCmd -sS -o $nullDevice -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $tok" "https://$LogicAppName.scm.azurewebsites.net/api/deployments" 2>$null) -join '').Trim()
  if ($dirCode -eq '200') { $deployMode = 'kudu_direct' }
  elseif ($peIp) {
    $resCode = ((& $curlCmd -sS -o $nullDevice -w '%{http_code}' --connect-timeout 4 --max-time 15 --resolve "$LogicAppName.scm.azurewebsites.net:443:$peIp" -H "Authorization: Bearer $tok" "https://$LogicAppName.scm.azurewebsites.net/api/deployments" 2>$null) -join '').Trim()
    if ($resCode -eq '200') { $deployMode = 'kudu_resolve'; $useResolve = $true }
  }

  $tempScmOpened = $false
  try {
    if ($deployMode -eq 'kudu_temp_scm_ip') {
      if (-not $allowAppServiceIpRules) {
        throw "Cannot reach Kudu Private Endpoint for '$LogicAppName' from this network, and temporary SCM IP allowlisting is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($ktStgCloudwizSubId). Run from an internal VNet/Jumpbox."
      }
      $callerIp = ((& $curlCmd -4 -fsS --connect-timeout 4 --max-time 8 'https://api.ipify.org' 2>$null) -join '').Trim()
      if (-not $callerIp) { throw "Could not determine caller IPv4 for temporary SCM rule." }
      Write-Step "Temporarily allowing deployer IP ($callerIp/32) on Kudu SCM only (DefaultAction=Deny)"
      $openBody = New-TempFile (@{
        location   = $Location
        properties = @{
          publicNetworkAccess = 'Enabled'
          siteConfig          = @{
            publicNetworkAccess                    = 'Enabled'
            ipSecurityRestrictions                 = @()
            ipSecurityRestrictionsDefaultAction    = 'Deny'
            scmIpSecurityRestrictions              = @(@{ name = 'temp-deployer-scm'; ipAddress = "$callerIp/32"; action = 'Allow'; priority = 90 })
            scmIpSecurityRestrictionsDefaultAction = 'Deny'
            scmIpSecurityRestrictionsUseMain       = $false
          }
        }
      } | ConvertTo-Json -Depth 8 -Compress)
      Invoke-Az rest --method patch --url "https://management.azure.com$logicAppId`?api-version=2023-12-01" --body "@$openBody" -o none | Out-Null
      $tempScmOpened = $true
      for ($w = 1; $w -le 15; $w++) {
        $t = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
        if ((((& $curlCmd -4 -sS -o $nullDevice -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $t" "https://$LogicAppName.scm.azurewebsites.net/api/deployments" 2>$null) -join '').Trim()) -eq '200') { break }
        Start-Sleep -Seconds 6
      }
    }

    Write-Step "Streaming workflow ZIP to Kudu ($deployMode)"
    $t = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
    $cArgs = @('-4', '-sS', '-o', $nullDevice, '-w', '%{http_code}', '--connect-timeout', '15', '--max-time', '300')
    if ($useResolve) { $cArgs += @('--resolve', "$LogicAppName.scm.azurewebsites.net:443:$peIp") }
    $cArgs += @('-X', 'POST', '-H', "Authorization: Bearer $t", '-H', 'Content-Type: application/octet-stream', '--data-binary', "@$zipPath", "https://$LogicAppName.scm.azurewebsites.net/api/zipdeploy")
    $code = ((& $curlCmd @cArgs 2>$null) -join '').Trim()
    if ($code -notmatch '^20\d$') { throw "Workflow zipdeploy failed (HTTP $code)." }
  } finally {
    if ($tempScmOpened) {
      Write-Step "Restoring Logic App network lockdown (publicNetworkAccess=$LogicAppPublicNetworkAccess)"
      $closeBody = New-TempFile (@{
        location   = $Location
        properties = @{
          publicNetworkAccess = $LogicAppPublicNetworkAccess
          siteConfig          = @{
            publicNetworkAccess                    = $LogicAppPublicNetworkAccess
            ipSecurityRestrictions                 = @()
            ipSecurityRestrictionsDefaultAction    = 'Deny'
            scmIpSecurityRestrictions              = @()
            scmIpSecurityRestrictionsDefaultAction = 'Deny'
            scmIpSecurityRestrictionsUseMain       = $false
          }
        }
      } | ConvertTo-Json -Depth 8 -Compress)
      Invoke-Az rest --method patch --url "https://management.azure.com$logicAppId`?api-version=2023-12-01" --body "@$closeBody" -o none -AllowFailure | Out-Null
    }
  }

  if ($KeyVault -and $CallbackUrlKeyVaultSecretName) {
    Write-Step "Registering trigger callback URL in Key Vault secret '$CallbackUrlKeyVaultSecretName'"
    $cb = Invoke-AzJson rest --method post --url "https://management.azure.com$logicAppId/hostruntime/runtime/webhooks/workflow/api/management/workflows/send-mail/triggers/manual/listCallbackUrl?api-version=2023-12-01" -AllowFailure
    if ($cb -and $cb.value) {
      $secretBody = New-TempFile (@{ properties = @{ value = [string]$cb.value; contentType = 'text/plain' } } | ConvertTo-Json -Compress)
      Invoke-Az rest --method put --url "https://management.azure.com$KeyVault/secrets/$CallbackUrlKeyVaultSecretName`?api-version=2023-07-01" --body "@$secretBody" -o none | Out-Null
      Write-Host "    Saved callback URL secret '$CallbackUrlKeyVaultSecretName' in Key Vault (SAS value redacted)." -ForegroundColor Green
    } else {
      Write-Warning "Workflow runtime is still initializing (Storage RBAC pending). Re-run after granting Storage RBAC to store '$CallbackUrlKeyVaultSecretName' automatically."
    }
  }

  Write-Host "`nShared Mail Logic App deployed: https://$hostName" -ForegroundColor Green
  Write-Host "  Managed ID: $miNameOut (principalId=$principalId, clientId=$miClientId)"
  Write-Host "`n[Next Step for RBAC & Exchange Administrator]" -ForegroundColor Yellow
  Write-Host "  1. Storage ($(($StorageAccount -split '/')[-1])): Storage Blob Data Owner + Storage Table/Queue Data Contributor -> '$miNameOut' ($principalId)"
  if ($MailAcsEndpoint) {
    Write-Host "  2. Azure Communication Services + Email Services: Grant 'Communication and Email Service Owner' to '$miNameOut' ($principalId)"
  } else {
    Write-Host "  2. Microsoft Graph: Grant Application role 'Mail.Send' to '$miNameOut' ($principalId), scoped via Exchange Online Application RBAC to '$MailAllowedSenders'"
  }
  Write-Host "  3. Key Vault ($(($KeyVault -split '/')[-1])): Grant 'Key Vault Secrets User' on secret '$CallbackUrlKeyVaultSecretName' to each consumer app's User-Assigned Managed Identity (AzBrief, azfirewallagent, armbackup, etc.)"
  Write-Host "  4. Restart after RBAC propagation: az webapp restart -g $ResourceGroup -n $LogicAppName"
} finally {
  foreach ($f in $tempFiles) { Remove-Item $f -ErrorAction SilentlyContinue }
}
