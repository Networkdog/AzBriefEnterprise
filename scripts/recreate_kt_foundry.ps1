<#
.SYNOPSIS
    Audits KT's shared Microsoft Foundry account (aif-az01-stg-cloudwiz-msp-01) for VNet Injection and
    clean Capability Host configuration; if misconfigured, snapshots, deletes, purges, creates the minimum
    /27 delegated subnet (sbn-az01-og084902-cloudwiz-msp-foundry-01), and recreates Foundry with the same name.

.DESCRIPTION
    Designed for KT CloudWiz MSP dev/test environment (sub-az01-og084902-stg-cloudwiz / 85917d52-02ad-493b-a2f7-d6180b0750aa)
    using only Azure CLI (az) and Contributor-compatible ARM operations (zero Role Assignment writes):

      1. Checks whether 'aif-az01-stg-cloudwiz-msp-01' already has:
         - allowProjectManagement = true
         - VNet Injection (scenario='agent', useMicrosoftManagedNetwork=false) bound to
           'vnet-az01-og084902-cloudwiz-msp-01/subnets/sbn-az01-og084902-cloudwiz-msp-foundry-01'
         - Account & Project Capability Host (capabilityHostKind='Agents', provisioningState='Succeeded')
           with ZERO BYO connections (no Cosmos DB, no Storage Account, no Foundry IQ / AI Search).
      2. If already compliant (and -ForceRecreate is not set), exits cleanly without deleting anything.
      3. Otherwise:
         - Snapshots existing tags, model deployments, projects, Private Endpoint wiring, and RBAC assignees
           to a local JSON backup file.
         - Deletes child Project capabilityHosts -> Account capabilityHosts -> Projects -> Private Endpoints ->
           Foundry account, then PURGES the soft-deleted Foundry account so the exact same resource name and
           customSubDomainName ('aif-az01-stg-cloudwiz-msp-01') can be reused immediately.
         - Ensures 'sbn-az01-og084902-cloudwiz-msp-foundry-01' exists in 'vnet-az01-og084902-cloudwiz-msp-01'
           with the smallest supported size for Foundry VNet Injection (/27 = 32 addresses) and delegation
           'Microsoft.App/environments'.
         - Recreates 'aif-az01-stg-cloudwiz-msp-01' (publicNetworkAccess='Disabled', VNet Injection enabled),
           recreates 'pe-account-aif-az01-stg-cloudwiz-msp-01' + Private DNS Zone Group (services.ai / openai /
           cognitiveservices), restores model deployments, creates projects ('proj-az01-stg-cloudwiz-msp-01' and
           'proj-az01-stg-cloudwiz-msp-azbrief-01'), and provisions clean Capability Hosts specifying ONLY
           { capabilityHostKind: 'Agents' } (no Cosmos DB, Storage Account, or Foundry IQ).

.EXAMPLE
    # Audit only (read-only check, no changes)
    .\scripts\recreate_kt_foundry.ps1 -CheckOnly

.EXAMPLE
    # Inspect and recreate if VNet Injection or Capability Host is missing/misconfigured
    .\scripts\recreate_kt_foundry.ps1

.EXAMPLE
    # Non-interactive execution (skip confirmation prompt)
    .\scripts\recreate_kt_foundry.ps1 -Yes
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$SubscriptionId = '85917d52-02ad-493b-a2f7-d6180b0750aa',
    [string]$Location = 'koreacentral',
    [string]$FoundryResourceGroup = 'rg-az01-og084902-stg-cloudwiz-msp-ai-01',
    [string]$FoundryAccountName = 'aif-az01-stg-cloudwiz-msp-01',
    [string]$VnetResourceGroup = 'rg-az01-og084902-stg-cloudwiz-msp-network-01',
    [string]$VnetName = 'vnet-az01-og084902-cloudwiz-msp-01',
    [string]$AgentSubnetName = 'sbn-az01-og084902-cloudwiz-msp-foundry-01',
    [string]$AgentSubnetPrefix = '',
    [string]$PrivateEndpointSubnetName = 'sbn-az01-og084902-cloudwiz-msp-pe',
    [string]$PrivateEndpointName = '',
    [string]$DefaultProjectName = 'proj-az01-stg-cloudwiz-msp-01',
    [string]$AzBriefProjectName = 'proj-az01-stg-cloudwiz-msp-azbrief-01',
    [string]$AccountCapabilityHostName = 'agents',
    [string]$ProjectCapabilityHostName = 'caphostproj',
    [string]$BackupDirectory = '',
    [switch]$SkipSubnetNsgInheritance,
    [switch]$SkipSubnetRouteTableInheritance,
    [switch]$CheckOnly,
    [switch]$ForceRecreate,
    [switch]$Yes
)

Set-StrictMode -Off
$ErrorActionPreference = 'Stop'

$tempFiles = New-Object 'System.Collections.Generic.List[string]'

