<#
.SYNOPSIS
    End-to-end KT Microsoft Foundry setup: audits (and if needed deletes, purges, and recreates)
    'aif-az01-stg-cloudwiz-msp-01' with /27 VNet Injection + clean Capability Host (zero BYO resources),
    creates the AzBrief project, and deploys all 5 Specialist Prompt Agents + the Hosted Agent.

.DESCRIPTION
    Designed for KT CloudWiz MSP dev/test environment (sub-az01-og084902-stg-cloudwiz / 85917d52-02ad-493b-a2f7-d6180b0750aa)
    using Contributor-compatible ARM operations (zero Role Assignment writes) + Foundry Agent deployment:

      1. Checks whether 'aif-az01-stg-cloudwiz-msp-01' already has:
         - allowProjectManagement = true
         - VNet Injection (scenario='agent', useMicrosoftManagedNetwork=false) bound to
           'vnet-az01-og084902-cloudwiz-msp-01/subnets/sbn-az01-og084902-cloudwiz-msp-foundry-01'
         - Account & Project Capability Host (capabilityHostKind='Agents', provisioningState='Succeeded')
           with ZERO BYO connections (no Cosmos DB, no Storage Account, no Foundry IQ / AI Search).
      2. If misconfigured (or -ForceRecreate is set):
         - Snapshots existing tags, model deployments, projects, Private Endpoint wiring, and RBAC assignees.
         - Deletes child Project capabilityHosts -> Account capabilityHosts -> Projects -> Private Endpoints ->
           Foundry account, then PURGES the soft-deleted Foundry account so the exact same resource name and
           customSubDomainName ('aif-az01-stg-cloudwiz-msp-01') can be reused immediately.
         - Ensures 'sbn-az01-og084902-cloudwiz-msp-foundry-01' exists in 'vnet-az01-og084902-cloudwiz-msp-01'
           with the smallest supported size (/27 = 32 addresses) and delegation 'Microsoft.App/environments'.
         - Recreates 'aif-az01-stg-cloudwiz-msp-01' (publicNetworkAccess='Disabled', VNet Injection enabled),
           recreates 'pe-account-aif-az01-stg-cloudwiz-msp-01' + Private DNS Zone Group, restores model deployments,
           and provisions clean Capability Hosts ({ capabilityHostKind: 'Agents' } ONLY) + projects
           ('proj-az01-stg-cloudwiz-msp-01' and 'proj-az01-stg-cloudwiz-msp-azbrief-01').
      3. If already compliant on re-run, skips destructive account recreation and ensures 'proj-az01-stg-cloudwiz-msp-azbrief-01'
         and clean Capability Host exist.
      4. Ensures a chat/responses model deployment exists (restored or default 'gpt-4.1'), provisions and verifies
         all 5 Specialist Prompt Agents, seeds '.azure/<AzdEnvironment>/.env', and deploys 'azbrief-analysis-hosted'
         (codeConfiguration: remote_build, zero ACR/Docker) unless -InfraOnly is passed.

.EXAMPLE
    # Audit only (read-only check, no changes)
    .\scripts\recreate_kt_foundry.ps1 -CheckOnly

.EXAMPLE
    # End-to-end: recreate Foundry (if needed) + Project + Capability Host + 5 Prompt Agents + Hosted Agent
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
    [string]$HostedAgentName = 'azbrief-analysis-hosted',
    [string]$ModelDeployment = '',
    [string]$DefaultModelName = 'gpt-4.1',
    [string]$DefaultModelVersion = '2025-04-14',
    [string]$DefaultModelFormat = 'OpenAI',
    [string]$DefaultModelSku = 'GlobalStandard',
    [int]$DefaultModelCapacity = 50,
    [ValidateSet('managed_mcp', 'hosted')]
    [string]$CoordinatorLearnTransport = 'managed_mcp',
    [string[]]$AllowedIpCidrs = @('211.47.20.25', '211.47.20.26'),
    [bool]$AllowCurrentDeployerIp = $true,
    [string]$AzdEnvironment = 'kt-stg',
    [string[]]$TargetSubscriptionIds = @(),
    [string]$FromPackage = '',
    [string]$BackupDirectory = '',
    [switch]$SkipSubnetNsgInheritance,
    [switch]$SkipSubnetRouteTableInheritance,
    [switch]$InfraOnly,
    [switch]$RunSmokeTest,
    [string]$SmokeUpdateUrl = '',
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

function New-TempJsonFile([object]$Payload) {
    $path = [System.IO.Path]::GetTempFileName()
    $tempFiles.Add($path)
    $json = $Payload | ConvertTo-Json -Depth 12 -Compress
    [System.IO.File]::WriteAllText($path, $json, (New-Object System.Text.UTF8Encoding($false)))
    return $path
}

function Invoke-AzRaw {
    $allowFailure = $args -contains '-AllowFailure'
    $cleanArgs = @($args | Where-Object { $_ -ne '-AllowFailure' })
    $errFile = [System.IO.Path]::GetTempFileName()
    $prevPref = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $stdout = & az @cleanArgs 2>$errFile
        $code = $LASTEXITCODE
        $stderr = Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue
    } finally {
        $ErrorActionPreference = $prevPref
        Remove-Item -LiteralPath $errFile -Force -ErrorAction SilentlyContinue
    }
    if ($code -ne 0) {
        if ($allowFailure) { return $null }
        throw "az $($cleanArgs -join ' ') failed (exit $code):`n$stderr"
    }
    if ($null -eq $stdout) { return '' }
    return (($stdout -join "`n").Trim())
}

