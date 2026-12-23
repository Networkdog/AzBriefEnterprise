<#
.SYNOPSIS
  KT CloudWiz MSP Shared Email Relay Logic App Standard ('logic-az01-stg-cloudwiz-msp-sendbot-01') one-shot deployer.

.DESCRIPTION
  Deploys the shared multi-tool email relay Logic App Standard AND its 'send-mail' workflow logic into
  'rg-az01-og084902-stg-cloudwiz-msp-common-01' hosted on 'asp-az01-stg-cloudwiz-msp-logic-01' with:
    - Resource Group:   rg-az01-og084902-stg-cloudwiz-msp-common-01
    - Hosting Plan:     asp-az01-stg-cloudwiz-msp-logic-01
    - Logic App Name:   logic-az01-stg-cloudwiz-msp-sendbot-01
    - Managed Identity: umi-az01-stg-cloudwiz-msp-sendbot-01 (UserAssigned only, zero Role Assignments)
    - Runtime Storage:  staz01stgcloudwizmsprt01 (OAuth managedIdentity + AzureWebJobsSecretStorageType=Files)
    - Private Endpoint: pe-sites-logic-az01-stg-cloudwiz-msp-sendbot-01 in sbn-az01-og084902-cloudwiz-msp-pe
    - Workflow Bundle:  host.json + connections.json + send-mail/workflow.json deployed via Kudu ZIP streaming
#>
[CmdletBinding()]
param(
  [string]$ConfigFile,
  [string]$SubscriptionId = '85917d52-02ad-493b-a2f7-d6180b0750aa',
  [string]$ResourceGroup = 'rg-az01-og084902-stg-cloudwiz-msp-common-01',
  [string]$Location = 'koreacentral',
  [string]$LogicAppName = 'logic-az01-stg-cloudwiz-msp-sendbot-01',
  [string]$WorkflowPlanName = 'asp-az01-stg-cloudwiz-msp-logic-01',
  [ValidateSet('WS1', 'WS2', 'WS3')][string]$WorkflowPlanSku = 'WS1',
  [string]$ExistingWorkflowPlanId = '/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-common-01/providers/Microsoft.Web/serverfarms/asp-az01-stg-cloudwiz-msp-logic-01',
  [string]$ManagedIdentityName = 'umi-az01-stg-cloudwiz-msp-sendbot-01',
  [string]$StorageAccount = '/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-common-01/providers/Microsoft.Storage/storageAccounts/staz01stgcloudwizmsprt01',
  [string]$KeyVault = '',
  [string]$CallbackUrlKeyVaultSecretName = 'shared-mail-relay-callback-url',
  [string]$LogAnalyticsWorkspace = '/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-common-01/providers/Microsoft.OperationalInsights/workspaces/law-az01-stg-cloudwiz-msp',
  [ValidateSet('Disabled', 'Enabled')][string]$LogicAppPublicNetworkAccess = 'Enabled',
  [string[]]$AllowedIpCidrs = @('211.47.20.25/32', '211.47.20.26/32'),
  [string]$VnetIntegrationSubnetId = '',
  [string]$VnetIntegrationSubnetName = '',
  [string]$VnetIntegrationSubnetPrefix = '',
  [bool]$VnetRouteAllEnabled = $false,
  [string]$PrivateEndpointSubnetId = '/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-network-01/providers/Microsoft.Network/virtualNetworks/vnet-az01-og084902-cloudwiz-msp-01/subnets/sbn-az01-og084902-cloudwiz-msp-pe',
  [bool]$EnableLogicAppPrivateEndpoint = $true,
  [string]$MailAllowedSenders = '*',
  [string]$MailDefaultSender = '',
  [string]$MailAllowedCallers = '',
  [string]$MailAcsEndpoint = '',
  [string]$CallerEntraClientId = '',
  [switch]$WhatIfPreview,
  [switch]$AssignRoleAssignments,
  [hashtable]$Tags = @{}
)

Set-StrictMode -Off
$ErrorActionPreference = 'Stop'
$tempFiles = New-Object 'System.Collections.Generic.List[string]'

function ConvertTo-CleanArray([object]$InputObject) {
  $list = New-Object 'System.Collections.Generic.List[object]'
  if ($null -eq $InputObject) { return ,$list.ToArray() }
  if ($InputObject -is [System.Collections.IEnumerable] -and
      ($InputObject -isnot [string]) -and
      ($InputObject -isnot [System.Collections.IDictionary])) {
    foreach ($elem in $InputObject) {
      if ($null -eq $elem) { continue }
      if ($elem -is [System.Collections.IEnumerable] -and
          ($elem -isnot [string]) -and
          ($elem -isnot [System.Collections.IDictionary])) {
        foreach ($inner in $elem) {
          if ($null -ne $inner) { $list.Add($inner) }
        }
      } else {
        $list.Add($elem)
      }
    }
    return ,$list.ToArray()
  }
  $list.Add($InputObject)
  return ,$list.ToArray()
}

function Get-SafeCount([object]$InputObject) {
  if ($null -eq $InputObject) { return 0 }
  if ($InputObject -is [string]) { return 1 }
  if ($InputObject -is [System.Collections.ICollection]) { return [int]$InputObject.Count }
  $count = 0
  foreach ($elem in @($InputObject)) {
    if ($null -ne $elem) { $count++ }
  }
  return $count
}