function ConvertTo-CleanArray([object]$InputObject) {
    $list = New-Object 'System.Collections.Generic.List[object]'
    if ($null -eq $InputObject) { return ,$list.ToArray() }
    foreach ($elem in @($InputObject)) {
        if ($null -ne $elem) {
            $list.Add($elem)
        }
    }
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

function New-TempJsonFile([object]$Payload) {
    $path = [System.IO.Path]::GetTempFileName()
    $tempFiles.Add($path)
    $json = $Payload | ConvertTo-Json -Depth 12 -Compress
    [System.IO.File]::WriteAllText($path, $json, (New-Object System.Text.UTF8Encoding($false)))
    return $path
}

function Invoke-AzRaw {
    param(
        [Parameter(ValueFromRemainingArguments = $true)]
        [string[]]$Arguments,
        [switch]$AllowFailure
    )
    $cleanArgs = @($Arguments | Where-Object { $_ -ne '-AllowFailure' })
    $out = & az @cleanArgs 2>&1
    if ($LASTEXITCODE -ne 0) {
        if ($AllowFailure) { return $null }
        throw "az $($cleanArgs -join ' ') failed (exit $LASTEXITCODE):`n$($out -join "`n")"
    }
    return (($out | Out-String).Trim())
}

function Invoke-AzJson {
    param(
        [Parameter(ValueFromRemainingArguments = $true)]
        [string[]]$Arguments,
        [switch]$AllowFailure
    )
    $cleanArgs = @($Arguments | Where-Object { $_ -ne '-AllowFailure' })
    $raw = & az @cleanArgs -o json 2>&1
    if ($LASTEXITCODE -ne 0) {
        if ($AllowFailure) { return $null }
        throw "az $($cleanArgs -join ' ') failed (exit $LASTEXITCODE):`n$($raw -join "`n")"
    }
    $txt = ($raw | Out-String).Trim()
    if ([string]::IsNullOrWhiteSpace($txt)) { return $null }
    return ($txt | ConvertFrom-Json)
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
    if ($prefixLen -lt 8 -or $prefixLen -gt 32) { throw "Unsupported prefix length in '$Cidr'" }
    $blockSize = [int64][Math]::Pow(2, (32 - $prefixLen))
    $start = [int64]([Math]::Floor($ipVal / $blockSize) * $blockSize)
    $end = $start + $blockSize - 1L
    return @{ Start = $start; End = $end; PrefixLength = $prefixLen }
}

function Find-SmallestFree27Cidr([object]$VnetObject) {
    # Foundry Agent Service VNet Injection minimum supported subnet size is /27 (32 IPv4 addresses).
    $targetBlockSize = 32L
    $usedRanges = @()
    foreach ($sub in @($VnetObject.subnets)) {
        $prefixes = @()
        if ($sub.PSObject.Properties['addressPrefix'] -and $sub.addressPrefix) {
            $prefixes += [string]$sub.addressPrefix
        }
        if ($sub.PSObject.Properties['addressPrefixes'] -and $sub.addressPrefixes) {
            foreach ($p in @($sub.addressPrefixes)) {
                if ($p) { $prefixes += [string]$p }
            }
        }
        foreach ($pfx in $prefixes) {
            if ($pfx -match '^\d+\.\d+\.\d+\.\d+/\d+$') {
                $usedRanges += (Get-CidrBounds $pfx)
            }
        }
    }

    foreach ($space in @($VnetObject.addressSpace.addressPrefixes)) {
        if ($space -notmatch '^\d+\.\d+\.\d+\.\d+/\d+$') { continue }
        $spaceBounds = Get-CidrBounds ([string]$space)
        if ($spaceBounds.PrefixLength -gt 27) { continue }
        for ($candStart = $spaceBounds.Start; ($candStart + $targetBlockSize - 1L) -le $spaceBounds.End; $candStart += $targetBlockSize) {
            $candEnd = $candStart + $targetBlockSize - 1L
            $overlaps = $false
            foreach ($u in $usedRanges) {
                if ($candStart -le $u.End -and $candEnd -ge $u.Start) {
                    $overlaps = $true
                    break
                }
            }
            if (-not $overlaps) {
                return "$(ConvertFrom-IPv4Int64 $candStart)/27"
            }
        }
    }
    return $null
}

function Get-CapabilityHostsAtScope([string]$ScopeResourceId) {
    foreach ($ver in @('2025-06-01', '2025-04-01-preview')) {
        $res = Invoke-AzJson rest --method get --url "https://management.azure.com$ScopeResourceId/capabilityHosts?api-version=$ver" -AllowFailure
        if ($null -ne $res) {
            if ($res.PSObject.Properties['value'] -and $null -ne $res.value) {
                return ,(ConvertTo-CleanArray $res.value)
            }
            return ,@()
        }
    }
    return ,@()
}

function Test-CleanBasicCapabilityHost([object]$CapHost) {
    if (-not $CapHost -or -not $CapHost.properties) { return $false }
    $props = $CapHost.properties
    $kind = if ($props.PSObject.Properties['capabilityHostKind']) { [string]$props.capabilityHostKind } else { '' }
    $state = if ($props.PSObject.Properties['provisioningState']) { [string]$props.provisioningState } else { '' }
    if ($kind -notmatch '^(?i)Agents$' -or $state -notmatch '^(?i)Succeeded$') {
        return $false
    }
    foreach ($byoField in @('threadStorageConnections', 'storageConnections', 'vectorStoreConnections')) {
        if ($props.PSObject.Properties[$byoField] -and $null -ne $props.$byoField -and (Get-SafeCount $props.$byoField) -gt 0) {
            return $false
        }
    }
    return $true
}

function Remove-CapabilityHostAndWait([string]$CapHostResourceId) {
    $deleted = $false
    foreach ($ver in @('2025-06-01', '2025-04-01-preview')) {
        $null = Invoke-AzRaw rest --method delete --url "https://management.azure.com$CapHostResourceId`?api-version=$ver" -AllowFailure
        $deleted = $true
        break
    }
    if (-not $deleted) { return }
    for ($i = 1; $i -le 60; $i++) {
        $stillThere = Invoke-AzJson rest --method get --url "https://management.azure.com$CapHostResourceId`?api-version=2025-06-01" -AllowFailure
        if (-not $stillThere) {
            $stillThere = Invoke-AzJson rest --method get --url "https://management.azure.com$CapHostResourceId`?api-version=2025-04-01-preview" -AllowFailure
        }
        if (-not $stillThere) { return }
        Write-Host "    Waiting for Capability Host deletion ($($i * 10)s): $CapHostResourceId"
        Start-Sleep -Seconds 10
    }
    throw "Timed out waiting for Capability Host deletion: $CapHostResourceId"
}

function Put-CleanCapabilityHostAndWait([string]$ParentResourceId, [string]$CapHostName, [string]$ScopeLabel, [switch]$OptionalProjectScope) {
    # Strictly omit CosmosDB (threadStorageConnections), Storage Account (storageConnections),
    # and Foundry IQ / AI Search (vectorStoreConnections).
    $bodyFile = New-TempJsonFile @{
        properties = @{
            capabilityHostKind = 'Agents'
        }
    }
    $apiOrder = if ($OptionalProjectScope) { @('2025-04-01-preview', '2025-06-01') } else { @('2025-06-01', '2025-04-01-preview') }
    $putSucceeded = $false
    $activeApiVer = $apiOrder[0]
    foreach ($ver in $apiOrder) {
        $resp = Invoke-AzRaw rest --method put --url "https://management.azure.com$ParentResourceId/capabilityHosts/$CapHostName`?api-version=$ver" --body "@$bodyFile" -AllowFailure
        if ($null -ne $resp) {
            $putSucceeded = $true
            $activeApiVer = $ver
            break
        }
    }
    if (-not $putSucceeded) {
        if ($OptionalProjectScope) {
            Write-Host "    Note: $ScopeLabel uses the account/platform-managed Basic Capability Host directly (no separate empty project Capability Host required)."
            return
        }
        # Run without -AllowFailure so the exact ARM error message surfaces clearly
        Invoke-AzRaw rest --method put --url "https://management.azure.com$ParentResourceId/capabilityHosts/$CapHostName`?api-version=$($apiOrder[0])" --body "@$bodyFile" | Out-Null
    }

    for ($poll = 1; $poll -le 90; $poll++) {
        $ch = Invoke-AzJson rest --method get --url "https://management.azure.com$ParentResourceId/capabilityHosts/$CapHostName`?api-version=$activeApiVer" -AllowFailure
        $st = if ($ch -and $ch.properties -and $ch.properties.PSObject.Properties['provisioningState']) { [string]$ch.properties.provisioningState } else { 'Creating' }
        if ($st -ieq 'Succeeded') {
            Write-Host "    $ScopeLabel Capability Host '$CapHostName' provisioningState = Succeeded."
            return
        }
        if ($st -in @('Failed', 'Canceled')) {
            throw "$ScopeLabel Capability Host '$CapHostName' failed provisioning (state=$st): $($ch | ConvertTo-Json -Depth 6 -Compress)"
        }
        if ($poll -eq 1 -or ($poll % 3 -eq 0)) {
            Write-Host "    Waiting for $ScopeLabel Capability Host '$CapHostName' (state=$st, elapsed=$($poll * 15)s — async operation can take 5-15 min)..."
        }
        Start-Sleep -Seconds 15
    }
    throw "Timed out waiting for $ScopeLabel Capability Host '$CapHostName' to reach Succeeded."
}

try {
    if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
        throw "Azure CLI ('az') is required."
    }

    Write-Step "Checking Azure CLI context and selecting subscription '$SubscriptionId'"
    if ($SubscriptionId) {
        Invoke-AzRaw account set --subscription $SubscriptionId | Out-Null
    }
    $acctCtx = Invoke-AzJson account show
    if (-not $acctCtx) { throw "Run 'az login' first." }
    $SubscriptionId = [string]$acctCtx.id
    Write-Host "    Tenant:       $($acctCtx.tenantId)"
    Write-Host "    Subscription: $($acctCtx.name) ($SubscriptionId)"

    $vnetResourceId = "/subscriptions/$SubscriptionId/resourceGroups/$VnetResourceGroup/providers/Microsoft.Network/virtualNetworks/$VnetName"
    $expectedAgentSubnetId = "$vnetResourceId/subnets/$AgentSubnetName"
    $peSubnetId = "$vnetResourceId/subnets/$PrivateEndpointSubnetName"
    $accountResourceId = "/subscriptions/$SubscriptionId/resourceGroups/$FoundryResourceGroup/providers/Microsoft.CognitiveServices/accounts/$FoundryAccountName"
    if (-not $PrivateEndpointName) {
        $PrivateEndpointName = "pe-account-$FoundryAccountName"
    }

    Write-Step "Inspecting current state of Foundry account '$FoundryAccountName' ($FoundryResourceGroup)"
    $existingAccount = Invoke-AzJson rest --method get --url "https://management.azure.com$accountResourceId`?api-version=2025-04-01-preview" -AllowFailure

    $issues = New-Object 'System.Collections.Generic.List[string]'
    $existingProjects = @()
    $existingAccountCapHosts = @()
    $existingDeployments = @()
    $existingPes = @()
    $existingRoleAssignments = @()

    if (-not $existingAccount) {
        $issues.Add("Foundry account '$FoundryAccountName' does not exist in '$FoundryResourceGroup'.")
    } else {
        $props = $existingAccount.properties
        $allowProj = ($props.PSObject.Properties['allowProjectManagement'] -and $props.allowProjectManagement -eq $true)
        if (-not $allowProj) {
            $issues.Add("properties.allowProjectManagement is not true.")
        }

        $netInjs = ConvertTo-CleanArray $(if ($props -and $props.PSObject.Properties['networkInjections']) { $props.networkInjections } else { $null })
        $matchedInj = ConvertTo-CleanArray (
            $netInjs | Where-Object {
                $_ -and
                $_.PSObject.Properties['scenario'] -and ([string]$_.scenario -ieq 'agent') -and
                $_.PSObject.Properties['subnetArmId'] -and ([string]$_.subnetArmId -ieq $expectedAgentSubnetId) -and
                ((-not $_.PSObject.Properties['useMicrosoftManagedNetwork']) -or $_.useMicrosoftManagedNetwork -eq $false)
            }
        )
        if ((Get-SafeCount $matchedInj) -eq 0) {
            $currentInjDesc = if ((Get-SafeCount $netInjs) -eq 0) { 'null (no VNet Injection)' } else { (,@($netInjs) | ConvertTo-Json -Depth 4 -Compress) }
            $issues.Add("VNet Injection is not bound to '$expectedAgentSubnetId' (current: $currentInjDesc).")
        }

        $existingAccountCapHosts = ConvertTo-CleanArray (Get-CapabilityHostsAtScope $accountResourceId)
        if ((Get-SafeCount $existingAccountCapHosts) -eq 0) {
            $issues.Add("Account-level Capability Host is not configured (empty).")
        } else {
            $validAccCh = ConvertTo-CleanArray ($existingAccountCapHosts | Where-Object { Test-CleanBasicCapabilityHost $_ })
            if ((Get-SafeCount $validAccCh) -eq 0) {
                $issues.Add("Account-level Capability Host is either not Succeeded or specifies BYO CosmosDB/Storage/Foundry IQ connections.")
            }
        }

        $projListResp = Invoke-AzJson rest --method get --url "https://management.azure.com$accountResourceId/projects?api-version=2025-04-01-preview" -AllowFailure
        if ($projListResp -and $projListResp.PSObject.Properties['value'] -and $projListResp.value) {
            $existingProjects = ConvertTo-CleanArray $projListResp.value
        }
        foreach ($prj in $existingProjects) {
            $prjCapHosts = ConvertTo-CleanArray (Get-CapabilityHostsAtScope ([string]$prj.id))
            foreach ($pch in $prjCapHosts) {
                if (-not (Test-CleanBasicCapabilityHost $pch)) {
                    $issues.Add("Project '$($prj.name)' Capability Host '$($pch.name)' is not Succeeded or specifies BYO connections.")
                }
            }
        }
    }

    if ((Get-SafeCount $issues) -eq 0 -and (-not $ForceRecreate)) {
        Write-Host "`n[OK] '$FoundryAccountName' already has valid VNet Injection ('$AgentSubnetName') and clean Capability Host (no Cosmos DB / Storage / Foundry IQ)." -ForegroundColor Green
        Write-Host "     No deletion or recreation is required. (Pass -ForceRecreate to force recreation.)"
        return
    }

    Write-Host "    Audit findings on '$FoundryAccountName':" -ForegroundColor Yellow
    if ((Get-SafeCount $issues) -eq 0 -and $ForceRecreate) {
        Write-Host "      - -ForceRecreate specified by caller." -ForegroundColor Yellow
    }
    foreach ($item in $issues) {
        Write-Host "      - $item" -ForegroundColor Yellow
    }

    if ($CheckOnly) {
        Write-Host "`n[CheckOnly] Recreate IS required for '$FoundryAccountName'. Re-run without -CheckOnly to execute." -ForegroundColor Yellow
        exit 2
    }

    Write-Step "Validating VNet '$VnetName' ($VnetResourceGroup) before making any destructive change"
    $vnetObj = Invoke-AzJson network vnet show -g $VnetResourceGroup -n $VnetName
    if (-not $vnetObj) {
        throw "Virtual Network '$VnetName' not found in '$VnetResourceGroup'."
    }
    $peSubObj = @($vnetObj.subnets | Where-Object { $_.name -ieq $PrivateEndpointSubnetName }) | Select-Object -First 1
    if (-not $peSubObj) {
        throw "Private Endpoint subnet '$PrivateEndpointSubnetName' not found in '$VnetName'."
    }

    $existingAgentSubnet = @($vnetObj.subnets | Where-Object { $_.name -ieq $AgentSubnetName }) | Select-Object -First 1
    $plannedSubnetCidr = ''
    if ($existingAgentSubnet) {
        $existingPfx = if ($existingAgentSubnet.addressPrefix) { [string]$existingAgentSubnet.addressPrefix } else { [string]$existingAgentSubnet.addressPrefixes[0] }
        if ($existingPfx -match '/(\d+)$' -and ([int]$Matches[1] -gt 27)) {
            throw "Existing subnet '$AgentSubnetName' ($existingPfx) is smaller than /27. Foundry VNet Injection requires at least /27 (32 addresses)."
        }
        $plannedSubnetCidr = $existingPfx
        Write-Host "    Existing subnet '$AgentSubnetName' found ($plannedSubnetCidr)."
    } else {
        $plannedSubnetCidr = if ($AgentSubnetPrefix) { $AgentSubnetPrefix.Trim() } else { Find-SmallestFree27Cidr $vnetObj }
        if (-not $plannedSubnetCidr) {
            throw "Could not find a free /27 block inside '$VnetName' ($($vnetObj.addressSpace.addressPrefixes -join ', ')). Specify -AgentSubnetPrefix explicitly."
        }
        if ($plannedSubnetCidr -match '/(\d+)$' -and ([int]$Matches[1] -gt 27)) {
            throw "Specified -AgentSubnetPrefix '$plannedSubnetCidr' is smaller than /27. Minimum supported size is /27."
        }
        Write-Host "    Planned new minimum-size (/27) Foundry VNet Injection subnet: $AgentSubnetName ($plannedSubnetCidr)"
    }

    # Snapshot existing configuration before teardown
    $aiRgObj = Invoke-AzJson group show -n $FoundryResourceGroup
    if (-not $aiRgObj) {
        throw "Resource Group '$FoundryResourceGroup' does not exist."
    }
    if (-not $PSBoundParameters.ContainsKey('Location') -and $aiRgObj.location) {
        $Location = [string]$aiRgObj.location
    }

    $accountTags = @{}
    if ($aiRgObj.PSObject.Properties['tags'] -and $aiRgObj.tags) {
        foreach ($tp in $aiRgObj.tags.PSObject.Properties) {
            if (-not $tp.Name.StartsWith('hidden-', [System.StringComparison]::OrdinalIgnoreCase)) {
                $accountTags[$tp.Name] = [string]$tp.Value
            }
        }
    }
    $disableLocalAuth = $false
    if ($existingAccount) {
        if ($existingAccount.PSObject.Properties['location'] -and $existingAccount.location) {
            $Location = [string]$existingAccount.location
        }
        if ($existingAccount.PSObject.Properties['tags'] -and $existingAccount.tags) {
            foreach ($tp in $existingAccount.tags.PSObject.Properties) {
                if (-not $tp.Name.StartsWith('hidden-', [System.StringComparison]::OrdinalIgnoreCase)) {
                    $accountTags[$tp.Name] = [string]$tp.Value
                }
            }
        }
        if ($existingAccount.properties.PSObject.Properties['disableLocalAuth'] -and $null -ne $existingAccount.properties.disableLocalAuth) {
            $disableLocalAuth = [bool]$existingAccount.properties.disableLocalAuth
        }
        $existingDeployments = ConvertTo-CleanArray (Invoke-AzJson cognitiveservices account deployment list -g $FoundryResourceGroup -n $FoundryAccountName -AllowFailure)
        $existingRoleAssignments = ConvertTo-CleanArray (Invoke-AzJson role assignment list --scope $accountResourceId -AllowFailure)

        $allSubPes = ConvertTo-CleanArray (Invoke-AzJson network private-endpoint list -AllowFailure)
        $existingPes = ConvertTo-CleanArray (
            $allSubPes | Where-Object {
                $matchedConn = $false
                foreach ($c in (ConvertTo-CleanArray $_.privateLinkServiceConnections)) {
                    if ($c.privateLinkServiceId -and ([string]$c.privateLinkServiceId -ieq $accountResourceId)) {
                        $matchedConn = $true
                    }
                }
                $matchedConn
            }
        )
        if ((Get-SafeCount $existingPes) -ge 1 -and (-not $PSBoundParameters.ContainsKey('PrivateEndpointName'))) {
            $PrivateEndpointName = [string]$existingPes[0].name
        }
    }
    if ($accountTags.ContainsKey('Name')) {
        $accountTags['Name'] = $FoundryAccountName
    }

    if (-not $BackupDirectory) {
        $BackupDirectory = Join-Path ([System.IO.Path]::GetTempPath()) 'azbrief-foundry-backups'
    }
    New-Item -ItemType Directory -Path $BackupDirectory -Force | Out-Null
    $backupPath = Join-Path $BackupDirectory ("$FoundryAccountName-snapshot-" + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.json')
    $snapshotObj = @{
        capturedAtUtc   = (Get-Date).ToUniversalTime().ToString('o')
        subscriptionId  = $SubscriptionId
        resourceGroup   = $FoundryResourceGroup
        accountName     = $FoundryAccountName
        location        = $Location
        tags            = $accountTags
        disableLocalAuth = $disableLocalAuth
        deployments     = $existingDeployments
        projects        = $existingProjects
        privateEndpoints = $existingPes
        roleAssignments = $existingRoleAssignments
    }
    [System.IO.File]::WriteAllText($backupPath, ($snapshotObj | ConvertTo-Json -Depth 12), (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "    Saved pre-recreate metadata snapshot to: $backupPath"

    $isInteractive = [Environment]::UserInteractive -and (-not $env:CI) -and (-not $env:GITHUB_ACTIONS)
    if ($existingAccount -and (-not $Yes) -and (-not $WhatIfPreference) -and $isInteractive) {
        Write-Host ""
        Write-Host "[WARNING] '$FoundryAccountName' (including its child projects/agents) will be DELETED, PURGED, and RECREATED with:" -ForegroundColor Yellow
        Write-Host "          - Same name:      $FoundryAccountName ($FoundryResourceGroup)" -ForegroundColor Yellow
        Write-Host "          - VNet Injection: $VnetName / $AgentSubnetName ($plannedSubnetCidr, Microsoft.App/environments)" -ForegroundColor Yellow
        Write-Host "          - CapabilityHost: capabilityHostKind='Agents' ONLY (zero CosmosDB / Storage / Foundry IQ)" -ForegroundColor Yellow
        Write-Host "          - Deployments to restore automatically: $(Get-SafeCount $existingDeployments)" -ForegroundColor Yellow
        $confirm = (Read-Host "Type 'RECREATE' to proceed").Trim()
        if ($confirm -cne 'RECREATE') {
            Write-Host "Aborted by user." -ForegroundColor Yellow
            return
        }
    }

    if (-not $PSCmdlet.ShouldProcess($accountResourceId, "Delete, purge, and recreate Foundry '$FoundryAccountName' with VNet Injection ($AgentSubnetName $plannedSubnetCidr) and clean Capability Host")) {
        return
    }

    # -------------------------------------------------------------------------
    # STEP 1: Ordered Teardown & Soft-Delete Purge (when existing account exists)
    # -------------------------------------------------------------------------
    if ($existingAccount) {
        Write-Step "Step 1/6: Deleting child Capability Hosts, Projects, Private Endpoints, and purging '$FoundryAccountName'"

        foreach ($prj in $existingProjects) {
            $prjName = ([string]$prj.name -split '/')[-1]
            $prjId = "$accountResourceId/projects/$prjName"
            $prjCapHosts = @(Get-CapabilityHostsAtScope $prjId)
            foreach ($pch in $prjCapHosts) {
                $pchName = ([string]$pch.name -split '/')[-1]
                Write-Host "    Deleting project Capability Host '$prjName/$pchName'..."
                Remove-CapabilityHostAndWait "$prjId/capabilityHosts/$pchName"
            }
        }

        foreach ($ach in @(Get-CapabilityHostsAtScope $accountResourceId)) {
            $achName = ([string]$ach.name -split '/')[-1]
            Write-Host "    Deleting account Capability Host '$achName'..."
            Remove-CapabilityHostAndWait "$accountResourceId/capabilityHosts/$achName"
        }

        foreach ($prj in $existingProjects) {
            $prjName = ([string]$prj.name -split '/')[-1]
            $prjId = "$accountResourceId/projects/$prjName"
            Write-Host "    Deleting project '$prjName'..."
            $null = Invoke-AzRaw rest --method delete --url "https://management.azure.com$prjId`?api-version=2025-04-01-preview" -AllowFailure
            for ($w = 1; $w -le 36; $w++) {
                $chkPrj = Invoke-AzJson rest --method get --url "https://management.azure.com$prjId`?api-version=2025-04-01-preview" -AllowFailure
                if (-not $chkPrj) { break }
                Start-Sleep -Seconds 5
            }
        }

        foreach ($pe in $existingPes) {
            Write-Host "    Deleting existing Private Endpoint '$($pe.name)' ($($pe.resourceGroup))..."
            Invoke-AzRaw network private-endpoint delete -g ([string]$pe.resourceGroup) -n ([string]$pe.name) -AllowFailure | Out-Null
        }

        Write-Host "    Deleting Foundry account '$FoundryAccountName'..."
        Invoke-AzRaw cognitiveservices account delete -g $FoundryResourceGroup -n $FoundryAccountName | Out-Null
        for ($w = 1; $w -le 36; $w++) {
            $chkAcc = Invoke-AzJson rest --method get --url "https://management.azure.com$accountResourceId`?api-version=2025-04-01-preview" -AllowFailure
            if (-not $chkAcc) { break }
            Start-Sleep -Seconds 5
        }
    }

    # Always check & purge soft-deleted account with the same name so customSubDomainName never collides
    $deletedAccUrl = "https://management.azure.com/subscriptions/$SubscriptionId/providers/Microsoft.CognitiveServices/locations/$Location/resourceGroups/$FoundryResourceGroup/deletedAccounts/$FoundryAccountName`?api-version=2024-10-01"
    $softDeleted = Invoke-AzJson rest --method get --url $deletedAccUrl -AllowFailure
    if ($softDeleted) {
        Write-Host "    Purging soft-deleted account '$FoundryAccountName' in '$Location'..."
        $purgedOk = $false
        $purgeOut = Invoke-AzRaw cognitiveservices account purge -l $Location -g $FoundryResourceGroup -n $FoundryAccountName -AllowFailure
        if ($null -ne $purgeOut) { $purgedOk = $true }
        if (-not $purgedOk) {
            Invoke-AzRaw rest --method delete --url $deletedAccUrl | Out-Null
        }
        for ($pw = 1; $pw -le 36; $pw++) {
            $stillSoft = Invoke-AzJson rest --method get --url $deletedAccUrl -AllowFailure
            if (-not $stillSoft) { break }
            Start-Sleep -Seconds 5
        }
        Write-Host "    Soft-deleted account '$FoundryAccountName' purged."
    }

    # -------------------------------------------------------------------------
    # STEP 2: Ensure Microsoft.App RP & Minimum-Size (/27) Delegated Agent Subnet
    # -------------------------------------------------------------------------
    Write-Step "Step 2/6: Preparing /27 VNet Injection subnet '$AgentSubnetName' in '$VnetName'"
    $msAppState = Invoke-AzRaw provider show --namespace Microsoft.App --query registrationState -o tsv -AllowFailure
    if ($msAppState -and ($msAppState -notmatch '^(?i)Registered$')) {
        Write-Host "    Registering 'Microsoft.App' resource provider (current state=$msAppState)..."
        $null = Invoke-AzRaw provider register --namespace Microsoft.App -AllowFailure
    }

    $vnetObj = Invoke-AzJson network vnet show -g $VnetResourceGroup -n $VnetName
    $agentSubObj = @($vnetObj.subnets | Where-Object { $_.name -ieq $AgentSubnetName }) | Select-Object -First 1
    if ($agentSubObj) {
        # Wait if any stale legionservicelink from teardown is still releasing
        foreach ($lw in 1..36) {
            $freshSub = Invoke-AzJson network vnet subnet show -g $VnetResourceGroup --vnet-name $VnetName -n $AgentSubnetName
            $sals = ConvertTo-CleanArray $freshSub.serviceAssociationLinks
            if ((Get-SafeCount $sals) -eq 0) { break }
            Write-Host "    Waiting for previous subnet serviceAssociationLink ($($sals[0].name)) to clear ($($lw * 10)s)..."
            Start-Sleep -Seconds 10
        }
        $hasAppDel = (Get-SafeCount (ConvertTo-CleanArray ($agentSubObj.delegations | Where-Object { $_ -and $_.serviceName -ieq 'Microsoft.App/environments' }))) -gt 0
        if (-not $hasAppDel) {
            Write-Host "    Updating subnet '$AgentSubnetName' with delegation 'Microsoft.App/environments'..."
            Invoke-AzRaw network vnet subnet update -g $VnetResourceGroup --vnet-name $VnetName -n $AgentSubnetName --delegations 'Microsoft.App/environments' | Out-Null
        }
        $agentSubnetId = [string]$agentSubObj.id
    } else {
        $siblingDelegated = @(
            $vnetObj.subnets | Where-Object {
                $_.name -notmatch '(?i)pe$' -and ($_.networkSecurityGroup -or $_.routeTable)
            }
        ) | Select-Object -First 1

        $subCreateArgs = @(
            'network', 'vnet', 'subnet', 'create',
            '-g', $VnetResourceGroup,
            '--vnet-name', $VnetName,
            '-n', $AgentSubnetName,
            '--address-prefixes', $plannedSubnetCidr,
            '--delegations', 'Microsoft.App/environments'
        )
        if ((-not $SkipSubnetNsgInheritance) -and $siblingDelegated -and $siblingDelegated.networkSecurityGroup -and $siblingDelegated.networkSecurityGroup.id) {
            $subCreateArgs += @('--network-security-group', [string]$siblingDelegated.networkSecurityGroup.id)
        }
        if ((-not $SkipSubnetRouteTableInheritance) -and $siblingDelegated -and $siblingDelegated.routeTable -and $siblingDelegated.routeTable.id) {
            $subCreateArgs += @('--route-table', [string]$siblingDelegated.routeTable.id)
        }

        Write-Host "    Creating subnet '$AgentSubnetName' ($plannedSubnetCidr, delegated to Microsoft.App/environments)..."
        $createdSub = Invoke-AzJson @subCreateArgs -AllowFailure
        if (-not $createdSub) {
            # Fallback without route-table if a custom UDR conflicts with Microsoft.App/environments
            $fallbackArgs = @(
                'network', 'vnet', 'subnet', 'create',
                '-g', $VnetResourceGroup,
                '--vnet-name', $VnetName,
                '-n', $AgentSubnetName,
                '--address-prefixes', $plannedSubnetCidr,
                '--delegations', 'Microsoft.App/environments'
            )
            if ((-not $SkipSubnetNsgInheritance) -and $siblingDelegated -and $siblingDelegated.networkSecurityGroup -and $siblingDelegated.networkSecurityGroup.id) {
                $fallbackArgs += @('--network-security-group', [string]$siblingDelegated.networkSecurityGroup.id)
            }
            $createdSub = Invoke-AzJson @fallbackArgs
        }
        $agentSubnetId = [string]$createdSub.id
    }
    Write-Host "    Agent VNet Injection Subnet ID: $agentSubnetId"

    # -------------------------------------------------------------------------
    # STEP 3: Recreate Foundry Account with Same Name & VNet Injection
    # -------------------------------------------------------------------------
    Write-Step "Step 3/6: Creating Foundry account '$FoundryAccountName' with VNet Injection and PublicNetworkAccess=Disabled"
    $accPayload = @{
        name     = $FoundryAccountName
        location = $Location
        tags     = $accountTags
        sku      = @{ name = 'S0' }
        kind     = 'AIServices'
        identity = @{ type = 'SystemAssigned' }
        properties = @{
            allowProjectManagement = $true
            customSubDomainName    = $FoundryAccountName
            publicNetworkAccess    = 'Disabled'
            networkAcls            = @{
                defaultAction       = 'Deny'
                virtualNetworkRules = @()
                ipRules             = @()
                bypass              = 'AzureServices'
            }
            networkInjections      = @(
                @{
                    scenario                   = 'agent'
                    subnetArmId                = $agentSubnetId
                    useMicrosoftManagedNetwork = $false
                }
            )
            disableLocalAuth       = $disableLocalAuth
        }
    }
    $accBodyFile = New-TempJsonFile $accPayload
    $putAccOk = Invoke-AzRaw rest --method put --url "https://management.azure.com$accountResourceId`?api-version=2025-04-01-preview" --body "@$accBodyFile" -AllowFailure
    if ($null -eq $putAccOk -and (-not $disableLocalAuth)) {
        Write-Host "    Retrying Foundry account creation with disableLocalAuth=true (Azure Policy compliance)..."
        $accPayload.properties.disableLocalAuth = $true
        $accBodyFile = New-TempJsonFile $accPayload
        Invoke-AzRaw rest --method put --url "https://management.azure.com$accountResourceId`?api-version=2025-04-01-preview" --body "@$accBodyFile" | Out-Null
    } elseif ($null -eq $putAccOk) {
        Invoke-AzRaw rest --method put --url "https://management.azure.com$accountResourceId`?api-version=2025-04-01-preview" --body "@$accBodyFile" | Out-Null
    }

    for ($aw = 1; $aw -le 60; $aw++) {
        $curAcc = Invoke-AzJson rest --method get --url "https://management.azure.com$accountResourceId`?api-version=2025-04-01-preview" -AllowFailure
        $accState = if ($curAcc -and $curAcc.properties) { [string]$curAcc.properties.provisioningState } else { 'Creating' }
        if ($accState -ieq 'Succeeded') { break }
        if ($accState -in @('Failed', 'Canceled')) {
            throw "Foundry account '$FoundryAccountName' provisioning failed (state=$accState)."
        }
        Start-Sleep -Seconds 10
    }
    Write-Host "    Foundry account '$FoundryAccountName' provisioningState = Succeeded."

    # -------------------------------------------------------------------------
    # STEP 4: Recreate Private Endpoint + Private DNS Zone Group
    # -------------------------------------------------------------------------
    Write-Step "Step 4/6: Creating Private Endpoint '$PrivateEndpointName' and linking Private DNS Zones"
    $peTargetRg = if ((Get-SafeCount $existingPes) -ge 1 -and $existingPes[0].resourceGroup) { [string]$existingPes[0].resourceGroup } else { $FoundryResourceGroup }
    $peTags = @{}
    foreach ($k in $accountTags.Keys) { $peTags[$k] = $accountTags[$k] }
    if ($peTags.ContainsKey('Name')) { $peTags['Name'] = $PrivateEndpointName }

    $peResourceId = "/subscriptions/$SubscriptionId/resourceGroups/$peTargetRg/providers/Microsoft.Network/privateEndpoints/$PrivateEndpointName"
    $peBodyFile = New-TempJsonFile @{
        location   = $Location
        tags       = $peTags
        properties = @{
            subnet = @{ id = $peSubnetId }
            privateLinkServiceConnections = @(
                @{
                    name       = "$PrivateEndpointName-conn"
                    properties = @{
                        privateLinkServiceId = $accountResourceId
                        groupIds             = @('account')
                    }
                }
            )
        }
    }
    Invoke-AzRaw rest --method put --url "https://management.azure.com$peResourceId`?api-version=2024-05-01" --body "@$peBodyFile" | Out-Null
    for ($pw = 1; $pw -le 36; $pw++) {
        $peCheck = Invoke-AzJson rest --method get --url "https://management.azure.com$peResourceId`?api-version=2024-05-01" -AllowFailure
        if ($peCheck -and $peCheck.properties -and $peCheck.properties.provisioningState -ieq 'Succeeded') { break }
        Start-Sleep -Seconds 5
    }

    $dnsConfigs = @()
    foreach ($zoneEntry in @(
        @{ cfg = 'aiserv'; zone = 'privatelink.services.ai.azure.com' },
        @{ cfg = 'openai'; zone = 'privatelink.openai.azure.com' },
        @{ cfg = 'cogserv'; zone = 'privatelink.cognitiveservices.azure.com' }
    )) {
        $zoneObj = Invoke-AzJson network private-dns zone show -g $VnetResourceGroup -n $zoneEntry.zone -AllowFailure
        if (-not $zoneObj) {
            $foundZones = ConvertTo-CleanArray ((Invoke-AzJson resource list --resource-type 'Microsoft.Network/privateDnsZones' -AllowFailure) | Where-Object { $_ -and $_.name -ieq $zoneEntry.zone })
            if ((Get-SafeCount $foundZones) -ge 1) { $zoneObj = $foundZones[0] }
        }
        if ($zoneObj -and $zoneObj.id) {
            $dnsConfigs += @{
                name       = $zoneEntry.cfg
                properties = @{ privateDnsZoneId = [string]$zoneObj.id }
            }
        }
    }
    if ((Get-SafeCount $dnsConfigs) -gt 0) {
        $dnsGroupFile = New-TempJsonFile @{
            properties = @{
                privateDnsZoneConfigs = $dnsConfigs
            }
        }
        Invoke-AzRaw rest --method put --url "https://management.azure.com$peResourceId/privateDnsZoneGroups/default?api-version=2024-05-01" --body "@$dnsGroupFile" | Out-Null
        Write-Host "    Linked Private Endpoint '$PrivateEndpointName' to $(Get-SafeCount $dnsConfigs) Private DNS Zones."
    }

    # -------------------------------------------------------------------------
    # STEP 5: Restore Snapshotted Model Deployments
    # -------------------------------------------------------------------------
    Write-Step "Step 5/6: Restoring model deployments on '$FoundryAccountName'"
    if ((Get-SafeCount $existingDeployments) -eq 0) {
        Write-Host "    No prior model deployments were present on snapshot (deploy models in Foundry Portal or CLI as needed)."
    } else {
        foreach ($dep in $existingDeployments) {
            $depName = [string]$dep.name
            $depPayload = @{
                sku        = @{
                    name     = [string]$dep.sku.name
                    capacity = [int]$dep.sku.capacity
                }
                properties = @{
                    model = @{
                        format  = [string]$dep.properties.model.format
                        name    = [string]$dep.properties.model.name
                        version = [string]$dep.properties.model.version
                    }
                }
            }
            if ($dep.properties.PSObject.Properties['raiPolicyName'] -and $dep.properties.raiPolicyName) {
                $depPayload.properties['raiPolicyName'] = [string]$dep.properties.raiPolicyName
            }
            if ($dep.properties.PSObject.Properties['versionUpgradeOption'] -and $dep.properties.versionUpgradeOption) {
                $depPayload.properties['versionUpgradeOption'] = [string]$dep.properties.versionUpgradeOption
            }
            $depFile = New-TempJsonFile $depPayload
            Write-Host "    Restoring model deployment '$depName' ($($dep.properties.model.name) $($dep.properties.model.version), $($dep.sku.name) cap=$($dep.sku.capacity))..."
            Invoke-AzRaw rest --method put --url "https://management.azure.com$accountResourceId/deployments/$depName`?api-version=2025-04-01-preview" --body "@$depFile" | Out-Null
            for ($dw = 1; $dw -le 36; $dw++) {
                $dChk = Invoke-AzJson rest --method get --url "https://management.azure.com$accountResourceId/deployments/$depName`?api-version=2025-04-01-preview" -AllowFailure
                if ($dChk -and $dChk.properties -and $dChk.properties.provisioningState -ieq 'Succeeded') { break }
                Start-Sleep -Seconds 5
            }
        }
    }

    # -------------------------------------------------------------------------
    # STEP 6: Provision Clean Capability Hosts (NO CosmosDB / Storage / Foundry IQ) & Projects
    # -------------------------------------------------------------------------
    Write-Step "Step 6/6: Provisioning clean Capability Hosts (capabilityHostKind='Agents' only) and Foundry Projects"
    Put-CleanCapabilityHostAndWait -ParentResourceId $accountResourceId -CapHostName $AccountCapabilityHostName -ScopeLabel 'Account'

    $projectsToEnsure = New-Object 'System.Collections.Generic.List[hashtable]'
    $seenProjNames = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    foreach ($p in $existingProjects) {
        $pn = ([string]$p.name -split '/')[-1]
        if ($seenProjNames.Add($pn)) {
            $projectsToEnsure.Add(@{
                name        = $pn
                displayName = if ($p.properties -and $p.properties.displayName) { [string]$p.properties.displayName } else { $pn }
                description = if ($p.properties -and $p.properties.description) { [string]$p.properties.description } else { "Foundry project $pn" }
            })
        }
    }
    if ($DefaultProjectName -and $seenProjNames.Add($DefaultProjectName)) {
        $projectsToEnsure.Add(@{
            name        = $DefaultProjectName
            displayName = $DefaultProjectName
            description = 'Shared CloudWiz MSP Foundry project'
        })
    }
    if ($AzBriefProjectName -and $seenProjNames.Add($AzBriefProjectName)) {
        $projectsToEnsure.Add(@{
            name        = $AzBriefProjectName
            displayName = 'AzBrief Enterprise'
            description = 'Azure Update Intelligence Agent project on KT shared Foundry'
        })
    }

    foreach ($projSpec in $projectsToEnsure) {
        $pName = [string]$projSpec.name
        $pTags = @{}
        foreach ($k in $accountTags.Keys) { $pTags[$k] = $accountTags[$k] }
        if ($pTags.ContainsKey('Name')) { $pTags['Name'] = $pName }
        if ($pName -ieq $AzBriefProjectName) { $pTags['Application'] = 'azbrief' }

        $pBodyFile = New-TempJsonFile @{
            kind       = 'AIServices'
            location   = $Location
            tags       = $pTags
            identity   = @{ type = 'SystemAssigned' }
            properties = @{
                displayName = [string]$projSpec.displayName
                description = [string]$projSpec.description
            }
        }
        $pResourceId = "$accountResourceId/projects/$pName"
        Write-Host "    Creating Foundry project '$pName'..."
        Invoke-AzRaw rest --method put --url "https://management.azure.com$pResourceId`?api-version=2025-04-01-preview" --body "@$pBodyFile" | Out-Null
        for ($pw = 1; $pw -le 36; $pw++) {
            $pChk = Invoke-AzJson rest --method get --url "https://management.azure.com$pResourceId`?api-version=2025-04-01-preview" -AllowFailure
            if ($pChk -and $pChk.properties -and $pChk.properties.provisioningState -ieq 'Succeeded') { break }
            Start-Sleep -Seconds 5
        }

        $existingProjCh = ConvertTo-CleanArray (Get-CapabilityHostsAtScope $pResourceId)
        if ((Get-SafeCount $existingProjCh) -eq 0) {
            Put-CleanCapabilityHostAndWait -ParentResourceId $pResourceId -CapHostName $ProjectCapabilityHostName -ScopeLabel "Project '$pName'" -OptionalProjectScope
        } else {
            Write-Host "    Project '$pName' already has platform Capability Host '$($existingProjCh[0].name)'."
        }
    }

    Write-Host "`nFoundry recreation & VNet Injection setup completed successfully." -ForegroundColor Green
    Write-Host "  Foundry Account:    $FoundryAccountName ($FoundryResourceGroup)"
    Write-Host "  Public Access:      Disabled (Private Endpoint '$PrivateEndpointName')"
    Write-Host "  VNet Injection:     $VnetName / $AgentSubnetName ($plannedSubnetCidr, Microsoft.App/environments)"
    Write-Host "  Capability Host:    capabilityHostKind='Agents' (CosmosDB=none, Storage=none, FoundryIQ=none)"
    Write-Host "  AzBrief Endpoint:   https://$FoundryAccountName.services.ai.azure.com/api/projects/$AzBriefProjectName"
    Write-Host "  Snapshot Backup:    $backupPath"

    Write-Host "`n[Next Step for KT RBAC Administrator & Agent Deployment]" -ForegroundColor Yellow
    Write-Host "  1. Re-grant 'Azure AI User' (53ca6127-db72-4b80-b1b0-d745d6d5456d) on recreated '$FoundryAccountName' to:"
    Write-Host "     - App Service UAMI 'umi-az01-stg-cloudwiz-msp-azbrief-01'"
    Write-Host "     - The operator / deployer account running deploy_kt_foundry.ps1"
    if ((Get-SafeCount $existingRoleAssignments) -gt 0) {
        Write-Host "     - Previously recorded principals on '$FoundryAccountName' before recreation:"
        foreach ($ra in $existingRoleAssignments) {
            Write-Host "       * principalId=$($ra.principalId) ($($ra.principalType)) -> role=$($ra.roleDefinitionName)"
        }
    }
    Write-Host "  2. From a Private-Link-connected Jumpbox/VDI, deploy AzBrief's 5 Prompt Agents + Hosted Agent:"
    Write-Host "     pwsh .\scripts\deploy_kt_foundry.ps1"
    Write-Host "  3. Grant 'Azure AI User' (on '$FoundryAccountName') + 'Reader' (on target subscriptions) to the printed Hosted Agent principalId."
} finally {
    foreach ($tf in $tempFiles) {
        Remove-Item -LiteralPath $tf -Force -ErrorAction SilentlyContinue
    }
}