function Invoke-AzJson {
    $text = Invoke-AzRaw @args -o json
    if ([string]::IsNullOrWhiteSpace($text)) { return $null }
    return ($text | ConvertFrom-Json) | ForEach-Object { $_ }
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

function Test-PrivateIpAddress([string]$IpText) {
    $ipObj = $null
    if (-not [System.Net.IPAddress]::TryParse($IpText, [ref]$ipObj)) { return $false }
    $bytes = $ipObj.GetAddressBytes()
    if ($bytes.Length -ne 4) { return $false }
    if ($bytes[0] -eq 10) { return $true }
    if ($bytes[0] -eq 172 -and $bytes[1] -ge 16 -and $bytes[1] -le 31) { return $true }
    if ($bytes[0] -eq 192 -and $bytes[1] -eq 168) { return $true }
    return $false
}

function Resolve-FoundryHostIps([string]$HostName) {
    try {
        return (ConvertTo-CleanArray ([System.Net.Dns]::GetHostAddresses($HostName) | ForEach-Object { $_.IPAddressToString }))
    } catch {
        return @()
    }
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

function Clear-LocalDnsCache {
    if ($env:OS -eq 'Windows_NT') {
        $ipcfg = Get-Command ipconfig -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($ipcfg) { $null = & $ipcfg.Source /flushdns 2>$null }
    } else {
        $dsc = Get-Command dscacheutil -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($dsc) { $null = & $dsc.Source -flushcache 2>$null }
    }
}

function Normalize-CognitiveServicesIpRules([string]$RuleValue) {
    if ([string]::IsNullOrWhiteSpace($RuleValue)) { return @() }
    $trimmed = $RuleValue.Trim()
    if ($trimmed -eq '0.0.0.0/0' -or $trimmed -ieq 'Any') { return @() }
    if ($trimmed -match '^(\d{1,3}(?:\.\d{1,3}){3})/32$') {
        return @($Matches[1])
    }
    # Cognitive Services networkAcls.ipRules rejects /31 as well as /32; expand /31 into its 2 host IPv4s.
    if ($trimmed -match '^(\d{1,3}(?:\.\d{1,3}){3})/31$') {
        $b = Get-CidrBounds $trimmed
        return @((ConvertFrom-IPv4Int64 $b.Start), (ConvertFrom-IPv4Int64 $b.End))
    }
    return @($trimmed)
}

function Get-ConnectedPrivateEndpoints([object]$AcctObject, [string]$AcctResourceIdVal) {
    $results = New-Object 'System.Collections.Generic.List[object]'
    $seenIds = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    if ($AcctObject -and $AcctObject.properties -and $AcctObject.properties.PSObject.Properties['privateEndpointConnections'] -and $AcctObject.properties.privateEndpointConnections) {
        foreach ($pec in (ConvertTo-CleanArray $AcctObject.properties.privateEndpointConnections)) {
            $pecProps = if ($pec.PSObject.Properties['properties'] -and $pec.properties) { $pec.properties } else { $pec }
            $peId = if ($pecProps -and $pecProps.PSObject.Properties['privateEndpoint'] -and $pecProps.privateEndpoint -and $pecProps.privateEndpoint.PSObject.Properties['id']) { [string]$pecProps.privateEndpoint.id } else { '' }
            $st = if ($pecProps -and $pecProps.PSObject.Properties['privateLinkServiceConnectionState'] -and $pecProps.privateLinkServiceConnectionState -and $pecProps.privateLinkServiceConnectionState.PSObject.Properties['status']) { [string]$pecProps.privateLinkServiceConnectionState.status } else { '' }
            if ($peId -and $seenIds.Add($peId)) {
                $seg = $peId -split '/'
                $rgIdx = [Array]::FindIndex($seg, [Predicate[string]]{ param($s) $s -ieq 'resourceGroups' })
                $peRg = if ($rgIdx -ge 0 -and ($rgIdx + 1) -lt $seg.Count) { $seg[$rgIdx + 1] } else { '' }
                $peNm = $seg[-1]
                $results.Add([pscustomobject]@{ id = $peId; name = $peNm; resourceGroup = $peRg; status = $st })
            }
        }
    }

    $subPes = ConvertTo-CleanArray (Invoke-AzJson network private-endpoint list -AllowFailure)
    foreach ($pe in $subPes) {
        if (-not $pe) { continue }
        $connsRaw = if ($pe.PSObject.Properties['privateLinkServiceConnections'] -and $pe.privateLinkServiceConnections) {
            $pe.privateLinkServiceConnections
        } elseif ($pe.PSObject.Properties['properties'] -and $pe.properties -and $pe.properties.PSObject.Properties['privateLinkServiceConnections']) {
            $pe.properties.privateLinkServiceConnections
        } else { $null }
        foreach ($c in (ConvertTo-CleanArray $connsRaw)) {
            $cProps = if ($c.PSObject.Properties['properties'] -and $c.properties) { $c.properties } else { $c }
            $plsId = if ($cProps.PSObject.Properties['privateLinkServiceId']) { [string]$cProps.privateLinkServiceId } else { '' }
            if ($plsId -ieq $AcctResourceIdVal) {
                $st = if ($cProps.PSObject.Properties['privateLinkServiceConnectionState'] -and $cProps.privateLinkServiceConnectionState -and $cProps.privateLinkServiceConnectionState.PSObject.Properties['status']) {
                    [string]$cProps.privateLinkServiceConnectionState.status
                } else { 'Approved' }
                $peId = if ($pe.PSObject.Properties['id'] -and $pe.id) { [string]$pe.id } else { "$($pe.resourceGroup)/$($pe.name)" }
                if ($seenIds.Add($peId)) {
                    $results.Add([pscustomobject]@{
                        id            = $peId
                        name          = [string]$pe.name
                        resourceGroup = [string]$pe.resourceGroup
                        status        = $st
                    })
                }
            }
        }
    }

    return ,$results.ToArray()
}

function Ensure-PrivateDnsZoneLinkedToVnet {
    param(
        [string]$SubscriptionIdVal,
        [string]$ZoneName,
        [string]$PreferredZoneRg,
        [string]$FallbackZoneRg,
        [string]$TargetVnetId,
        [string]$TargetVnetName,
        [hashtable]$ZoneTags
    )
    $selectedZoneId = ''
    $selectedZoneRg = ''

    # 1. Inspect existing zones in PreferredZoneRg / FallbackZoneRg or already linked to TargetVnetId.
    #    Never pick an unrelated workload RG's Private DNS Zone linked only to another VNet.
    $prefZone = Invoke-AzJson network private-dns zone show -g $PreferredZoneRg -n $ZoneName -AllowFailure
    if ($prefZone -and $prefZone.id) {
        $selectedZoneId = [string]$prefZone.id
        $selectedZoneRg = $PreferredZoneRg
    } else {
        $candidates = ConvertTo-CleanArray ((Invoke-AzJson resource list --resource-type 'Microsoft.Network/privateDnsZones' -AllowFailure) | Where-Object { $_ -and $_.name -ieq $ZoneName })
        foreach ($cand in $candidates) {
            $candRg = [string]$cand.resourceGroup
            $linksResp = Invoke-AzJson rest --method get --url "https://management.azure.com$($cand.id)/virtualNetworkLinks?api-version=2020-06-01" -AllowFailure
            $links = if ($linksResp -and $linksResp.PSObject.Properties['value']) { ConvertTo-CleanArray $linksResp.value } else { @() }
            $alreadyLinkedToTarget = (Get-SafeCount (ConvertTo-CleanArray ($links | Where-Object {
                $_ -and $_.properties -and $_.properties.virtualNetwork -and ([string]$_.properties.virtualNetwork.id -ieq $TargetVnetId)
            }))) -gt 0
            if ($alreadyLinkedToTarget) {
                $selectedZoneId = [string]$cand.id
                $selectedZoneRg = $candRg
                break
            }
        }
        if (-not $selectedZoneId -and $FallbackZoneRg) {
            $fbZone = Invoke-AzJson network private-dns zone show -g $FallbackZoneRg -n $ZoneName -AllowFailure
            if ($fbZone -and $fbZone.id) {
                $selectedZoneId = [string]$fbZone.id
                $selectedZoneRg = $FallbackZoneRg
            }
        }
    }

    # 2. Create the Private DNS Zone if it does not exist yet in PreferredZoneRg / FallbackZoneRg.
    if (-not $selectedZoneId) {
        foreach ($createRg in @($PreferredZoneRg, $FallbackZoneRg)) {
            if (-not $createRg) { continue }
            $zTags = @{}
            foreach ($tk in $ZoneTags.Keys) { $zTags[$tk] = $ZoneTags[$tk] }
            if ($zTags.ContainsKey('Name')) { $zTags['Name'] = $ZoneName }
            $zBody = New-TempJsonFile @{
                location = 'global'
                tags     = $zTags
            }
            $newZoneId = "/subscriptions/$SubscriptionIdVal/resourceGroups/$createRg/providers/Microsoft.Network/privateDnsZones/$ZoneName"
            $putZ = Invoke-AzRaw rest --method put --url "https://management.azure.com$newZoneId`?api-version=2020-06-01" --body "@$zBody" -AllowFailure
            if ($null -ne $putZ) {
                $selectedZoneId = $newZoneId
                $selectedZoneRg = $createRg
                Write-Host "    Created Private DNS Zone '$ZoneName' in '$createRg'."
                break
            }
        }
    }

    if (-not $selectedZoneId) {
        Write-Warning "Could not locate or create Private DNS Zone '$ZoneName'."
        return ''
    }

    # 3. Explicitly verify & ensure virtualNetworkLinks -> TargetVnetId (vnet-az01-og084902-cloudwiz-msp-01).
    $linksCheck = Invoke-AzJson rest --method get --url "https://management.azure.com$selectedZoneId/virtualNetworkLinks?api-version=2020-06-01" -AllowFailure
    $curLinks = if ($linksCheck -and $linksCheck.PSObject.Properties['value']) { ConvertTo-CleanArray $linksCheck.value } else { @() }
    $matchedVnetLink = ConvertTo-CleanArray ($curLinks | Where-Object {
        $_ -and $_.properties -and $_.properties.virtualNetwork -and ([string]$_.properties.virtualNetwork.id -ieq $TargetVnetId)
    })

    if ((Get-SafeCount $matchedVnetLink) -gt 0 -and ([string]$matchedVnetLink[0].properties.provisioningState -ieq 'Succeeded')) {
        Write-Host "    Private DNS Zone '$ZoneName' ($selectedZoneRg) is linked to '$TargetVnetName' (link=$($matchedVnetLink[0].name))."
    } else {
        $linkName = "link-$TargetVnetName"
        if ($linkName.Length -gt 80) { $linkName = $linkName.Substring(0, 80) }
        $conflictingNamedLink = ConvertTo-CleanArray ($curLinks | Where-Object {
            $_ -and ([string]$_.name -ieq $linkName) -and (
                (-not $_.properties) -or
                (-not $_.properties.virtualNetwork) -or
                ([string]$_.properties.virtualNetwork.id -ine $TargetVnetId) -or
                ([string]$_.properties.provisioningState -ieq 'Failed')
            )
        })
        if ((Get-SafeCount $conflictingNamedLink) -gt 0) {
            $null = Invoke-AzRaw rest --method delete --url "https://management.azure.com$selectedZoneId/virtualNetworkLinks/$linkName`?api-version=2020-06-01" -AllowFailure
            for ($dlw = 1; $dlw -le 24; $dlw++) {
                $goneChk = Invoke-AzJson rest --method get --url "https://management.azure.com$selectedZoneId/virtualNetworkLinks/$linkName`?api-version=2020-06-01" -AllowFailure
                if (-not $goneChk) { break }
                Start-Sleep -Seconds 5
            }
        }
        $linkBody = New-TempJsonFile @{
            location   = 'global'
            properties = @{
                virtualNetwork      = @{ id = $TargetVnetId }
                registrationEnabled = $false
            }
        }
        Write-Host "    Linking Private DNS Zone '$ZoneName' ($selectedZoneRg) -> VNet '$TargetVnetName'..."
        $putLink = Invoke-AzRaw rest --method put --url "https://management.azure.com$selectedZoneId/virtualNetworkLinks/$linkName`?api-version=2020-06-01" --body "@$linkBody" -AllowFailure
        if ($null -eq $putLink) {
            Write-Warning "Could not create virtualNetworkLink '$linkName' on '$ZoneName' ($selectedZoneRg). Ensure Network Contributor on '$selectedZoneRg' and '$TargetVnetName'."
        } else {
            for ($lw = 1; $lw -le 24; $lw++) {
                $lChk = Invoke-AzJson rest --method get --url "https://management.azure.com$selectedZoneId/virtualNetworkLinks/$linkName`?api-version=2020-06-01" -AllowFailure
                if ($lChk -and $lChk.properties -and $lChk.properties.provisioningState -ieq 'Succeeded') { break }
                Start-Sleep -Seconds 5
            }
            Write-Host "    Linked '$ZoneName' -> '$TargetVnetName'."
        }
    }

    return $selectedZoneId
}

function Ensure-FoundryPrivateEndpointAndVnetDns {
    param(
        [string]$SubscriptionIdVal,
        [string]$LocationVal,
        [string]$AccountResourceId,
        [string]$PeResourceGroup,
        [string]$PeName,
        [string]$PeSubnetResourceId,
        [string]$VnetResourceGroupVal,
        [string]$FoundryResourceGroupVal,
        [string]$TargetVnetId,
        [string]$TargetVnetName,
        [hashtable]$BaseTags
    )
    $peResourceId = "/subscriptions/$SubscriptionIdVal/resourceGroups/$PeResourceGroup/providers/Microsoft.Network/privateEndpoints/$PeName"
    $existingPeObj = Invoke-AzJson rest --method get --url "https://management.azure.com$peResourceId`?api-version=2024-05-01" -AllowFailure

    $needsPeCreate = $true
    if ($existingPeObj -and $existingPeObj.properties -and $existingPeObj.properties.provisioningState -ieq 'Succeeded') {
        $conns = ConvertTo-CleanArray $existingPeObj.properties.privateLinkServiceConnections
        $okConn = ConvertTo-CleanArray ($conns | Where-Object {
            $_ -and $_.properties -and ([string]$_.properties.privateLinkServiceId -ieq $AccountResourceId) -and
            $_.properties.privateLinkServiceConnectionState -and ([string]$_.properties.privateLinkServiceConnectionState.status -ieq 'Approved')
        })
        if ((Get-SafeCount $okConn) -gt 0) {
            $needsPeCreate = $false
            Write-Host "    Private Endpoint '$PeName' ($PeResourceGroup) is Approved."
        }
    }

    if ($needsPeCreate) {
        $peTags = @{}
        foreach ($k in $BaseTags.Keys) { $peTags[$k] = $BaseTags[$k] }
        if ($peTags.ContainsKey('Name')) { $peTags['Name'] = $PeName }
        $peBodyFile = New-TempJsonFile @{
            location   = $LocationVal
            tags       = $peTags
            properties = @{
                subnet = @{ id = $PeSubnetResourceId }
                privateLinkServiceConnections = @(
                    @{
                        name       = "$PeName-conn"
                        properties = @{
                            privateLinkServiceId = $AccountResourceId
                            groupIds             = @('account')
                        }
                    }
                )
            }
        }
        Write-Host "    Creating/updating Private Endpoint '$PeName' in '$PeResourceGroup'..."
        Invoke-AzRaw rest --method put --url "https://management.azure.com$peResourceId`?api-version=2024-05-01" --body "@$peBodyFile" | Out-Null
        for ($pw = 1; $pw -le 36; $pw++) {
            $peCheck = Invoke-AzJson rest --method get --url "https://management.azure.com$peResourceId`?api-version=2024-05-01" -AllowFailure
            if ($peCheck -and $peCheck.properties -and $peCheck.properties.provisioningState -ieq 'Succeeded') { break }
            Start-Sleep -Seconds 5
        }
    }

    $dnsConfigs = @()
    foreach ($zoneEntry in @(
        @{ cfg = 'aiserv'; zone = 'privatelink.services.ai.azure.com' },
        @{ cfg = 'openai'; zone = 'privatelink.openai.azure.com' },
        @{ cfg = 'cogserv'; zone = 'privatelink.cognitiveservices.azure.com' }
    )) {
        $resolvedZoneId = Ensure-PrivateDnsZoneLinkedToVnet `
            -SubscriptionIdVal $SubscriptionIdVal `
            -ZoneName ([string]$zoneEntry.zone) `
            -PreferredZoneRg $VnetResourceGroupVal `
            -FallbackZoneRg $FoundryResourceGroupVal `
            -TargetVnetId $TargetVnetId `
            -TargetVnetName $TargetVnetName `
            -ZoneTags $BaseTags
        if ($resolvedZoneId) {
            $dnsConfigs += @{
                name       = [string]$zoneEntry.cfg
                properties = @{ privateDnsZoneId = $resolvedZoneId }
            }
        }
    }

    if ((Get-SafeCount $dnsConfigs) -gt 0) {
        $desiredZoneIds = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
        foreach ($dc in $dnsConfigs) {
            $null = $desiredZoneIds.Add([string]$dc.properties.privateDnsZoneId)
        }

        $existingGroupsResp = Invoke-AzJson rest --method get --url "https://management.azure.com$peResourceId/privateDnsZoneGroups?api-version=2024-05-01" -AllowFailure
        $existingGroups = if ($existingGroupsResp -and $existingGroupsResp.PSObject.Properties['value']) { ConvertTo-CleanArray $existingGroupsResp.value } else { @() }

        $alreadyMatchesAllZones = $false
        if ((Get-SafeCount $existingGroups) -eq 1 -and $existingGroups[0].properties -and ([string]$existingGroups[0].properties.provisioningState -ieq 'Succeeded')) {
            $curZoneIds = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
            foreach ($ecfg in (ConvertTo-CleanArray $existingGroups[0].properties.privateDnsZoneConfigs)) {
                if ($ecfg -and $ecfg.properties -and $ecfg.properties.privateDnsZoneId) {
                    $null = $curZoneIds.Add([string]$ecfg.properties.privateDnsZoneId)
                }
            }
            if ($curZoneIds.Count -eq $desiredZoneIds.Count -and $curZoneIds.SetEquals($desiredZoneIds)) {
                $alreadyMatchesAllZones = $true
            }
        }

        if ($alreadyMatchesAllZones) {
            Write-Host "    Private Endpoint '$PeName' DNS Zone Group already matches all $(Get-SafeCount $dnsConfigs) zone(s) linked to '$TargetVnetName'."
        } else {
            # Azure Networking forbids changing privateDnsZoneId in-place on an existing privateDnsZoneConfig
            # (UpdatingPrivateDnsZoneIdOnPrivateDnsZoneConfigNotAllowed). Delete all mismatched groups (including 'default')
            # and wait for async deletion + parent PE readiness before creating 'default'.
            if ((Get-SafeCount $existingGroups) -gt 0) {
                foreach ($eg in $existingGroups) {
                    $egName = ([string]$eg.name -split '/')[-1]
                    if (-not $egName) { continue }
                    Write-Host "    Removing mismatched Private DNS Zone Group '$egName' on '$PeName' before rebinding..."
                    $null = Invoke-AzRaw rest --method delete --url "https://management.azure.com$peResourceId/privateDnsZoneGroups/$egName`?api-version=2024-05-01" -AllowFailure
                }
                for ($dgw = 1; $dgw -le 36; $dgw++) {
                    $remResp = Invoke-AzJson rest --method get --url "https://management.azure.com$peResourceId/privateDnsZoneGroups?api-version=2024-05-01" -AllowFailure
                    $remList = if ($remResp -and $remResp.PSObject.Properties['value']) { ConvertTo-CleanArray $remResp.value } else { @() }
                    if ((Get-SafeCount $remList) -eq 0) { break }
                    Start-Sleep -Seconds 5
                }
                for ($pew = 1; $pew -le 36; $pew++) {
                    $peReady = Invoke-AzJson rest --method get --url "https://management.azure.com$peResourceId`?api-version=2024-05-01" -AllowFailure
                    if ($peReady -and $peReady.properties -and $peReady.properties.provisioningState -ieq 'Succeeded') { break }
                    Start-Sleep -Seconds 5
                }
            }

            $dnsGroupFile = New-TempJsonFile @{
                properties = @{
                    privateDnsZoneConfigs = $dnsConfigs
                }
            }
            $putGroupOk = $false
            for ($putTry = 1; $putTry -le 6; $putTry++) {
                $putRes = Invoke-AzRaw rest --method put --url "https://management.azure.com$peResourceId/privateDnsZoneGroups/default?api-version=2024-05-01" --body "@$dnsGroupFile" -AllowFailure
                if ($null -ne $putRes) {
                    $putGroupOk = $true
                    break
                }
                Start-Sleep -Seconds 5
            }
            if (-not $putGroupOk) {
                Invoke-AzRaw rest --method put --url "https://management.azure.com$peResourceId/privateDnsZoneGroups/default?api-version=2024-05-01" --body "@$dnsGroupFile" | Out-Null
            }
            for ($dgw2 = 1; $dgw2 -le 24; $dgw2++) {
                $dgChk = Invoke-AzJson rest --method get --url "https://management.azure.com$peResourceId/privateDnsZoneGroups/default?api-version=2024-05-01" -AllowFailure
                if ($dgChk -and $dgChk.properties -and $dgChk.properties.provisioningState -ieq 'Succeeded') { break }
                Start-Sleep -Seconds 5
            }
            Write-Host "    Bound Private Endpoint '$PeName' DNS Zone Group to $(Get-SafeCount $dnsConfigs) zone(s) linked to '$TargetVnetName'."
        }
    }
}