function Write-Step([string]$Message) {
  Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function New-TempFile([string]$Content) {
  $path = [System.IO.Path]::GetTempFileName()
  [System.IO.File]::WriteAllText($path, $Content, (New-Object System.Text.UTF8Encoding($false)))
  $tempFiles.Add($path)
  return $path
}

function Invoke-Az {
  $allowFailure = $args -contains '-AllowFailure'
  $azArguments = @($args | Where-Object { $_ -ne '-AllowFailure' })
  $errFile = [System.IO.Path]::GetTempFileName()
  $prev = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    $stdout = & az @azArguments 2>$errFile
    $code = $LASTEXITCODE
    $stderr = (Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue)
  } finally {
    $ErrorActionPreference = $prev
    Remove-Item -LiteralPath $errFile -Force -ErrorAction SilentlyContinue
  }
  if ($code -ne 0) {
    if ($allowFailure) { return $null }
    throw "az $($azArguments -join ' ') failed (exit $code): $stderr"
  }
  if ($null -eq $stdout) { return '' }
  return (($stdout -join "`n").Trim())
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

function ConvertTo-IPv4Int64([string]$Ip) {
  $parts = $Ip.Trim().Split('.')
  if ($parts.Count -ne 4) { throw "Invalid IPv4 address: '$Ip'" }
  return ([int64][int]$parts[0] * 16777216L) +
         ([int64][int]$parts[1] * 65536L) +
         ([int64][int]$parts[2] * 256L) +
         ([int64][int]$parts[3])
}

function ConvertFrom-IPv4Int64([int64]$Value) {
  $b0 = [int]([Math]::Floor($Value / 16777216L) -band 0xFF)
  $b1 = [int]([Math]::Floor($Value / 65536L) -band 0xFF)
  $b2 = [int]([Math]::Floor($Value / 256L) -band 0xFF)
  $b3 = [int]($Value -band 0xFF)
  return "$b0.$b1.$b2.$b3"
}

function Get-CidrBounds([string]$Cidr) {
  $sp = $Cidr.Trim().Split('/')
  if ($sp.Count -ne 2) { throw "Invalid CIDR: '$Cidr'" }
  $ipVal = ConvertTo-IPv4Int64 $sp[0]
  $prefixLen = [int]$sp[1]
  $blockSize = [int64][Math]::Pow(2, (32 - $prefixLen))
  $start = [int64]([Math]::Floor($ipVal / $blockSize) * $blockSize)
  return @{ Start = $start; End = ($start + $blockSize - 1L); PrefixLength = $prefixLen }
}

function Find-SmallestFree27Cidr([object]$VnetObject) {
  $targetBlockSize = 32L
  $usedRanges = @()
  foreach ($sub in (ConvertTo-CleanArray $VnetObject.subnets)) {
    $prefixes = @()
    if ($sub.PSObject.Properties['addressPrefix'] -and $sub.addressPrefix) { $prefixes += [string]$sub.addressPrefix }
    if ($sub.PSObject.Properties['addressPrefixes'] -and $sub.addressPrefixes) {
      foreach ($p in (ConvertTo-CleanArray $sub.addressPrefixes)) { if ($p) { $prefixes += [string]$p } }
    }
    foreach ($pfx in $prefixes) {
      if ($pfx -match '^\d+\.\d+\.\d+\.\d+/\d+$') { $usedRanges += (Get-CidrBounds $pfx) }
    }
  }
  foreach ($space in (ConvertTo-CleanArray $VnetObject.addressSpace.addressPrefixes)) {
    if ($space -notmatch '^\d+\.\d+\.\d+\.\d+/\d+$') { continue }
    $spaceBounds = Get-CidrBounds ([string]$space)
    if ($spaceBounds.PrefixLength -gt 27) { continue }
    for ($candStart = $spaceBounds.Start; ($candStart + $targetBlockSize - 1L) -le $spaceBounds.End; $candStart += $targetBlockSize) {
      $candEnd = $candStart + $targetBlockSize - 1L
      $overlaps = $false
      foreach ($u in $usedRanges) {
        if ($candStart -le $u.End -and $candEnd -ge $u.Start) { $overlaps = $true; break }
      }
      if (-not $overlaps) { return "$(ConvertFrom-IPv4Int64 $candStart)/27" }
    }
  }
  return $null
}

function Resolve-CurlBinary {
  if ($env:OS -eq 'Windows_NT') {
    $cWin = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($cWin) { return $cWin.Source }
  }
  $cApp = Get-Command curl -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cApp) { return $cApp.Source }
  throw "curl executable was not found on PATH."
}