function Ensure-FoundrySelectedNetworksAndIps {
    param(
        [string]$AcctResourceId,
        [string]$CurlBinPath,
        [object[]]$PreservedIpRules = @(),
        [object[]]$PreservedVnetRules = @(),
        [string[]]$ExtraIpCidrs = @(),
        [bool]$IncludeCallerIp = $true
    )
    $curAcc = $null
    for ($accWait = 1; $accWait -le 24; $accWait++) {
        $curAcc = Invoke-AzJson rest --method get --url "https://management.azure.com$AcctResourceId`?api-version=2025-04-01-preview" -AllowFailure
        $curState = if ($curAcc -and $curAcc.properties -and $curAcc.properties.PSObject.Properties['provisioningState']) { [string]$curAcc.properties.provisioningState } else { 'Succeeded' }
        if ($curState -ieq 'Succeeded') { break }
        Start-Sleep -Seconds 5
    }

    $mergedRules = New-Object 'System.Collections.Generic.List[hashtable]'
    $seenRules = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    foreach ($r in (ConvertTo-CleanArray $PreservedIpRules)) {
        $v = if ($r -is [string]) { $r } elseif ($r.PSObject.Properties['value']) { [string]$r.value } else { '' }
        foreach ($norm in (Normalize-CognitiveServicesIpRules $v)) {
            if ($norm -and $seenRules.Add($norm)) {
                $mergedRules.Add(@{ value = $norm })
            }
        }
    }
    $existingRuleSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    if ($curAcc -and $curAcc.properties -and $curAcc.properties.PSObject.Properties['networkAcls'] -and $curAcc.properties.networkAcls) {
        foreach ($r in (ConvertTo-CleanArray $curAcc.properties.networkAcls.ipRules)) {
            $v = if ($r.PSObject.Properties['value']) { [string]$r.value } else { '' }
            foreach ($norm in (Normalize-CognitiveServicesIpRules $v)) {
                if ($norm) {
                    $null = $existingRuleSet.Add($norm)
                    if ($seenRules.Add($norm)) {
                        $mergedRules.Add(@{ value = $norm })
                    }
                }
            }
        }
    }
    foreach ($cidr in (ConvertTo-CleanArray $ExtraIpCidrs)) {
        foreach ($norm in (Normalize-CognitiveServicesIpRules ([string]$cidr))) {
            if ($norm -and $seenRules.Add($norm)) {
                $mergedRules.Add(@{ value = $norm })
            }
        }
    }
    if ($IncludeCallerIp -and $CurlBinPath) {
        foreach ($ipSvc in @('https://api.ipify.org', 'https://ifconfig.me/ip', 'https://checkip.amazonaws.com', 'https://ipv4.icanhazip.com')) {
            $prevEap = $ErrorActionPreference
            try {
                $ErrorActionPreference = 'Continue'
                $candRaw = & $CurlBinPath -4 -fsS --connect-timeout 4 --max-time 8 $ipSvc 2>$null
            } finally {
                $ErrorActionPreference = $prevEap
            }
            $candIp = if ($null -ne $candRaw) { (($candRaw -join '').Trim()) } else { '' }
            if ($candIp -match '^\d{1,3}(\.\d{1,3}){3}$' -and $seenRules.Add($candIp)) {
                $mergedRules.Add(@{ value = $candIp })
            }
        }
    }

    $vnetRulesList = New-Object 'System.Collections.Generic.List[hashtable]'
    $seenVnetIds = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($vr in (ConvertTo-CleanArray $PreservedVnetRules)) {
        if ($vr -and $vr.PSObject.Properties['id'] -and $vr.id -and $seenVnetIds.Add([string]$vr.id)) {
            $vnetRulesList.Add(@{ id = [string]$vr.id })
        }
    }
    if ($vnetRulesList.Count -eq 0 -and $curAcc -and $curAcc.properties -and $curAcc.properties.PSObject.Properties['networkAcls'] -and $curAcc.properties.networkAcls) {
        foreach ($vr in (ConvertTo-CleanArray $curAcc.properties.networkAcls.virtualNetworkRules)) {
            if ($vr -and $vr.PSObject.Properties['id'] -and $vr.id -and $seenVnetIds.Add([string]$vr.id)) {
                $vnetRulesList.Add(@{ id = [string]$vr.id })
            }
        }
    }

    $curPna = if ($curAcc -and $curAcc.properties -and $curAcc.properties.PSObject.Properties['publicNetworkAccess']) { [string]$curAcc.properties.publicNetworkAccess } else { '' }
    $curDefAct = if ($curAcc -and $curAcc.properties -and $curAcc.properties.PSObject.Properties['networkAcls'] -and $curAcc.properties.networkAcls -and $curAcc.properties.networkAcls.PSObject.Properties['defaultAction']) { [string]$curAcc.properties.networkAcls.defaultAction } else { '' }
    if ($curPna -ieq 'Enabled' -and $curDefAct -ieq 'Deny' -and $seenRules.IsSubsetOf($existingRuleSet)) {
        $ipSummary = @($mergedRules | ForEach-Object { $_.value }) -join ', '
        Write-Host "    Foundry Networking already has Selected Networks & Private Endpoints (defaultAction=Deny, allowedIps=[$ipSummary])."
        return @($mergedRules | ForEach-Object { [string]$_.value })
    }

    $ipSummary = @($mergedRules | ForEach-Object { $_.value }) -join ', '
    Write-Host "    Configuring Foundry Networking -> Selected Networks & Private Endpoints (defaultAction=Deny, allowedIps=[$ipSummary])..."
    $netBody = New-TempJsonFile @{
        properties = @{
            publicNetworkAccess = 'Enabled'
            networkAcls         = @{
                defaultAction       = 'Deny'
                bypass              = 'AzureServices'
                ipRules             = $mergedRules.ToArray()
                virtualNetworkRules = $vnetRulesList.ToArray()
            }
        }
    }
    $patched = $false
    for ($patchTry = 1; $patchTry -le 8; $patchTry++) {
        foreach ($ver in @('2025-04-01-preview', '2024-10-01')) {
            $res = Invoke-AzRaw rest --method patch --url "https://management.azure.com$AcctResourceId`?api-version=$ver" --body "@$netBody" -AllowFailure
            if ($null -ne $res) { $patched = $true; break }
        }
        if ($patched) { break }
        Start-Sleep -Seconds 5
    }
    if (-not $patched) {
        Invoke-AzRaw rest --method patch --url "https://management.azure.com$AcctResourceId`?api-version=2025-04-01-preview" --body "@$netBody" | Out-Null
    }
    for ($postWait = 1; $postWait -le 24; $postWait++) {
        $chkAcc = Invoke-AzJson rest --method get --url "https://management.azure.com$AcctResourceId`?api-version=2025-04-01-preview" -AllowFailure
        if ($chkAcc -and $chkAcc.properties -and ([string]$chkAcc.properties.provisioningState -ieq 'Succeeded')) { break }
        Start-Sleep -Seconds 5
    }
    return @($mergedRules | ForEach-Object { [string]$_.value })
}

function Resolve-BundledAsset([string]$FileName, [string]$RepoRootPath) {
    $candidates = New-Object 'System.Collections.Generic.List[string]'
    if ($PSScriptRoot) {
        $candidates.Add((Join-Path $PSScriptRoot $FileName))
    }
    $candidates.Add((Join-Path (Get-Location).Path $FileName))
    if ($RepoRootPath) {
        $candidates.Add((Join-Path $RepoRootPath (Join-Path 'infra\appservice' $FileName)))
        $candidates.Add((Join-Path $RepoRootPath (Join-Path 'artifacts\appservice' $FileName)))
        $candidates.Add((Join-Path $RepoRootPath (Join-Path 'infra/appservice' $FileName)))
        $candidates.Add((Join-Path $RepoRootPath (Join-Path 'artifacts/appservice' $FileName)))
    }
    foreach ($cand in $candidates) {
        if ($cand -and (Test-Path -LiteralPath $cand -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $cand).Path
        }
    }
    return ''
}

function Get-FoundryAccessToken {
    $tok = Invoke-AzRaw account get-access-token --resource https://ai.azure.com --query accessToken -o tsv -AllowFailure
    if ([string]::IsNullOrWhiteSpace($tok)) {
        $tok = Invoke-AzRaw account get-access-token --scope https://ai.azure.com/.default --query accessToken -o tsv
    }
    if ([string]::IsNullOrWhiteSpace($tok)) {
        throw "Could not acquire Entra access token for https://ai.azure.com."
    }
    return $tok.Trim()
}

function Invoke-FoundryCurl {
    param(
        [string]$CurlBin,
        [string]$Method,
        [string]$Url,
        [string]$BearerToken,
        [string]$JsonBodyFile = '',
        [string[]]$ExtraArgs = @(),
        [int]$MaxTimeSec = 180
    )
    $respFile = Join-Path ([System.IO.Path]::GetTempPath()) ("azbrief-fdrsp-" + [guid]::NewGuid().ToString('N') + ".json")
    $errFile = Join-Path ([System.IO.Path]::GetTempPath()) ("azbrief-fderr-" + [guid]::NewGuid().ToString('N') + ".txt")
    $tempFiles.Add($respFile)
    $tempFiles.Add($errFile)

    $cArgs = @(
        '-4', '-sS',
        '-o', $respFile,
        '-w', '%{http_code}',
        '--connect-timeout', '20',
        '--max-time', "$MaxTimeSec",
        '-X', $Method,
        '-H', "Authorization: Bearer $BearerToken",
        '-H', 'Accept: application/json'
    )
    if ($JsonBodyFile) {
        $cArgs += @('-H', 'Content-Type: application/json', '--data-binary', "@$JsonBodyFile")
    }
    if ((Get-SafeCount $ExtraArgs) -gt 0) {
        $cArgs += $ExtraArgs
    }
    $cArgs += $Url

    $prevPref = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $httpCodeRaw = & $CurlBin @cArgs 2>$errFile
        $curlExit = $LASTEXITCODE
        $curlErr = Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue
    } finally {
        $ErrorActionPreference = $prevPref
    }
    $httpCode = if ($null -ne $httpCodeRaw) { (($httpCodeRaw -join '').Trim()) } else { '000' }
    $bodyText = if (Test-Path -LiteralPath $respFile -PathType Leaf) {
        [System.IO.File]::ReadAllText($respFile, [System.Text.Encoding]::UTF8)
    } else {
        ''
    }
    return @{
        ExitCode = $curlExit
        HttpCode = $httpCode
        Body     = $bodyText
        Error    = [string]$curlErr
    }
}

function Resolve-AzBriefRepoRoot {
    foreach ($cand in @(
        (Split-Path -Parent $PSScriptRoot),
        (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)),
        (Get-Location).Path
    )) {
        if ($cand -and (Test-Path -LiteralPath (Join-Path $cand 'azure.yaml') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $cand 'scripts\provision_foundry_agents.py') -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $cand).Path
        }
    }
    return ''
}

function Resolve-PythonExecutable([string]$RepoRootPath) {
    if ($RepoRootPath) {
        foreach ($rel in @('.venv\Scripts\python.exe', '.venv/bin/python')) {
            $vp = Join-Path $RepoRootPath $rel
            if (Test-Path -LiteralPath $vp -PathType Leaf) { return $vp }
        }
    }
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) { return $pyCmd.Source }
    return ''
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
                return (ConvertTo-CleanArray $res.value)
            }
            return @()
        }
    }
    return @()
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
            Write-Host "    Waiting for $ScopeLabel Capability Host '$CapHostName' (state=$st, elapsed=$($poll * 15)s -- async operation can take 5-15 min)..."
        }
        Start-Sleep -Seconds 15
    }
    throw "Timed out waiting for $ScopeLabel Capability Host '$CapHostName' to reach Succeeded."
}