function Get-Sha256Hex([string]$FilePath) {
  $sha = [System.Security.Cryptography.SHA256]::Create()
  $stream = [System.IO.File]::OpenRead($FilePath)
  try {
    $bytes = $sha.ComputeHash($stream)
    return ([System.BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
  } finally {
    $stream.Dispose()
    $sha.Dispose()
  }
}

function Build-WorkflowZipNet([string]$WorkflowRootDir, [string]$OutZipPath) {
  Add-Type -AssemblyName System.IO.Compression
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  if (Test-Path -LiteralPath $OutZipPath) { Remove-Item -LiteralPath $OutZipPath -Force }
  $fs = [System.IO.File]::Open($OutZipPath, [System.IO.FileMode]::CreateNew)
  try {
    $za = New-Object System.IO.Compression.ZipArchive($fs, [System.IO.Compression.ZipArchiveMode]::Create, $false)
    try {
      foreach ($rel in @('host.json', 'connections.json', 'send-mail/workflow.json')) {
        $srcFile = Join-Path $WorkflowRootDir ($rel -replace '/', [System.IO.Path]::DirectorySeparatorChar)
        if (-not (Test-Path -LiteralPath $srcFile -PathType Leaf)) {
          throw "Missing required workflow file: $srcFile"
        }
        $entry = $za.CreateEntry($rel, [System.IO.Compression.CompressionLevel]::Optimal)
        $entry.LastWriteTime = [DateTimeOffset]::UtcNow
        $es = $entry.Open()
        try {
          $bytes = [System.IO.File]::ReadAllBytes($srcFile)
          $es.Write($bytes, 0, $bytes.Length)
        } finally {
          $es.Dispose()
        }
      }
    } finally {
      $za.Dispose()
    }
  } finally {
    $fs.Dispose()
  }
}

$explicitExistingPlan = $PSBoundParameters.ContainsKey('ExistingWorkflowPlanId')
$restorePostChangeAccessPending = $false
$logicAppId = ''
$permanentMainRules = @()
$permanentScmRules = @()

try {
  if (-not $ConfigFile) {
    $primaryCfg = Join-Path $PSScriptRoot 'deploy.mail-logicapp.json'
    $exampleCfg = Join-Path $PSScriptRoot 'deploy.mail-logicapp.example.json'
    if (Test-Path -LiteralPath $primaryCfg) {
      $ConfigFile = $primaryCfg
    } elseif (Test-Path -LiteralPath $exampleCfg) {
      $ConfigFile = $exampleCfg
    }
  }
  if ($ConfigFile) {
    if (-not (Test-Path -LiteralPath $ConfigFile)) { throw "Config file not found: $ConfigFile" }
    Write-Step "Loading shared mail Logic App configuration from '$ConfigFile'"
    $rawJson = (Get-Content -LiteralPath $ConfigFile -Encoding UTF8 | Where-Object { $_ -notmatch '^\s*//' }) -join "`n"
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
    if (-not $PSBoundParameters.ContainsKey('AllowedIpCidrs') -and (Has-ConfigProp $cfg 'allowedIpCidrs')) { $AllowedIpCidrs = @((ConvertTo-CleanArray (Get-ConfigProp $cfg 'allowedIpCidrs')) | ForEach-Object { [string]$_ } | Where-Object { $_ }) }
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
  if (-not $account) { throw "Run 'az login' first." }
  $subscription = [string]$account.id
  $ktTenantId = 'e6c9ec09-8430-4a99-bf15-242bc089b409'
  $ktStgCloudwizSubId = '85917d52-02ad-493b-a2f7-d6180b0750aa'
  $isKtTenant = ($account.tenantId -and $account.tenantId.ToLowerInvariant() -eq $ktTenantId)
  $isKtStgCloudwiz = ($subscription.ToLowerInvariant() -eq $ktStgCloudwizSubId)
  $allowAppServiceIpRules = $isKtStgCloudwiz -or (-not $isKtTenant)
  Write-Host "    Subscription: $($account.name) ($subscription)"

  if ($ResourceGroup -match '-(network|ai)-\d+$') {
    throw "Shared Mail Logic App must be deployed into 'rg-az01-og084902-stg-cloudwiz-msp-common-01' (or a dedicated RG), never '$ResourceGroup'."
  }
  if ($StorageAccount -match '/staz01stgcloudwizmsp01$') {
    throw "staz01stgcloudwizmsp01 is reserved for general Web/Agent app data. Use Logic App runtime Storage Account 'staz01stgcloudwizmsprt01' instead."
  }
  if ($KeyVault -and ($KeyVault -match '(^|/)kv-az01-stg-cloudwiz-msp$' -or $KeyVault -match '/resourceGroups/[^/]*-(common|network|ai)-\d+/providers/Microsoft\.KeyVault/vaults/')) {
    throw "Shared hosting Key Vault ('kv-az01-stg-cloudwiz-msp') must NOT be used. Specify the consumer app's dedicated Key Vault ARM ID (or leave 'keyVault' empty)."
  }
  if ($PrivateEndpointSubnetId) {
    $peSubSegs = $PrivateEndpointSubnetId -split '/'
    if ($peSubSegs.Count -gt 2 -and $peSubSegs[2] -and ($peSubSegs[2].ToLowerInvariant() -ne $subscription.ToLowerInvariant())) {
      $PrivateEndpointSubnetId = ''
    }
  }
  if ($StorageAccount -and ($StorageAccount -like '/subscriptions/*') -and ($StorageAccount -notlike "/subscriptions/$subscription/*")) {
    throw "StorageAccount '$StorageAccount' belongs to a different subscription than active subscription '$subscription'."
  }
  if ($LogAnalyticsWorkspace -and ($LogAnalyticsWorkspace -like '/subscriptions/*') -and ($LogAnalyticsWorkspace -notlike "/subscriptions/$subscription/*")) {
    $LogAnalyticsWorkspace = ''
  }

  if ($isKtStgCloudwiz) {
    foreach ($ktOutIp in @('211.47.20.25/32', '211.47.20.26/32')) {
      if (@($AllowedIpCidrs | Where-Object { $_ -ieq $ktOutIp }).Count -eq 0) {
        $AllowedIpCidrs = @($AllowedIpCidrs) + @($ktOutIp)
      }
    }
  }
  $hasAllowedIps = ((Get-SafeCount ($AllowedIpCidrs | Where-Object { $_ })) -gt 0)
  if (($hasAllowedIps -or $LogicAppPublicNetworkAccess -ne 'Disabled') -and (-not $allowAppServiceIpRules)) {
    throw "Adding allowed IPs or enabling publicNetworkAccess is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($ktStgCloudwizSubId)."
  }

  $rgExists = ((Invoke-Az group exists -n $ResourceGroup).Trim() -eq 'true')
  $logicAppId = "/subscriptions/$subscription/resourceGroups/$ResourceGroup/providers/Microsoft.Web/sites/$LogicAppName"
  $existingSite = if ($rgExists) { Invoke-AzJson resource show --ids $logicAppId --api-version 2023-12-01 -AllowFailure } else { $null }

  # Preserve existing non-Any, non-temp IP & VNet rules on re-runs
  $existingWebCfg = if ($existingSite) { Invoke-AzJson rest --method get --url "https://management.azure.com$logicAppId/config/web?api-version=2023-12-01" -AllowFailure } else { $null }
  $seenMainCidrs = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
  $seenMainVnets = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
  $mainRuleList = New-Object 'System.Collections.Generic.List[hashtable]'
  $prio = 100
  foreach ($cidr in (ConvertTo-CleanArray $AllowedIpCidrs)) {
    $cStr = ([string]$cidr).Trim()
    if (-not $cStr) { continue }
    $normCidr = if ($cStr.Contains('/')) { $cStr } else { "$cStr/32" }
    if ($seenMainCidrs.Add($normCidr)) {
      $mainRuleList.Add(@{ name = "allow-client-$(($prio - 90) / 10)"; ipAddress = $normCidr; action = 'Allow'; priority = $prio })
      $prio += 10
    }
  }
  if ($existingWebCfg -and $existingWebCfg.properties -and $existingWebCfg.properties.PSObject.Properties['ipSecurityRestrictions']) {
    foreach ($er in (ConvertTo-CleanArray $existingWebCfg.properties.ipSecurityRestrictions)) {
      if (-not $er -or ($er.action -ine 'Allow') -or ($er.name -like 'temp-deployer-*')) { continue }
      if ($er.PSObject.Properties['vnetSubnetResourceId'] -and $er.vnetSubnetResourceId) {
        $vid = [string]$er.vnetSubnetResourceId
        if ($seenMainVnets.Add($vid)) {
          $mainRuleList.Add(@{ name = [string]$er.name; vnetSubnetResourceId = $vid; action = 'Allow'; priority = $prio })
          $prio += 10
        }
      } elseif ($er.PSObject.Properties['ipAddress'] -and $er.ipAddress -and ([string]$er.ipAddress -notin @('Any', '0.0.0.0/0', '::/0'))) {
        $ic = [string]$er.ipAddress
        if ($seenMainCidrs.Add($ic)) {
          $mainRuleList.Add(@{ name = [string]$er.name; ipAddress = $ic; action = 'Allow'; priority = $prio })
          $prio += 10
        }
      }
    }
  }
  $permanentMainRules = $mainRuleList.ToArray()
  $permanentScmRules = $mainRuleList.ToArray()

  if ($existingSite) {
    if (-not $ExistingWorkflowPlanId -and $existingSite.properties.serverFarmId) {
      $ExistingWorkflowPlanId = [string]$existingSite.properties.serverFarmId
    }
    if (-not $VnetIntegrationSubnetId -and $existingSite.properties.virtualNetworkSubnetId) {
      $VnetIntegrationSubnetId = [string]$existingSite.properties.virtualNetworkSubnetId
    }
  }

  # Inspect hosting plan ('asp-az01-stg-cloudwiz-msp-logic-01')
  $isWorkflowStandardPlan = $true
  $planInheritedTags = @{}
  if ($ExistingWorkflowPlanId -and ($ExistingWorkflowPlanId -notlike "/subscriptions/$subscription/*")) {
    if (-not $explicitExistingPlan) {
      $ExistingWorkflowPlanId = ''
    } else {
      throw "ExistingWorkflowPlanId '$ExistingWorkflowPlanId' does not match active subscription '$subscription'."
    }
  }
  if ($ExistingWorkflowPlanId) {
    $planNameFromId = ($ExistingWorkflowPlanId -split '/')[-1]
    if ($planNameFromId) { $WorkflowPlanName = $planNameFromId }
    $planObj = Invoke-AzJson resource show --ids $ExistingWorkflowPlanId --api-version 2023-12-01 -AllowFailure
    if (-not $planObj) {
      Write-Host "    Plan '$WorkflowPlanName' does not exist yet; will provision WorkflowStandard ($WorkflowPlanSku) '$WorkflowPlanName' in '$ResourceGroup'."
      $ExistingWorkflowPlanId = ''
    } else {
      if ($planObj.PSObject.Properties['tags'] -and $planObj.tags) {
        foreach ($pt in $planObj.tags.PSObject.Properties) {
          if (-not $pt.Name.StartsWith('hidden-')) { $planInheritedTags[$pt.Name] = [string]$pt.Value }
        }
      }
      $rawConns = Invoke-AzJson rest --method get --url "https://management.azure.com$ExistingWorkflowPlanId/virtualNetworkConnections?api-version=2023-12-01" -AllowFailure
      $conns = if ($rawConns -and $rawConns.PSObject.Properties['value']) { ConvertTo-CleanArray $rawConns.value } else { ConvertTo-CleanArray $rawConns }
      $validConn = ConvertTo-CleanArray ($conns | Where-Object { $_ -and $_.properties -and $_.properties.vnetResourceId }) | Select-Object -First 1
      if (-not $VnetIntegrationSubnetId -and $validConn) {
        $VnetIntegrationSubnetId = [string]$validConn.properties.vnetResourceId
      }

      if ($planObj.properties.reserved -eq $true) {
        $numSites = if ($planObj.properties.PSObject.Properties['numberOfSites'] -and $null -ne $planObj.properties.numberOfSites) { [int]$planObj.properties.numberOfSites } else { 0 }
        if ($numSites -gt 0) {
          throw (
            "Plan '$WorkflowPlanName' ($ExistingWorkflowPlanId) is a Linux plan (reserved=true) currently hosting $numSites site(s). " +
            "Azure Logic Apps Standard (non-container) requires a WorkflowStandard (WS1+) or Windows plan (reserved=false)."
          )
        }
        if ($WhatIfPreview) {
          Write-Host "    [WhatIf] Empty Linux plan '$WorkflowPlanName' (reserved=true, numberOfSites=0) will be replaced in-place with WorkflowStandard ($WorkflowPlanSku) '$WorkflowPlanName'." -ForegroundColor Yellow
          $ExistingWorkflowPlanId = ''
        } else {
          Write-Step "Replacing empty Linux plan '$WorkflowPlanName' (reserved=true, 0 sites) with WorkflowStandard ($WorkflowPlanSku) '$WorkflowPlanName'"
          Invoke-Az rest --method delete --url "https://management.azure.com$ExistingWorkflowPlanId`?api-version=2023-12-01" | Out-Null
          for ($pw = 1; $pw -le 36; $pw++) {
            $stillPlan = Invoke-AzJson resource show --ids $ExistingWorkflowPlanId --api-version 2023-12-01 -AllowFailure
            if (-not $stillPlan) { break }
            Start-Sleep -Seconds 5
          }
          $ExistingWorkflowPlanId = ''
        }
      } else {
        $isWorkflowStandardPlan = ($planObj.sku -and ([string]$planObj.sku.tier -ieq 'WorkflowStandard'))
        Write-Host "    Using existing plan '$WorkflowPlanName' (tier=$($planObj.sku.tier), name=$($planObj.sku.name), reserved=false)."
      }
    }
  }

  # VNet Integration Subnet Resolution (explicit -> existing plan/site -> unused /27 -> auto-create /27)
  if (-not $VnetIntegrationSubnetId -and $PrivateEndpointSubnetId) {
    $peVnetId = ($PrivateEndpointSubnetId -split '/subnets/')[0]
    $peVnetObj = Invoke-AzJson network vnet show --ids $peVnetId -AllowFailure
    if ($peVnetObj) {
      $vnetSegs = $peVnetId -split '/'
      $vnetRgName = $vnetSegs[4]
      $vnetResName = $vnetSegs[8]

      if ($VnetIntegrationSubnetName) {
        $namedSub = ConvertTo-CleanArray ($peVnetObj.subnets | Where-Object { $_.name -ieq $VnetIntegrationSubnetName }) | Select-Object -First 1
        if ($namedSub) {
          $VnetIntegrationSubnetId = [string]$namedSub.id
        } else {
          $subCidrToUse = if ($VnetIntegrationSubnetPrefix) { $VnetIntegrationSubnetPrefix.Trim() } else { Find-SmallestFree27Cidr $peVnetObj }
          if (-not $subCidrToUse) { throw "Could not find a free /27 CIDR in '$vnetResName' for '$VnetIntegrationSubnetName'." }
          $createdSub = Invoke-AzJson network vnet subnet create -g $vnetRgName --vnet-name $vnetResName -n $VnetIntegrationSubnetName --address-prefixes $subCidrToUse --delegations 'Microsoft.Web/serverFarms'
          $VnetIntegrationSubnetId = [string]$createdSub.id
        }
      }

      if (-not $VnetIntegrationSubnetId) {
        $freeLogicSub = ConvertTo-CleanArray (
          $peVnetObj.subnets | Where-Object {
            $_.name -notmatch '(?i)pe$' -and
            ((Get-SafeCount (ConvertTo-CleanArray ($_.delegations | Where-Object { $_ -and $_.serviceName -ieq 'Microsoft.Web/serverFarms' }))) -gt 0) -and
            ((Get-SafeCount (ConvertTo-CleanArray $_.serviceAssociationLinks)) -eq 0) -and
            ((Get-SafeCount (ConvertTo-CleanArray $_.ipConfigurations)) -eq 0)
          }
        ) | Select-Object -First 1

        if ($freeLogicSub) {
          $VnetIntegrationSubnetId = [string]$freeLogicSub.id
          Write-Host "    Selected unused VNet Integration subnet: $($freeLogicSub.name)"
        } elseif (-not $WhatIfPreview) {
          $newLogicSubCidr = Find-SmallestFree27Cidr $peVnetObj
          if ($newLogicSubCidr) {
            $newLogicSubName = 'sbn-az01-og084902-cloudwiz-msp-logic-01'
            for ($sIdx = 1; $sIdx -le 9; $sIdx++) {
              $candSubName = ('sbn-az01-og084902-cloudwiz-msp-logic-{0:D2}' -f $sIdx)
              $taken = ConvertTo-CleanArray ($peVnetObj.subnets | Where-Object { $_.name -ieq $candSubName })
              if ((Get-SafeCount $taken) -eq 0) { $newLogicSubName = $candSubName; break }
            }
            $siblingSub = ConvertTo-CleanArray (
              $peVnetObj.subnets | Where-Object {
                $_.name -notmatch '(?i)pe$' -and ($_.networkSecurityGroup -or $_.routeTable)
              }
            ) | Select-Object -First 1

            $createSubArgs = @(
              'network', 'vnet', 'subnet', 'create',
              '-g', $vnetRgName,
              '--vnet-name', $vnetResName,
              '-n', $newLogicSubName,
              '--address-prefixes', $newLogicSubCidr,
              '--delegations', 'Microsoft.Web/serverFarms'
            )
            if ($siblingSub -and $siblingSub.networkSecurityGroup -and $siblingSub.networkSecurityGroup.id) {
              $createSubArgs += @('--network-security-group', [string]$siblingSub.networkSecurityGroup.id)
            }
            if ($siblingSub -and $siblingSub.routeTable -and $siblingSub.routeTable.id) {
              $createSubArgs += @('--route-table', [string]$siblingSub.routeTable.id)
            }
            Write-Host "    Creating /27 VNet Integration subnet '$newLogicSubName' ($newLogicSubCidr) in '$vnetResName'..."
            $createdAutoSub = Invoke-AzJson @createSubArgs -AllowFailure
            if (-not $createdAutoSub) {
              $fallbackSubArgs = @(
                'network', 'vnet', 'subnet', 'create',
                '-g', $vnetRgName,
                '--vnet-name', $vnetResName,
                '-n', $newLogicSubName,
                '--address-prefixes', $newLogicSubCidr,
                '--delegations', 'Microsoft.Web/serverFarms'
              )
              if ($siblingSub -and $siblingSub.networkSecurityGroup -and $siblingSub.networkSecurityGroup.id) {
                $fallbackSubArgs += @('--network-security-group', [string]$siblingSub.networkSecurityGroup.id)
              }
              $createdAutoSub = Invoke-AzJson @fallbackSubArgs
            }
            $VnetIntegrationSubnetId = [string]$createdAutoSub.id
          }
        }
      }
    }
  }

  # Diagnostic settings dedup (prevent 409 Conflict when Policy DINE already attached a setting)
  $skipDiagSettings = $false
  if ($existingSite -and $LogAnalyticsWorkspace) {
    $existingDiagsRaw = Invoke-AzJson rest --method get --url "https://management.azure.com$logicAppId/providers/Microsoft.Insights/diagnosticSettings?api-version=2021-05-01-preview" -AllowFailure
    $existingDiags = if ($existingDiagsRaw -and $existingDiagsRaw.PSObject.Properties['value']) { ConvertTo-CleanArray $existingDiagsRaw.value } else { ConvertTo-CleanArray $existingDiagsRaw }
    foreach ($diag in $existingDiags) {
      if ($diag -and $diag.properties -and $diag.properties.workspaceId -and
          ([string]$diag.properties.workspaceId -ieq $LogAnalyticsWorkspace) -and
          ([string]$diag.name -ine "diag-$LogicAppName")) {
        $skipDiagSettings = $true
        break
      }
    }
  }

  # Private Endpoint & VNet-linked Private DNS Zone ('privatelink.azurewebsites.net')
  $deployPeInTemplate = $EnableLogicAppPrivateEndpoint -and (-not [string]::IsNullOrWhiteSpace($PrivateEndpointSubnetId))
  $preExistingPeId = ''
  $sitesPrivateDnsZoneId = ''

  if ($existingSite -and $existingSite.properties -and $existingSite.properties.PSObject.Properties['privateEndpointConnections']) {
    foreach ($pec in (ConvertTo-CleanArray $existingSite.properties.privateEndpointConnections)) {
      $pecProps = if ($pec.PSObject.Properties['properties'] -and $pec.properties) { $pec.properties } else { $pec }
      $st = if ($pecProps -and $pecProps.PSObject.Properties['privateLinkServiceConnectionState'] -and $pecProps.privateLinkServiceConnectionState) { [string]$pecProps.privateLinkServiceConnectionState.status } else { '' }
      $peArmId = if ($pecProps -and $pecProps.PSObject.Properties['privateEndpoint'] -and $pecProps.privateEndpoint) { [string]$pecProps.privateEndpoint.id } else { '' }
      if ($peArmId -and ($st -ieq 'Approved')) {
        $preExistingPeId = $peArmId
        $deployPeInTemplate = $false
        Write-Host "    Existing Private Endpoint '$((($peArmId -split '/')[-1]))' is Approved -- preserving untouched."
        break
      }
    }
  }
  if ($deployPeInTemplate -and $PrivateEndpointSubnetId) {
    $allPes = ConvertTo-CleanArray (Invoke-AzJson network private-endpoint list -AllowFailure)
    foreach ($pe in $allPes) {
      $peState = if ($pe.PSObject.Properties['provisioningState']) { [string]$pe.provisioningState } elseif ($pe.PSObject.Properties['properties'] -and $pe.properties) { [string]$pe.properties.provisioningState } else { '' }
      if ($peState -ine 'Succeeded') { continue }
      $connsRaw = if ($pe.PSObject.Properties['privateLinkServiceConnections'] -and $pe.privateLinkServiceConnections) { $pe.privateLinkServiceConnections } elseif ($pe.PSObject.Properties['properties'] -and $pe.properties) { $pe.properties.privateLinkServiceConnections } else { $null }
      foreach ($conn in (ConvertTo-CleanArray $connsRaw)) {
        $cp = if ($conn.PSObject.Properties['properties'] -and $conn.properties) { $conn.properties } else { $conn }
        if ($cp -and $cp.PSObject.Properties['privateLinkServiceId'] -and ([string]$cp.privateLinkServiceId -ieq $logicAppId)) {
          $preExistingPeId = [string]$pe.id
          $deployPeInTemplate = $false
          Write-Host "    Existing Private Endpoint '$($pe.name)' is Succeeded -- preserving untouched."
          break
        }
      }
      if (-not $deployPeInTemplate) { break }
    }
  }

  if ($deployPeInTemplate -and $PrivateEndpointSubnetId) {
    $targetVnetId = ($PrivateEndpointSubnetId -split '/subnets/')[0]
    $vnetRgForDns = ($targetVnetId -split '/')[4]
    $vnetNameForDns = ($targetVnetId -split '/')[-1]
    $sitesZoneName = 'privatelink.azurewebsites.net'

    $prefSitesZone = Invoke-AzJson network private-dns zone show -g $vnetRgForDns -n $sitesZoneName -AllowFailure
    if ($prefSitesZone -and $prefSitesZone.id) {
      $sitesPrivateDnsZoneId = [string]$prefSitesZone.id
    } else {
      $allZones = ConvertTo-CleanArray ((Invoke-AzJson resource list --resource-type 'Microsoft.Network/privateDnsZones' -AllowFailure) | Where-Object { $_ -and $_.name -ieq $sitesZoneName })
      foreach ($zCand in $allZones) {
        $zLinksResp = Invoke-AzJson rest --method get --url "https://management.azure.com$($zCand.id)/virtualNetworkLinks?api-version=2020-06-01" -AllowFailure
        $zLinks = if ($zLinksResp -and $zLinksResp.PSObject.Properties['value']) { ConvertTo-CleanArray $zLinksResp.value } else { @() }
        $isLinkedToTarget = (Get-SafeCount (ConvertTo-CleanArray ($zLinks | Where-Object {
          $_ -and $_.properties -and $_.properties.virtualNetwork -and ([string]$_.properties.virtualNetwork.id -ieq $targetVnetId)
        }))) -gt 0
        if ($isLinkedToTarget) {
          $sitesPrivateDnsZoneId = [string]$zCand.id
          break
        }
      }
    }

    if ($sitesPrivateDnsZoneId -and (-not $WhatIfPreview)) {
      $chkLinksResp = Invoke-AzJson rest --method get --url "https://management.azure.com$sitesPrivateDnsZoneId/virtualNetworkLinks?api-version=2020-06-01" -AllowFailure
      $chkLinks = if ($chkLinksResp -and $chkLinksResp.PSObject.Properties['value']) { ConvertTo-CleanArray $chkLinksResp.value } else { @() }
      $hasTargetLink = (Get-SafeCount (ConvertTo-CleanArray ($chkLinks | Where-Object {
        $_ -and $_.properties -and $_.properties.virtualNetwork -and ([string]$_.properties.virtualNetwork.id -ieq $targetVnetId)
      }))) -gt 0
      if (-not $hasTargetLink) {
        $lnkName = "link-$vnetNameForDns"
        if ($lnkName.Length -gt 80) { $lnkName = $lnkName.Substring(0, 80) }
        $lnkBody = New-TempFile (@{
          location   = 'global'
          properties = @{
            virtualNetwork      = @{ id = $targetVnetId }
            registrationEnabled = $false
          }
        } | ConvertTo-Json -Depth 6 -Compress)
        $null = Invoke-Az rest --method put --url "https://management.azure.com$sitesPrivateDnsZoneId/virtualNetworkLinks/$lnkName`?api-version=2020-06-01" --body "@$lnkBody" -AllowFailure
      }
    }
  }

  # Tags inheritance from existing RG / Plan / user config
  $effectiveTags = @{ Application = 'sendbot'; HostingPlatform = 'logic-app-standard' }
  foreach ($pk in $planInheritedTags.Keys) { $effectiveTags[$pk] = $planInheritedTags[$pk] }
  $rgObj = Invoke-AzJson group show -n $ResourceGroup -AllowFailure
  if ($rgObj -and $rgObj.PSObject.Properties['tags'] -and $rgObj.tags) {
    foreach ($p in $rgObj.tags.PSObject.Properties) {
      if (-not $p.Name.StartsWith('hidden-')) { $effectiveTags[$p.Name] = [string]$p.Value }
    }
  }
  foreach ($k in $Tags.Keys) { $effectiveTags[$k] = [string]$Tags[$k] }
  if (($effectiveTags.ContainsKey('Service') -or $effectiveTags.ContainsKey('ServiceGrade') -or $effectiveTags.ContainsKey('Name')) -and (-not $Tags.ContainsKey('Name'))) {
    $effectiveTags['Name'] = $LogicAppName
  }
  if (-not $rgExists -and (-not $WhatIfPreview)) {
    $tagArgs = @($effectiveTags.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" })
    Invoke-Az group create -n $ResourceGroup -l $Location --tags @tagArgs -o none | Out-Null
  }

  $templateFile = Join-Path $PSScriptRoot 'azuredeploy.json'
  $bicepFile = Join-Path $PSScriptRoot 'main.bicep'
  if (-not (Test-Path -LiteralPath $templateFile)) { $templateFile = $bicepFile }

  # Always deploy ARM with logicAppPublicNetworkAccess = 'Disabled' (KT Azure Policy 1ecd1aa5e35f50d5ab9c6d0d sandwich)
  $useDisabledSandwich = ($LogicAppPublicNetworkAccess -eq 'Enabled') -and $allowAppServiceIpRules
  $armPublicNetworkAccess = 'Disabled'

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
      skipDiagnosticSettings          = @{ value = $skipDiagSettings }
      logicAppPublicNetworkAccess     = @{ value = $armPublicNetworkAccess }
      allowedIpCidrs                  = @{ value = @($AllowedIpCidrs | Where-Object { $_ }) }
      vnetIntegrationSubnetId         = @{ value = $VnetIntegrationSubnetId }
      vnetRouteAllEnabled             = @{ value = $VnetRouteAllEnabled }
      privateEndpointSubnetId         = @{ value = $PrivateEndpointSubnetId }
      enableLogicAppPrivateEndpoint   = @{ value = $deployPeInTemplate }
      sitesPrivateDnsZoneId           = @{ value = $sitesPrivateDnsZoneId }
      mailAllowedSenders              = @{ value = $MailAllowedSenders }
      mailDefaultSender               = @{ value = $MailDefaultSender }
      mailAllowedCallers              = @{ value = $MailAllowedCallers }
      mailAcsEndpoint                 = @{ value = $MailAcsEndpoint }
      callerEntraClientId             = @{ value = $CallerEntraClientId }
      assignDataPlaneRbac             = @{ value = [bool]$AssignRoleAssignments }
      tags                            = @{ value = $effectiveTags }
    }
  }
  $paramFile = New-TempFile ($paramObj | ConvertTo-Json -Depth 10)

  Write-Step "Validating shared Logic App Standard infrastructure with ARM what-if ($LogicAppName in $ResourceGroup)"
  if ($rgExists) {
    Write-Host (Invoke-Az deployment group what-if -g $ResourceGroup --name 'shared-mail-logicapp-preview' --template-file $templateFile --parameters "@$paramFile")
  } else {
    Write-Host "    [WhatIf] Resource Group '$ResourceGroup' will be created prior to ARM deployment."
  }
  if ($WhatIfPreview) { return }

  function Restore-LogicAppNetworkAccess {
    $targetPna = if ($useDisabledSandwich) { 'Enabled' } else { $LogicAppPublicNetworkAccess }
    $defAction = if ($targetPna -eq 'Disabled' -or (Get-SafeCount $permanentMainRules) -gt 0) { 'Deny' } else { 'Allow' }
    $restoreBody = New-TempFile (@{
      location   = $Location
      properties = @{
        publicNetworkAccess = $targetPna
        siteConfig          = @{
          publicNetworkAccess                    = $targetPna
          ipSecurityRestrictions                 = $permanentMainRules
          ipSecurityRestrictionsDefaultAction    = $defAction
          scmIpSecurityRestrictions              = $permanentScmRules
          scmIpSecurityRestrictionsDefaultAction = $defAction
          scmIpSecurityRestrictionsUseMain       = $false
        }
      }
    } | ConvertTo-Json -Depth 10 -Compress)
    $null = Invoke-Az rest --method patch --url "https://management.azure.com$logicAppId`?api-version=2023-12-01" --body "@$restoreBody" -o none -AllowFailure
  }

  # Step A of KT Policy Sandwich: lock down to Disabled before mutating site/ARM config
  if ($existingSite -and $existingSite.properties -and ($existingSite.properties.publicNetworkAccess -ne 'Disabled')) {
    $restorePostChangeAccessPending = $true
    Write-Step "Switching '$LogicAppName' Public Network Access to 'Disabled' before configuration changes (KT Azure Policy)"
    $disBody = New-TempFile (@{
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
    } | ConvertTo-Json -Depth 10 -Compress)
    Invoke-Az rest --method patch --url "https://management.azure.com$logicAppId`?api-version=2023-12-01" --body "@$disBody" -o none | Out-Null
    for ($dw = 1; $dw -le 8; $dw++) {
      $curSite = Invoke-AzJson resource show --ids $logicAppId --api-version 2023-12-01 -AllowFailure
      if ($curSite -and $curSite.properties -and $curSite.properties.publicNetworkAccess -eq 'Disabled') { break }
      Start-Sleep -Seconds 3
    }
  } elseif ($useDisabledSandwich) {
    $restorePostChangeAccessPending = $true
  }

  Write-Step "Deploying shared Logic App Standard ($LogicAppName on $WorkflowPlanName in $ResourceGroup)"
  $deployName = "shared-mail-logicapp-$(Get-Date -Format 'yyyyMMddHHmmss')"
  $outputs = Invoke-AzJson deployment group create -g $ResourceGroup --name $deployName --template-file $templateFile --parameters "@$paramFile" --query properties.outputs
  $principalId = [string]$outputs.principalId.value
  $miClientId = [string]$outputs.managedIdentityClientId.value
  $miNameOut = [string]$outputs.managedIdentityName.value
  $hostName = [string]$outputs.logicAppHostName.value
  $peId = if ($outputs.PSObject.Properties['logicAppPrivateEndpointId'] -and $outputs.logicAppPrivateEndpointId.value) { [string]$outputs.logicAppPrivateEndpointId.value } else { $preExistingPeId }

  # Prepare workflow ZIP (use pre-built shared-mail-logicapp.zip in kit if present, else pure .NET ZipArchive)
  Write-Step "Preparing 'send-mail' workflow package (host.json + connections.json + send-mail/workflow.json)"
  $bundledWfZip = Join-Path $PSScriptRoot 'shared-mail-logicapp.zip'
  $zipPath = ''
  if (Test-Path -LiteralPath $bundledWfZip -PathType Leaf) {
    $shaFile = "$bundledWfZip.sha256"
    if (Test-Path -LiteralPath $shaFile -PathType Leaf) {
      $expectedSha = ((([System.IO.File]::ReadAllText($shaFile)).Trim() -split '\s+')[0]).ToLowerInvariant()
      $actualSha = Get-Sha256Hex $bundledWfZip
      if ($expectedSha -and ($expectedSha -ne $actualSha)) {
        throw "SHA-256 mismatch for '$bundledWfZip' (expected $expectedSha, got $actualSha)."
      }
    }
    $zipPath = Join-Path ([System.IO.Path]::GetTempPath()) ("sendbot-wf-" + [Guid]::NewGuid().ToString('N') + ".zip")
    $tempFiles.Add($zipPath)
    Copy-Item -LiteralPath $bundledWfZip -Destination $zipPath -Force
  } else {
    $workflowRoot = if (Test-Path -LiteralPath (Join-Path $PSScriptRoot '..\host.json')) { (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path } else { $PSScriptRoot }
    $zipPath = Join-Path ([System.IO.Path]::GetTempPath()) ("sendbot-wf-" + [Guid]::NewGuid().ToString('N') + ".zip")
    $tempFiles.Add($zipPath)
    Build-WorkflowZipNet -WorkflowRootDir $workflowRoot -OutZipPath $zipPath
  }

  $peMainIp = ''
  $peScmIp = ''
  if ($peId) {
    $peDetail = Invoke-AzJson resource show --ids $peId --api-version 2024-05-01 -AllowFailure
    if ($peDetail -and $peDetail.properties -and $peDetail.properties.PSObject.Properties['customDnsConfigs']) {
      foreach ($cdc in (ConvertTo-CleanArray $peDetail.properties.customDnsConfigs)) {
        $ips = ConvertTo-CleanArray $cdc.ipAddresses
        if ((Get-SafeCount $ips) -eq 0) { continue }
        if ([string]$cdc.fqdn -match '\.scm\.') {
          $peScmIp = [string]$ips[0]
        } elseif (-not $peMainIp) {
          $peMainIp = [string]$ips[0]
        }
      }
      if (-not $peScmIp) { $peScmIp = $peMainIp }
    }
  }

  if ($useDisabledSandwich) {
    Write-Step "Restoring '$LogicAppName' Public Network Access to 'Select Virtual Network and IP Addresses'"
    Restore-LogicAppNetworkAccess
    $restorePostChangeAccessPending = $false
  }

  $curlCmd = Resolve-CurlBinary
  $nullDevice = if ($env:OS -eq 'Windows_NT') { 'NUL' } else { '/dev/null' }
  $deployMode = 'kudu_temp_scm_ip'
  $useResolve = $false

  for ($pTry = 1; $pTry -le 5; $pTry++) {
    $tok = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
    $prevEap = $ErrorActionPreference
    try {
      $ErrorActionPreference = 'Continue'
      $dirCode = ((& $curlCmd -sS -o $nullDevice -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $tok" "https://$LogicAppName.scm.azurewebsites.net/api/deployments" 2>$null) -join '').Trim()
    } finally { $ErrorActionPreference = $prevEap }
    if ($dirCode -eq '200') { $deployMode = 'kudu_direct'; break }
    if ($peScmIp) {
      $prevEap = $ErrorActionPreference
      try {
        $ErrorActionPreference = 'Continue'
        $resCode = ((& $curlCmd -sS -o $nullDevice -w '%{http_code}' --connect-timeout 4 --max-time 15 --resolve "$LogicAppName.scm.azurewebsites.net:443:$peScmIp" -H "Authorization: Bearer $tok" "https://$LogicAppName.scm.azurewebsites.net/api/deployments" 2>$null) -join '').Trim()
      } finally { $ErrorActionPreference = $prevEap }
      if ($resCode -eq '200') { $deployMode = 'kudu_resolve'; $useResolve = $true; break }
    }
    Start-Sleep -Seconds 4
  }

  $tempScmOpened = $false
  try {
    if ($deployMode -eq 'kudu_temp_scm_ip') {
      if (-not $allowAppServiceIpRules) {
        throw "Cannot reach Kudu Private Endpoint for '$LogicAppName' from this network, and temporary SCM IP allowlisting is ONLY permitted in sub-az01-og084902-stg-cloudwiz ($ktStgCloudwizSubId)."
      }
      $callerIps = New-Object 'System.Collections.Generic.List[string]'
      $seenCaller = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
      foreach ($ipSvc in @('https://api.ipify.org', 'https://ifconfig.me/ip', 'https://checkip.amazonaws.com', 'https://ipv4.icanhazip.com')) {
        $prevEap = $ErrorActionPreference
        try {
          $ErrorActionPreference = 'Continue'
          $candIp = ((& $curlCmd -4 -fsS --connect-timeout 4 --max-time 8 $ipSvc 2>$null) -join '').Trim()
        } finally { $ErrorActionPreference = $prevEap }
        if ($candIp -match '^\d{1,3}(\.\d{1,3}){3}$' -and $seenCaller.Add($candIp)) {
          $callerIps.Add($candIp)
        }
      }
      if ($callerIps.Count -eq 0) { throw "Could not determine caller IPv4 for temporary SCM rule." }
      $callerIpSummary = ($callerIps | ForEach-Object { "$_/32" }) -join ', '

      Write-Step "Temporarily allowing deployer IP ($callerIpSummary) on Kudu SCM (DefaultAction=Deny)"
      $scmTempRules = @()
      $tIdx = 0
      foreach ($cip in $callerIps) {
        $scmTempRules += @{ name = "temp-deployer-scm-$($tIdx + 1)"; ipAddress = "$cip/32"; action = 'Allow'; priority = (80 + $tIdx) }
        $tIdx++
      }
      $scmTempRules += $permanentScmRules

      $openBody = New-TempFile (@{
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
      } | ConvertTo-Json -Depth 10 -Compress)
      Invoke-Az rest --method patch --url "https://management.azure.com$logicAppId`?api-version=2023-12-01" --body "@$openBody" -o none | Out-Null
      $tempScmOpened = $true

      $scmReady = $false
      for ($w = 1; $w -le 30; $w++) {
        $t = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
        $prevEap = $ErrorActionPreference
        try {
          $ErrorActionPreference = 'Continue'
          $chkCode = ((& $curlCmd -4 -sS -o $nullDevice -w '%{http_code}' --connect-timeout 5 --max-time 15 -H "Authorization: Bearer $t" "https://$LogicAppName.scm.azurewebsites.net/api/deployments" 2>$null) -join '').Trim()
        } finally { $ErrorActionPreference = $prevEap }
        if ($chkCode -eq '200') { $scmReady = $true; break }
        Start-Sleep -Seconds 6
      }
      if (-not $scmReady) {
        throw "Kudu SCM for '$LogicAppName' did not become reachable for [$callerIpSummary] within 180s."
      }
    }

    Write-Step "Streaming 'send-mail' workflow ZIP to Kudu ($deployMode)"
    $uploadedCode = ''
    for ($upAttempt = 1; $upAttempt -le 5; $upAttempt++) {
      $t = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
      $cArgs = @('-4', '-sS', '-o', $nullDevice, '-w', '%{http_code}', '--connect-timeout', '15', '--max-time', '300')
      if ($useResolve) { $cArgs += @('--resolve', "$LogicAppName.scm.azurewebsites.net:443:$peScmIp") }
      $cArgs += @(
        '-X', 'POST',
        '-H', 'Expect:',
        '-H', "Authorization: Bearer $t",
        '-H', 'Content-Type: application/octet-stream',
        '--data-binary', "@$zipPath",
        "https://$LogicAppName.scm.azurewebsites.net/api/zipdeploy?isAsync=true"
      )
      $prevEap = $ErrorActionPreference
      try {
        $ErrorActionPreference = 'Continue'
        $uploadedCode = ((& $curlCmd @cArgs 2>$null) -join '').Trim()
      } finally { $ErrorActionPreference = $prevEap }
      if ($uploadedCode -match '^20\d$') { break }
      if ($upAttempt -lt 5) { Start-Sleep -Seconds 8 }
    }
    if ($uploadedCode -notmatch '^20\d$') {
      throw "Workflow zipdeploy failed after 5 attempts (last HTTP $uploadedCode)."
    }

    if ($uploadedCode -eq '202') {
      for ($dp = 1; $dp -le 45; $dp++) {
        Start-Sleep -Seconds 4
        $t = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
        $dArgs = @('-4', '-fsS', '--connect-timeout', '8', '--max-time', '20')
        if ($useResolve) { $dArgs += @('--resolve', "$LogicAppName.scm.azurewebsites.net:443:$peScmIp") }
        $dArgs += @('-H', "Authorization: Bearer $t", "https://$LogicAppName.scm.azurewebsites.net/api/deployments/latest")
        $prevEap = $ErrorActionPreference
        try {
          $ErrorActionPreference = 'Continue'
          $latestRaw = (& $curlCmd @dArgs 2>$null) -join "`n"
        } finally { $ErrorActionPreference = $prevEap }
        if ($latestRaw) {
          $latestObj = $latestRaw | ConvertFrom-Json
          if ($latestObj -and $latestObj.complete) {
            if ($latestObj.status -ne 4) {
              throw "Workflow deployment failed on Kudu (status=$($latestObj.status)): $($latestObj.status_text)"
            }
            break
          }
        }
      }
    }

    # Verify 'send-mail/workflow.json' is physically deployed on wwwroot via Kudu VFS
    $t = (Invoke-Az account get-access-token --resource https://management.azure.com --query accessToken -o tsv).Trim()
    $vfsArgs = @('-4', '-sS', '-o', $nullDevice, '-w', '%{http_code}', '--connect-timeout', '8', '--max-time', '20')
    if ($useResolve) { $vfsArgs += @('--resolve', "$LogicAppName.scm.azurewebsites.net:443:$peScmIp") }
    $vfsArgs += @('-H', "Authorization: Bearer $t", "https://$LogicAppName.scm.azurewebsites.net/api/vfs/site/wwwroot/send-mail/workflow.json")
    $prevEap = $ErrorActionPreference
    try {
      $ErrorActionPreference = 'Continue'
      $vfsCode = ((& $curlCmd @vfsArgs 2>$null) -join '').Trim()
    } finally { $ErrorActionPreference = $prevEap }
    if ($vfsCode -eq '200') {
      Write-Host "    Verified 'send-mail/workflow.json' deployed under /site/wwwroot/send-mail/workflow.json."
    }
  } finally {
    if ($tempScmOpened) {
      Write-Step "Removing temporary deployer SCM rule and restoring configured network access ($LogicAppPublicNetworkAccess)"
      Restore-LogicAppNetworkAccess
      $restorePostChangeAccessPending = $false
    }
  }

  Invoke-Az webapp restart -g $ResourceGroup -n $LogicAppName -o none -AllowFailure | Out-Null

  if ($KeyVault -and $CallbackUrlKeyVaultSecretName) {
    Write-Step "Registering trigger callback URL in dedicated Key Vault secret '$CallbackUrlKeyVaultSecretName'"
    $cb = Invoke-AzJson rest --method post --url "https://management.azure.com$logicAppId/hostruntime/runtime/webhooks/workflow/api/management/workflows/send-mail/triggers/manual/listCallbackUrl?api-version=2023-12-01" -AllowFailure
    if ($cb -and $cb.value) {
      $secretBody = New-TempFile (@{ properties = @{ value = [string]$cb.value; contentType = 'text/plain' } } | ConvertTo-Json -Compress)
      Invoke-Az rest --method put --url "https://management.azure.com$KeyVault/secrets/$CallbackUrlKeyVaultSecretName`?api-version=2023-07-01" --body "@$secretBody" -o none | Out-Null
      Write-Host "    Saved callback URL secret '$CallbackUrlKeyVaultSecretName' in Key Vault (SAS value redacted)." -ForegroundColor Green
    } else {
      Write-Warning "Workflow runtime is still initializing (Storage RBAC pending on staz01stgcloudwizmsprt01). Re-run after granting Storage RBAC to store '$CallbackUrlKeyVaultSecretName' automatically."
    }
  }

  Write-Host "`nShared Mail Logic App & 'send-mail' workflow deployed successfully!" -ForegroundColor Green
  Write-Host "  Resource Group:  $ResourceGroup"
  Write-Host "  Hosting Plan:    $WorkflowPlanName"
  Write-Host "  Logic App Name:  $LogicAppName (https://$hostName)"
  if ($peId) {
    $peSummaryIp = if ($peMainIp) { " ($peMainIp)" } else { '' }
    Write-Host "  Private Endpoint: $((($peId -split '/')[-1]))$peSummaryIp"
  }
  Write-Host "  Workflow:        send-mail (HTTP POST trigger, Microsoft Graph / ACS Managed Identity)"
  Write-Host "  Managed ID:      $miNameOut (principalId=$principalId, clientId=$miClientId)"
  Write-Host "`n[Next Step for KT RBAC & Exchange Administrator]" -ForegroundColor Yellow
  Write-Host "  1. Runtime Storage ($(($StorageAccount -split '/')[-1])):"
  Write-Host "     Grant 'Storage Blob Data Owner', 'Storage Queue Data Contributor', and 'Storage Table Data Contributor' -> '$miNameOut' ($principalId)"
  if ($MailAcsEndpoint) {
    Write-Host "  2. Azure Communication Services + Email Services: Grant 'Communication and Email Service Owner' -> '$miNameOut' ($principalId)"
  } else {
    Write-Host "  2. Microsoft Graph: Grant Application role 'Mail.Send' -> '$miNameOut' ($principalId) (optionally scoped via Exchange Online Application RBAC)"
  }
  Write-Host "  3. Restart Logic App after RBAC propagation:"
  Write-Host "     az webapp restart -g $ResourceGroup -n $LogicAppName"
  Write-Host "  4. Retrieve 'send-mail' HTTP Callback URL (once Storage RBAC is active):"
  Write-Host "     az rest --method post --url `"https://management.azure.com$logicAppId/hostruntime/runtime/webhooks/workflow/api/management/workflows/send-mail/triggers/manual/listCallbackUrl?api-version=2023-12-01`" --query value -o tsv"
} finally {
  if ($restorePostChangeAccessPending -and $logicAppId) {
    Restore-LogicAppNetworkAccess
  }
  foreach ($f in $tempFiles) { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue }
}