$tempFoundryAccessOpened = $false
$accountResourceId = ''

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
    $preservedIpRules = @()
    $preservedVnetRules = @()

    if (-not $existingAccount) {
        $issues.Add("Foundry account '$FoundryAccountName' does not exist in '$FoundryResourceGroup'.")
    } else {
        $props = $existingAccount.properties
        if ($props -and $props.PSObject.Properties['networkAcls'] -and $props.networkAcls) {
            $preservedIpRules = ConvertTo-CleanArray $props.networkAcls.ipRules
            $preservedVnetRules = ConvertTo-CleanArray $props.networkAcls.virtualNetworkRules
        }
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

    $needsAccountRecreate = ((Get-SafeCount $issues) -gt 0) -or [bool]$ForceRecreate
    $plannedSubnetCidr = ''
    $backupPath = ''

    if (-not $needsAccountRecreate) {
        Write-Host "`n[OK] '$FoundryAccountName' already has valid VNet Injection ('$AgentSubnetName') and clean Capability Host (no Cosmos DB / Storage / Foundry IQ)." -ForegroundColor Green
        if ($CheckOnly) {
            Write-Host "     [CheckOnly] Account infrastructure is compliant."
            return
        }
        Write-Host "     Skipping destructive account recreation; ensuring AzBrief project ('$AzBriefProjectName') and deploying Prompt + Hosted Agents."
    } else {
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
    }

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

    if ($needsAccountRecreate) {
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

            $existingPes = ConvertTo-CleanArray (Get-ConnectedPrivateEndpoints $existingAccount $accountResourceId)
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
            capturedAtUtc    = (Get-Date).ToUniversalTime().ToString('o')
            subscriptionId   = $SubscriptionId
            resourceGroup    = $FoundryResourceGroup
            accountName      = $FoundryAccountName
            location         = $Location
            tags             = $accountTags
            disableLocalAuth = $disableLocalAuth
            networkAcls      = @{
                ipRules             = $preservedIpRules
                virtualNetworkRules = $preservedVnetRules
            }
            deployments      = $existingDeployments
            projects         = $existingProjects
            privateEndpoints = $existingPes
            roleAssignments  = $existingRoleAssignments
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
            Write-Host "          - Projects & Agents: '$AzBriefProjectName' + 5 Prompt Agents + '$HostedAgentName'" -ForegroundColor Yellow
            Write-Host "          - Deployments to restore automatically: $(Get-SafeCount $existingDeployments)" -ForegroundColor Yellow
            $confirm = (Read-Host "Type 'RECREATE' to proceed").Trim()
            if ($confirm -cne 'RECREATE') {
                Write-Host "Aborted by user." -ForegroundColor Yellow
                return
            }
        }

        if (-not $PSCmdlet.ShouldProcess($accountResourceId, "Delete, purge, and recreate Foundry '$FoundryAccountName' with VNet Injection ($AgentSubnetName $plannedSubnetCidr), clean Capability Host, and AzBrief Agents")) {
            return
        }

        # -------------------------------------------------------------------------
        # STEP 1: Ordered Teardown & Soft-Delete Purge (when existing account exists)
        # -------------------------------------------------------------------------
        if ($existingAccount) {
            Write-Step "Step 1/8: Deleting child Capability Hosts, Projects, Private Endpoints, and purging '$FoundryAccountName'"

            foreach ($prj in $existingProjects) {
                $prjName = ([string]$prj.name -split '/')[-1]
                $prjId = "$accountResourceId/projects/$prjName"
                $prjCapHosts = ConvertTo-CleanArray (Get-CapabilityHostsAtScope $prjId)
                foreach ($pch in $prjCapHosts) {
                    $pchName = ([string]$pch.name -split '/')[-1]
                    if (-not $pchName) { continue }
                    Write-Host "    Deleting project Capability Host '$prjName/$pchName'..."
                    Remove-CapabilityHostAndWait "$prjId/capabilityHosts/$pchName"
                }
            }

            foreach ($ach in (ConvertTo-CleanArray (Get-CapabilityHostsAtScope $accountResourceId))) {
                $achName = ([string]$ach.name -split '/')[-1]
                if (-not $achName) { continue }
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
        Write-Step "Step 2/8: Preparing /27 VNet Injection subnet '$AgentSubnetName' in '$VnetName'"
        $msAppState = Invoke-AzRaw provider show --namespace Microsoft.App --query registrationState -o tsv -AllowFailure
        if ($msAppState -and ($msAppState -notmatch '^(?i)Registered$')) {
            Write-Host "    Registering 'Microsoft.App' resource provider (current state=$msAppState)..."
            $null = Invoke-AzRaw provider register --namespace Microsoft.App -AllowFailure
        }

        $vnetObj = Invoke-AzJson network vnet show -g $VnetResourceGroup -n $VnetName
        $agentSubObj = @($vnetObj.subnets | Where-Object { $_.name -ieq $AgentSubnetName }) | Select-Object -First 1
        if ($agentSubObj) {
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
        Write-Step "Step 3/8: Creating Foundry account '$FoundryAccountName' with VNet Injection and PublicNetworkAccess=Disabled"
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
        # STEP 4: Recreate Private Endpoint + Private DNS Zone Group (linked to vnet-az01-og084902-cloudwiz-msp-01)
        # -------------------------------------------------------------------------
        Write-Step "Step 4/8: Creating Private Endpoint '$PrivateEndpointName' and linking Private DNS Zones to '$VnetName'"
        $peTargetRg = if ((Get-SafeCount $existingPes) -ge 1 -and $existingPes[0].resourceGroup) { [string]$existingPes[0].resourceGroup } else { $FoundryResourceGroup }
        Ensure-FoundryPrivateEndpointAndVnetDns `
            -SubscriptionIdVal $SubscriptionId `
            -LocationVal $Location `
            -AccountResourceId $accountResourceId `
            -PeResourceGroup $peTargetRg `
            -PeName $PrivateEndpointName `
            -PeSubnetResourceId $peSubnetId `
            -VnetResourceGroupVal $VnetResourceGroup `
            -FoundryResourceGroupVal $FoundryResourceGroup `
            -TargetVnetId $vnetResourceId `
            -TargetVnetName $VnetName `
            -BaseTags $accountTags

        # -------------------------------------------------------------------------
        # STEP 5: Restore Snapshotted Model Deployments
        # -------------------------------------------------------------------------
        Write-Step "Step 5/8: Restoring model deployments on '$FoundryAccountName'"
        if ((Get-SafeCount $existingDeployments) -eq 0) {
            Write-Host "    No prior model deployments were present on snapshot (will ensure '$DefaultModelName' before Agent setup)."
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
    }

    # -------------------------------------------------------------------------
    # STEP 6: Ensure Private Endpoint + VNet Private DNS Links, Clean Capability Hosts & Projects
    # -------------------------------------------------------------------------
    if (-not $PSCmdlet.ShouldProcess($accountResourceId, "Ensure Private Endpoint VNet DNS links, Selected Networks IP rules, clean Capability Hosts, AzBrief project '$AzBriefProjectName', 5 Prompt Agents, and Hosted Agent '$HostedAgentName'")) {
        return
    }

    if (-not $needsAccountRecreate) {
        Write-Step "Checking Private Endpoint status on '$FoundryAccountName'"
        $connectedPes = ConvertTo-CleanArray (Get-ConnectedPrivateEndpoints $existingAccount $accountResourceId)
        $approvedPes = ConvertTo-CleanArray ($connectedPes | Where-Object { $_ -and ([string]$_.status -ieq 'Approved') })
        if ((Get-SafeCount $approvedPes) -ge 1) {
            if (-not $PSBoundParameters.ContainsKey('PrivateEndpointName')) {
                $PrivateEndpointName = [string]$approvedPes[0].name
            }
            $peRgFound = if ($approvedPes[0].resourceGroup) { [string]$approvedPes[0].resourceGroup } else { $FoundryResourceGroup }
            Write-Host "    Private Endpoint '$PrivateEndpointName' ($peRgFound) is Approved -- preserving existing Private Endpoint & Private DNS configuration untouched."
        } else {
            Write-Host "    No Approved Private Endpoint found on '$FoundryAccountName'; provisioning '$PrivateEndpointName' and linking Private DNS Zones to '$VnetName'..."
            Ensure-FoundryPrivateEndpointAndVnetDns `
                -SubscriptionIdVal $SubscriptionId `
                -LocationVal $Location `
                -AccountResourceId $accountResourceId `
                -PeResourceGroup $FoundryResourceGroup `
                -PeName $PrivateEndpointName `
                -PeSubnetResourceId $peSubnetId `
                -VnetResourceGroupVal $VnetResourceGroup `
                -FoundryResourceGroupVal $FoundryResourceGroup `
                -TargetVnetId $vnetResourceId `
                -TargetVnetName $VnetName `
                -BaseTags $accountTags
        }
    }

    Write-Step "Step 6/8: Ensuring clean Capability Hosts (capabilityHostKind='Agents' only) and AzBrief Foundry Project"

    $curAccCapHosts = ConvertTo-CleanArray (Get-CapabilityHostsAtScope $accountResourceId)
    if ((Get-SafeCount $curAccCapHosts) -eq 0) {
        Put-CleanCapabilityHostAndWait -ParentResourceId $accountResourceId -CapHostName $AccountCapabilityHostName -ScopeLabel 'Account'
    } else {
        Write-Host "    Account Capability Host '$($curAccCapHosts[0].name)' is ready."
    }

    $projectsToEnsure = New-Object 'System.Collections.Generic.List[hashtable]'
    $seenProjNames = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    foreach ($p in $existingProjects) {
        $pn = ([string]$p.name -split '/')[-1]
        if ($pn -and $seenProjNames.Add($pn)) {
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
        $pResourceId = "$accountResourceId/projects/$pName"
        $existingProjObj = Invoke-AzJson rest --method get --url "https://management.azure.com$pResourceId`?api-version=2025-04-01-preview" -AllowFailure
        if (-not $existingProjObj) {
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
            Write-Host "    Creating Foundry project '$pName'..."
            Invoke-AzRaw rest --method put --url "https://management.azure.com$pResourceId`?api-version=2025-04-01-preview" --body "@$pBodyFile" | Out-Null
            for ($pw = 1; $pw -le 36; $pw++) {
                $pChk = Invoke-AzJson rest --method get --url "https://management.azure.com$pResourceId`?api-version=2025-04-01-preview" -AllowFailure
                if ($pChk -and $pChk.properties -and $pChk.properties.provisioningState -ieq 'Succeeded') { break }
                Start-Sleep -Seconds 5
            }
        } else {
            Write-Host "    Foundry project '$pName' exists."
        }

        $existingProjCh = ConvertTo-CleanArray (Get-CapabilityHostsAtScope $pResourceId)
        if ((Get-SafeCount $existingProjCh) -eq 0) {
            Put-CleanCapabilityHostAndWait -ParentResourceId $pResourceId -CapHostName $ProjectCapabilityHostName -ScopeLabel "Project '$pName'" -OptionalProjectScope
        } else {
            Write-Host "    Project '$pName' already has platform Capability Host '$($existingProjCh[0].name)'."
        }
    }

    $azBriefProjectArmId = "$accountResourceId/projects/$AzBriefProjectName"
    $azBriefProjectEndpoint = "https://$FoundryAccountName.services.ai.azure.com/api/projects/$AzBriefProjectName"

    $curlBin = Resolve-CurlBinary
    $effectiveAllowedIps = @()

    # Fast-path probe first: if the operator already configured Foundry Portal -> Networking allowed IPs
    # and the Foundry data plane is already reachable, preserve their Networking settings without ARM PATCH.
    $probeTok = Get-FoundryAccessToken
    $initialProbe = Invoke-FoundryCurl -CurlBin $curlBin -Method 'GET' -Url "$azBriefProjectEndpoint/agents?limit=1&api-version=v1" -BearerToken $probeTok -MaxTimeSec 20
    $alreadyReachable = ($initialProbe.HttpCode -eq '200')

    if ($alreadyReachable -and (-not $needsAccountRecreate)) {
        $latestAcc = Invoke-AzJson rest --method get --url "https://management.azure.com$accountResourceId`?api-version=2025-04-01-preview" -AllowFailure
        if ($latestAcc -and $latestAcc.properties -and $latestAcc.properties.PSObject.Properties['networkAcls'] -and $latestAcc.properties.networkAcls) {
            $effectiveAllowedIps = @((ConvertTo-CleanArray $latestAcc.properties.networkAcls.ipRules) | ForEach-Object { [string]$_.value } | Where-Object { $_ })
        }
        Write-Host "    Foundry data-plane endpoint is already reachable via configured Foundry Networking rules."
    } else {
        $extraDetectedIps = New-Object 'System.Collections.Generic.List[string]'
        foreach ($c in (ConvertTo-CleanArray $AllowedIpCidrs)) {
            if ($c) { $extraDetectedIps.Add([string]$c) }
        }
        if ($initialProbe.Body -match '\b(\d{1,3}(?:\.\d{1,3}){3})\b') {
            $hintIp = $Matches[1]
            if (-not (Test-PrivateIpAddress $hintIp)) {
                $extraDetectedIps.Add($hintIp)
            }
        }
        $effectiveAllowedIps = Ensure-FoundrySelectedNetworksAndIps `
            -AcctResourceId $accountResourceId `
            -CurlBinPath $curlBin `
            -PreservedIpRules $preservedIpRules `
            -PreservedVnetRules $preservedVnetRules `
            -ExtraIpCidrs $extraDetectedIps.ToArray() `
            -IncludeCallerIp $AllowCurrentDeployerIp
    }

    if ($InfraOnly) {
        Write-Host "`n[InfraOnly] Foundry infrastructure, VNet Injection, Capability Host, and '$AzBriefProjectName' are ready." -ForegroundColor Green
        Write-Host "  Project Endpoint: $azBriefProjectEndpoint"
        return
    }

    # -------------------------------------------------------------------------
    # STEP 7: Ensure Chat Model Deployment & Provision 5 Specialist Prompt Agents
    # -------------------------------------------------------------------------
    Write-Step "Step 7/8: Ensuring chat model deployment and provisioning 5 Specialist Prompt Agents in '$AzBriefProjectName'"
    $curDeployments = ConvertTo-CleanArray (Invoke-AzJson cognitiveservices account deployment list -g $FoundryResourceGroup -n $FoundryAccountName -AllowFailure)
    $chatDeployments = ConvertTo-CleanArray (
        $curDeployments | Where-Object {
            $_ -and $_.properties -and $_.properties.model -and
            ([string]($_.properties.model.name) -notmatch '(?i)(embedding|whisper|tts|dall-e|ada-002|moderation|rerank)') -and
            ([string]($_.name) -notmatch '(?i)(embedding|whisper|tts|dall-e|rerank)')
        }
    )

    if ([string]::IsNullOrWhiteSpace($ModelDeployment) -and (Get-SafeCount $chatDeployments) -eq 0) {
        Write-Host "    No chat model deployment found on '$FoundryAccountName'; deploying '$DefaultModelName' ($DefaultModelVersion)..."
        $skuCandidates = @(
            @{ name = $DefaultModelSku; capacity = $DefaultModelCapacity },
            @{ name = 'GlobalStandard'; capacity = 10 },
            @{ name = 'Standard'; capacity = 30 },
            @{ name = 'Standard'; capacity = 10 }
        )
        $modelCreated = $false
        foreach ($cand in $skuCandidates) {
            $mFile = New-TempJsonFile @{
                sku        = @{ name = [string]$cand.name; capacity = [int]$cand.capacity }
                properties = @{
                    model = @{
                        format  = $DefaultModelFormat
                        name    = $DefaultModelName
                        version = $DefaultModelVersion
                    }
                }
            }
            $mRes = Invoke-AzRaw rest --method put --url "https://management.azure.com$accountResourceId/deployments/$DefaultModelName`?api-version=2025-04-01-preview" --body "@$mFile" -AllowFailure
            if ($null -ne $mRes) {
                $modelCreated = $true
                for ($mw = 1; $mw -le 36; $mw++) {
                    $mChk = Invoke-AzJson rest --method get --url "https://management.azure.com$accountResourceId/deployments/$DefaultModelName`?api-version=2025-04-01-preview" -AllowFailure
                    if ($mChk -and $mChk.properties -and $mChk.properties.provisioningState -ieq 'Succeeded') { break }
                    Start-Sleep -Seconds 5
                }
                Write-Host "    Deployed model '$DefaultModelName' ($($cand.name), capacity=$($cand.capacity))."
                $ModelDeployment = $DefaultModelName
                break
            }
        }
        if (-not $modelCreated) {
            throw "Could not auto-deploy '$DefaultModelName' onto '$FoundryAccountName' due to regional/subscription quota. Deploy a chat model in Foundry Portal and re-run with -ModelDeployment <name>."
        }
    } elseif ([string]::IsNullOrWhiteSpace($ModelDeployment)) {
        if ((Get-SafeCount $chatDeployments) -eq 1) {
            $ModelDeployment = [string]$chatDeployments[0].name
            Write-Host "    Auto-selected chat model deployment: $ModelDeployment ($($chatDeployments[0].properties.model.name))"
        } else {
            $preferred = ConvertTo-CleanArray (
                $chatDeployments | Sort-Object {
                    $mn = [string]$_.properties.model.name
                    if ($mn -match '(?i)^gpt-5\.4$') { 0 }
                    elseif ($mn -match '(?i)^gpt-5') { 1 }
                    elseif ($mn -match '(?i)^gpt-4\.1$') { 2 }
                    elseif ($mn -match '(?i)^gpt-4\.1') { 3 }
                    elseif ($mn -match '(?i)^gpt-4o$') { 4 }
                    else { 10 }
                }
            )
            $ModelDeployment = [string]$preferred[0].name
            Write-Host "    Auto-selected preferred chat model deployment: $ModelDeployment ($($preferred[0].properties.model.name))"
        }
    } else {
        Write-Host "    Using specified model deployment: $ModelDeployment"
    }

    $tenantId = [string]$acctCtx.tenantId

    $probeTok = Get-FoundryAccessToken
    $fwReady = $alreadyReachable
    $autoAddedSplitTunnelIp = $false
    if (-not $fwReady) {
        for ($fwWait = 1; $fwWait -le 30; $fwWait++) {
            $probe = Invoke-FoundryCurl -CurlBin $curlBin -Method 'GET' -Url "$azBriefProjectEndpoint/agents?limit=1&api-version=v1" -BearerToken $probeTok -MaxTimeSec 20
            if ($probe.HttpCode -eq '200') {
                $fwReady = $true
                break
            }
            if ($probe.HttpCode -in @('401', '403') -and
                ($probe.Body -match '(?i)(PermissionDenied|Principal does not have access|InsufficientScope|invalid_token)') -and
                ($probe.Body -notmatch '(?i)(Virtual Network|Firewall|Public access|PublicNetworkAccess|Client address|ipRules)')) {
                $fwReady = $true
                break
            }
            if ((-not $autoAddedSplitTunnelIp) -and $probe.HttpCode -eq '403' -and ($probe.Body -match '\b(\d{1,3}(?:\.\d{1,3}){3})\b')) {
                $splitIp = $Matches[1]
                if ((-not (Test-PrivateIpAddress $splitIp)) -and ($effectiveAllowedIps -notcontains $splitIp)) {
                    $autoAddedSplitTunnelIp = $true
                    $mergedExtra = @($AllowedIpCidrs) + @($splitIp)
                    $effectiveAllowedIps = Ensure-FoundrySelectedNetworksAndIps `
                        -AcctResourceId $accountResourceId `
                        -CurlBinPath $curlBin `
                        -PreservedIpRules $preservedIpRules `
                        -PreservedVnetRules $preservedVnetRules `
                        -ExtraIpCidrs $mergedExtra `
                        -IncludeCallerIp $AllowCurrentDeployerIp
                }
            }
            if ($fwWait -eq 1 -or ($fwWait % 3 -eq 0)) {
                Write-Host "    Waiting for Foundry Networking IP allowlist propagation ($($fwWait * 5)s)..."
            }
            Start-Sleep -Seconds 5
        }
        if (-not $fwReady) {
            throw (
                "Foundry Networking firewall on '$FoundryAccountName' rejected caller access after 150s [HTTP $($probe.HttpCode): $($probe.Body)].`n" +
                "Verify that your outbound IP / NAT range is included in Foundry Portal -> Networking -> Firewall (currently configured: [$($effectiveAllowedIps -join ', ')]) " +
                "or pass -AllowedIpCidrs '<your-cidr>'."
            )
        }
        Write-Host "    Foundry data-plane endpoint reachable via allowed IP rules."
    }

    $repoRoot = Resolve-AzBriefRepoRoot
    $pythonExe = Resolve-PythonExecutable $repoRoot
    if ($FromPackage) {
        $hostedSourceZipPath = (Resolve-Path -LiteralPath $FromPackage).Path
    } else {
        $hostedSourceZipPath = Resolve-BundledAsset 'azbrief-hosted-source.pkg' $repoRoot
        if (-not $hostedSourceZipPath) {
            $hostedSourceZipPath = Resolve-BundledAsset 'azbrief-hosted-source.zip' $repoRoot
        }
    }
    $promptAgentsJsonPath = Resolve-BundledAsset 'foundry-prompt-agents.json' $repoRoot

    if ((-not $promptAgentsJsonPath -or -not $hostedSourceZipPath) -and $repoRoot -and $pythonExe) {
        $genPromptJson = Join-Path ([System.IO.Path]::GetTempPath()) ("azbrief-prompts-" + [guid]::NewGuid().ToString('N') + ".json")
        $genHostedZip = Join-Path ([System.IO.Path]::GetTempPath()) ("azbrief-hosted-src-" + [guid]::NewGuid().ToString('N') + ".pkg")
        $tempFiles.Add($genPromptJson)
        $tempFiles.Add($genHostedZip)
        Push-Location $repoRoot
        try {
            & $pythonExe -m scripts.export_foundry_kit_assets --prompt-json $genPromptJson --hosted-zip $genHostedZip
            if ($LASTEXITCODE -eq 0) {
                if (-not $promptAgentsJsonPath) { $promptAgentsJsonPath = $genPromptJson }
                if (-not $hostedSourceZipPath) { $hostedSourceZipPath = $genHostedZip }
            }
        } finally {
            Pop-Location
        }
    }

    if (-not $promptAgentsJsonPath -or -not (Test-Path -LiteralPath $promptAgentsJsonPath -PathType Leaf)) {
        throw "Missing 'foundry-prompt-agents.json' beside script (unpack the latest azbrief-customer-kit.zip or run from the AzBrief repository)."
    }
    if (-not $hostedSourceZipPath -or -not (Test-Path -LiteralPath $hostedSourceZipPath -PathType Leaf)) {
        throw "Missing 'azbrief-hosted-source.pkg' beside script (unpack the latest azbrief-customer-kit.zip or run from the AzBrief repository)."
    }

    $TargetSubscriptionIds = ConvertTo-CleanArray ($TargetSubscriptionIds | Where-Object { $_ })
    if ((Get-SafeCount $TargetSubscriptionIds) -eq 0) {
        $TargetSubscriptionIds = @($SubscriptionId)
    }
    $coordinatorAgent = 'azbrief-coordinator'
    $resourceGraphAgent = 'azbrief-resource-graph'
    $azureApiAgent = 'azbrief-azure-api'
    $reportWriterAgent = 'azbrief-report-writer'
    $qualityReviewerAgent = 'azbrief-quality-reviewer'

    $bundleObj = [System.IO.File]::ReadAllText($promptAgentsJsonPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
    $aiToken = Get-FoundryAccessToken
    $escapedModelToken = ($ModelDeployment | ConvertTo-Json -Compress)

    foreach ($agentEntry in (ConvertTo-CleanArray $bundleObj.prompt_agents)) {
        $agName = [string]$agentEntry.default_name
        $agRole = [string]$agentEntry.role
        $rawBodyTemplate = if ($agRole -ieq 'coordinator' -and $CoordinatorLearnTransport -ieq 'hosted' -and $agentEntry.PSObject.Properties['serialized_body_hosted_learn']) {
            [string]$agentEntry.serialized_body_hosted_learn
        } else {
            [string]$agentEntry.serialized_body
        }
        $finalJsonBody = $rawBodyTemplate.Replace('"__AZBRIEF_MODEL__"', $escapedModelToken)
        $agBodyFile = Join-Path ([System.IO.Path]::GetTempPath()) ("azbrief-pa-" + [guid]::NewGuid().ToString('N') + ".json")
        $tempFiles.Add($agBodyFile)
        [System.IO.File]::WriteAllText($agBodyFile, $finalJsonBody, (New-Object System.Text.UTF8Encoding($false)))

        $agRes = $null
        for ($agTry = 1; $agTry -le 4; $agTry++) {
            $agRes = Invoke-FoundryCurl -CurlBin $curlBin -Method 'POST' -Url "$azBriefProjectEndpoint/agents/$agName/versions?api-version=v1" -BearerToken $aiToken -JsonBodyFile $agBodyFile -MaxTimeSec 120
            if ($agRes.HttpCode -in @('200', '201')) { break }
            if ($agRes.HttpCode -in @('401', '403') -and $agTry -lt 3) {
                Start-Sleep -Seconds 15
                $aiToken = Get-FoundryAccessToken
                continue
            }
            if ($agRes.HttpCode -in @('000', '408', '429', '500', '502', '503', '504') -and $agTry -lt 4) {
                Start-Sleep -Seconds (3 * $agTry)
                $aiToken = Get-FoundryAccessToken
                continue
            }
            break
        }
        if ($agRes.HttpCode -in @('401', '403')) {
            $callerName = if ($acctCtx.user -and $acctCtx.user.name) { [string]$acctCtx.user.name } else { '<signed-in-user>' }
            throw (
                "Creating Prompt Agent '$agName' returned HTTP $($agRes.HttpCode): $($agRes.Body)`n" +
                "Foundry infrastructure, /27 VNet Injection, Capability Host, and project '$AzBriefProjectName' ARE ALREADY COMPLETE.`n" +
                "Ensure signed-in operator '$callerName' has 'Azure AI User' / 'Foundry User' (53ca6127-db72-4b80-b1b0-d745d6d5456d) on '$accountResourceId', " +
                "wait ~2 minutes for RBAC propagation, and re-run this exact script."
            )
        }
        if ($agRes.HttpCode -notin @('200', '201')) {
            throw "Failed to create Prompt Agent '$agName' ($agRole) [HTTP $($agRes.HttpCode)]: $($agRes.Body) $($agRes.Error)"
        }
        $verObj = $agRes.Body | ConvertFrom-Json
        Write-Host "    OK      $agName ($agRole, version=$($verObj.version), model=$ModelDeployment)"
    }

    # Verify all 5 Prompt Agents are retrievable on the project data plane
    foreach ($verifyName in @($coordinatorAgent, $resourceGraphAgent, $azureApiAgent, $reportWriterAgent, $qualityReviewerAgent)) {
        $vCheck = Invoke-FoundryCurl -CurlBin $curlBin -Method 'GET' -Url "$azBriefProjectEndpoint/agents/$verifyName`?api-version=v1" -BearerToken $aiToken -MaxTimeSec 60
        if ($vCheck.HttpCode -ne '200') {
            throw "Roster verification failed for '$verifyName' (HTTP $($vCheck.HttpCode)): $($vCheck.Body)"
        }
    }
    Write-Host "    Verified all 5 Specialist Prompt Agents on '$AzBriefProjectName'."

    # -------------------------------------------------------------------------
    # STEP 8: Deploy & Enable Hosted Agent (azbrief-analysis-hosted) via Code ZIP
    # -------------------------------------------------------------------------
    Write-Step "Step 8/8: Deploying Hosted Agent '$HostedAgentName' (codeConfiguration: remote_build, zero ACR/Docker)"
    $asciiTempZip = Join-Path ([System.IO.Path]::GetTempPath()) ("azbrief-hosted-" + [guid]::NewGuid().ToString('N') + ".zip")
    $tempFiles.Add($asciiTempZip)
    Copy-Item -LiteralPath $hostedSourceZipPath -Destination $asciiTempZip -Force
    $codeSha256 = Get-Sha256Hex $asciiTempZip
    Write-Host "    Code package SHA-256: $codeSha256"

    $hostedMetaObj = @{
        description = 'Owns the complete Plan-Execute-Evaluate-Report graph and subscriber customization for Azure updates.'
        definition  = @{
            kind              = 'hosted'
            cpu               = '1'
            memory            = '2Gi'
            protocol_versions = @(
                @{
                    protocol = 'responses'
                    version  = '2.0.0'
                }
            )
            code_configuration = @{
                runtime               = 'python_3_13'
                entry_point           = @('hosted_agent_main.py')
                dependency_resolution = 'remote_build'
            }
            environment_variables = @{
                OTEL_ENABLED                               = 'true'
                AZBRIEF_RUNTIME                            = 'hosted-agent'
                AZURE_TENANT_ID                            = $tenantId
                AZURE_SUBSCRIPTION_ID                      = ($TargetSubscriptionIds -join ',')
                FOUNDRY_PROJECT_ENDPOINT                   = $azBriefProjectEndpoint
                AZBRIEF_PROMPT_COORDINATOR_AGENT_NAME      = $coordinatorAgent
                AZBRIEF_PROMPT_RESOURCE_GRAPH_AGENT_NAME   = $resourceGraphAgent
                AZBRIEF_PROMPT_AZURE_API_AGENT_NAME        = $azureApiAgent
                AZBRIEF_PROMPT_REPORT_WRITER_AGENT_NAME    = $reportWriterAgent
                AZBRIEF_PROMPT_QUALITY_REVIEWER_AGENT_NAME = $qualityReviewerAgent
            }
        }
    }
    $asciiMetaFile = Join-Path ([System.IO.Path]::GetTempPath()) ("azbrief-hmeta-" + [guid]::NewGuid().ToString('N') + ".json")
    $tempFiles.Add($asciiMetaFile)
    [System.IO.File]::WriteAllText(
        $asciiMetaFile,
        ($hostedMetaObj | ConvertTo-Json -Depth 10 -Compress),
        (New-Object System.Text.UTF8Encoding($false))
    )

    $aiToken = Get-FoundryAccessToken
    $hostedFeatureHeader = 'Foundry-Features: HostedAgents=V1Preview'
    $existingHostedCheck = Invoke-FoundryCurl -CurlBin $curlBin -Method 'GET' `
        -Url "$azBriefProjectEndpoint/agents/$HostedAgentName`?api-version=v1" `
        -BearerToken $aiToken `
        -ExtraArgs @('-H', $hostedFeatureHeader) `
        -MaxTimeSec 60

    $isExistingHosted = ($existingHostedCheck.HttpCode -eq '200')
    $uploadUrl = if ($isExistingHosted) {
        Write-Host "    Updating existing Hosted Agent '$HostedAgentName' from code bundle..."
        "$azBriefProjectEndpoint/agents/$HostedAgentName`?api-version=v1"
    } else {
        Write-Host "    Creating new Hosted Agent '$HostedAgentName' from code bundle..."
        "$azBriefProjectEndpoint/agents?api-version=v1"
    }

    $uploadExtraArgs = @(
        '-H', 'Expect:',
        '-H', $hostedFeatureHeader,
        '-H', "x-ms-code-zip-sha256: $codeSha256",
        '-H', "x-ms-agent-name: $HostedAgentName",
        '-F', "metadata=<$asciiMetaFile;type=application/json",
        '-F', "code=@$asciiTempZip;filename=agent.zip;type=application/zip"
    )
    $uploadRes = $null
    for ($upTry = 1; $upTry -le 3; $upTry++) {
        $uploadRes = Invoke-FoundryCurl -CurlBin $curlBin -Method 'POST' `
            -Url $uploadUrl `
            -BearerToken $aiToken `
            -ExtraArgs $uploadExtraArgs `
            -MaxTimeSec 600
        if ($uploadRes.HttpCode -in @('200', '201')) { break }
        if ($uploadRes.HttpCode -in @('404', '405', '409')) {
            $uploadRes = Invoke-FoundryCurl -CurlBin $curlBin -Method 'POST' `
                -Url "$azBriefProjectEndpoint/agents/$HostedAgentName/versions?api-version=v1" `
                -BearerToken $aiToken `
                -ExtraArgs $uploadExtraArgs `
                -MaxTimeSec 600
            if ($uploadRes.HttpCode -in @('200', '201')) { break }
        }
        if ($uploadRes.HttpCode -in @('000', '408', '429', '500', '502', '503', '504') -and $upTry -lt 3) {
            Start-Sleep -Seconds (5 * $upTry)
            $aiToken = Get-FoundryAccessToken
            continue
        }
        break
    }

    if ($uploadRes.HttpCode -notin @('200', '201')) {
        throw "Hosted Agent code upload failed [HTTP $($uploadRes.HttpCode)]: $($uploadRes.Body) $($uploadRes.Error)"
    }
    $createdVerObj = $uploadRes.Body | ConvertFrom-Json
    $hostedVersion = ''
    $verStatus = 'creating'
    if ($createdVerObj.PSObject.Properties['versions'] -and $createdVerObj.versions -and $createdVerObj.versions.PSObject.Properties['latest'] -and $createdVerObj.versions.latest) {
        if ($createdVerObj.versions.latest.PSObject.Properties['version'] -and $createdVerObj.versions.latest.version) {
            $hostedVersion = [string]$createdVerObj.versions.latest.version
        }
        if ($createdVerObj.versions.latest.PSObject.Properties['status'] -and $createdVerObj.versions.latest.status) {
            $verStatus = [string]$createdVerObj.versions.latest.status
        }
    }
    if (-not $hostedVersion -and $createdVerObj.PSObject.Properties['version'] -and $createdVerObj.version) {
        $hostedVersion = [string]$createdVerObj.version
    }
    if ($createdVerObj.PSObject.Properties['status'] -and $createdVerObj.status) {
        $verStatus = [string]$createdVerObj.status
    }
    if (-not $hostedVersion) {
        throw "Hosted Agent upload succeeded (HTTP $($uploadRes.HttpCode)) but returned no version identifier: $($uploadRes.Body)"
    }
    Write-Host "    Uploaded '$HostedAgentName' version $hostedVersion (initial status=$verStatus). Waiting for remote_build & activation (up to 20 min)..."

    $lastVersionPollObj = $null
    for ($hp = 1; $hp -le 120; $hp++) {
        if ($verStatus -ieq 'active') { break }
        if ($verStatus -in @('failed', 'deleted')) {
            throw "Hosted Agent '$HostedAgentName' version $hostedVersion failed activation (status=$verStatus): $($uploadRes.Body)"
        }
        Start-Sleep -Seconds 10
        if ($hp % 15 -eq 0) { $aiToken = Get-FoundryAccessToken }
        $vPoll = Invoke-FoundryCurl -CurlBin $curlBin -Method 'GET' `
            -Url "$azBriefProjectEndpoint/agents/$HostedAgentName/versions/$hostedVersion`?api-version=v1" `
            -BearerToken $aiToken `
            -ExtraArgs @('-H', $hostedFeatureHeader) `
            -MaxTimeSec 60
        if ($vPoll.HttpCode -eq '200' -and $vPoll.Body) {
            $vpObj = $vPoll.Body | ConvertFrom-Json
            $lastVersionPollObj = $vpObj
            $verStatus = if ($vpObj.PSObject.Properties['status'] -and $vpObj.status) { [string]$vpObj.status } else { $verStatus }
            if ($verStatus -in @('failed', 'deleted')) {
                throw "Hosted Agent '$HostedAgentName' version $hostedVersion entered '$verStatus': $($vPoll.Body)"
            }
        } else {
            $agFallbackPoll = Invoke-FoundryCurl -CurlBin $curlBin -Method 'GET' `
                -Url "$azBriefProjectEndpoint/agents/$HostedAgentName`?api-version=v1" `
                -BearerToken $aiToken `
                -ExtraArgs @('-H', $hostedFeatureHeader) `
                -MaxTimeSec 60
            if ($agFallbackPoll.HttpCode -eq '200' -and $agFallbackPoll.Body) {
                $agFbObj = $agFallbackPoll.Body | ConvertFrom-Json
                if ($agFbObj.PSObject.Properties['versions'] -and $agFbObj.versions -and $agFbObj.versions.PSObject.Properties['latest'] -and $agFbObj.versions.latest -and $agFbObj.versions.latest.PSObject.Properties['status']) {
                    $verStatus = [string]$agFbObj.versions.latest.status
                    if ($verStatus -in @('failed', 'deleted')) {
                        throw "Hosted Agent '$HostedAgentName' version $hostedVersion entered '$verStatus': $($agFallbackPoll.Body)"
                    }
                }
            }
        }
        if ($hp -eq 1 -or ($hp % 3 -eq 0) -or $verStatus -ieq 'active') {
            Write-Host "    Polling '$HostedAgentName' v$hostedVersion ($hp/120): status=$verStatus"
        }
    }
    if ($verStatus -notmatch '^(?i)active$') {
        throw "Timed out waiting for Hosted Agent '$HostedAgentName' v$hostedVersion to reach active (last status=$verStatus)."
    }

    $enRes = Invoke-FoundryCurl -CurlBin $curlBin -Method 'POST' `
        -Url "$azBriefProjectEndpoint/agents/${HostedAgentName}:enable?api-version=v1" `
        -BearerToken $aiToken `
        -ExtraArgs @('-H', $hostedFeatureHeader, '-H', 'Content-Length: 0') `
        -MaxTimeSec 60
    if ($enRes.HttpCode -notin @('200', '202', '204', '304', '404', '405')) {
        Write-Warning "Enable call on '$HostedAgentName' returned HTTP $($enRes.HttpCode): $($enRes.Body)"
    }

    $hostedPrincipalId = ''
    $agShow = Invoke-FoundryCurl -CurlBin $curlBin -Method 'GET' `
        -Url "$azBriefProjectEndpoint/agents/$HostedAgentName`?api-version=v1" `
        -BearerToken $aiToken `
        -ExtraArgs @('-H', $hostedFeatureHeader) `
        -MaxTimeSec 60
    if ($agShow.HttpCode -eq '200' -and $agShow.Body) {
        $agObj = $agShow.Body | ConvertFrom-Json
        foreach ($idHolder in @(
            $(if ($agObj.PSObject.Properties['instance_identity']) { $agObj.instance_identity } else { $null }),
            $(if ($agObj.PSObject.Properties['versions'] -and $agObj.versions -and $agObj.versions.PSObject.Properties['latest'] -and $agObj.versions.latest -and $agObj.versions.latest.PSObject.Properties['instance_identity']) { $agObj.versions.latest.instance_identity } else { $null }),
            $(if ($lastVersionPollObj -and $lastVersionPollObj.PSObject.Properties['instance_identity']) { $lastVersionPollObj.instance_identity } else { $null })
        )) {
            if ($idHolder) {
                if ($idHolder.PSObject.Properties['principal_id'] -and $idHolder.principal_id) {
                    $hostedPrincipalId = [string]$idHolder.principal_id
                    break
                }
                if ($idHolder.PSObject.Properties['principalId'] -and $idHolder.principalId) {
                    $hostedPrincipalId = [string]$idHolder.principalId
                    break
                }
            }
        }
    }

    Write-Host "`nFoundry VNet Injection, Capability Host, AzBrief Project, 5 Prompt Agents & Hosted Agent completed!" -ForegroundColor Green
    Write-Host "  Foundry Account:    $FoundryAccountName ($FoundryResourceGroup)"
    Write-Host "  Networking:         Selected Networks & Private Endpoints (defaultAction=Deny, allowedIps=$($effectiveAllowedIps -join ', '))"
    Write-Host "  Private Endpoint:   $PrivateEndpointName (DNS Zones linked to '$VnetName')"
    Write-Host "  VNet Injection:     $VnetName / $AgentSubnetName ($(if ($plannedSubnetCidr) { $plannedSubnetCidr } else { '/27' }), Microsoft.App/environments)"
    Write-Host "  Capability Host:    capabilityHostKind='Agents' (CosmosDB=none, Storage=none, FoundryIQ=none)"
    Write-Host "  AzBrief Endpoint:   $azBriefProjectEndpoint"
    Write-Host "  Model Deployment:   $ModelDeployment"
    Write-Host "  Prompt Agents:      $coordinatorAgent, $resourceGraphAgent, $azureApiAgent, $reportWriterAgent, $qualityReviewerAgent"
    Write-Host "  Hosted Agent:       $HostedAgentName (version=$hostedVersion, status=active, state=enabled)"
    if ($hostedPrincipalId) {
        Write-Host "  Hosted Principal:   $hostedPrincipalId"
    }
    if ($backupPath) {
        Write-Host "  Snapshot Backup:    $backupPath"
    }

    $pidDisplay = if ($hostedPrincipalId) { $hostedPrincipalId } else { '<Hosted Agent instance_identity.principal_id from Foundry Portal>' }
    Write-Host "`n[Next Step for KT RBAC Administrator]" -ForegroundColor Yellow
    Write-Host "  1. Hosted Agent principal '$pidDisplay':"
    Write-Host "     - Grant 'Azure AI User' (53ca6127-db72-4b80-b1b0-d745d6d5456d) on '$accountResourceId'"
    Write-Host "     - Grant 'Reader' (acdd72a7-3385-48ef-bd42-f606fba81ae7) on target subscriptions ($($TargetSubscriptionIds -join ', '))"
    Write-Host "  2. App Service UAMI 'umi-az01-stg-cloudwiz-msp-azbrief-01':"
    Write-Host "     - Grant 'Azure AI User' (53ca6127-db72-4b80-b1b0-d745d6d5456d) on '$accountResourceId'"
    if ((Get-SafeCount $existingRoleAssignments) -gt 0) {
        Write-Host "  3. Previously recorded principals on '$FoundryAccountName' before recreation (re-grant if still needed):"
        foreach ($ra in $existingRoleAssignments) {
            Write-Host "     * principalId=$($ra.principalId) ($($ra.principalType)) -> role=$($ra.roleDefinitionName)"
        }
    }
} finally {
    foreach ($tf in $tempFiles) {
        Remove-Item -LiteralPath $tf -Force -ErrorAction SilentlyContinue
    }
}
