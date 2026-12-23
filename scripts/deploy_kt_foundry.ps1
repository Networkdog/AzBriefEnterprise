#Requires -Version 5.1
<#
.SYNOPSIS
    Provisions the AzBrief Foundry project, 5 Specialist Prompt Agents, and Hosted Agent on KT's shared Foundry account.

.DESCRIPTION
    Designed for KT CloudWiz MSP shared hosting (sub-az01-og084902-stg-cloudwiz / 85917d52-02ad-493b-a2f7-d6180b0750aa):
      1. Verifies Azure CLI & azd authentication and selects the target subscription.
      2. Locates the shared Foundry account (aif-az01-stg-cloudwiz-msp-01 in rg-az01-og084902-stg-cloudwiz-msp-ai-01)
         and idempotently creates the AzBrief-dedicated project (proj-az01-stg-cloudwiz-msp-azbrief-01) with zero ACR/capabilityHost.
      3. Inspects Private Link DNS resolution before data-plane calls when publicNetworkAccess is Disabled.
      4. Discovers or validates the chat/responses model deployment on the shared Foundry account.
      5. Provisions and verifies all 5 Specialist Prompt Agents via scripts.provision_foundry_agents.
      6. Seeds .azure/<AzdEnvironment>/.env and deploys azbrief-analysis-hosted via scripts/deploy_hosted_agent.ps1.
      7. Prints exact RBAC handoff commands for both the Hosted Agent instance identity and App Service UAMI.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$ConfigPath = '',
    [string]$SubscriptionId = '85917d52-02ad-493b-a2f7-d6180b0750aa',
    [string]$FoundryAccountResourceGroup = 'rg-az01-og084902-stg-cloudwiz-msp-ai-01',
    [string]$FoundryAccountName = 'aif-az01-stg-cloudwiz-msp-01',
    [string]$FoundryProjectName = 'proj-az01-stg-cloudwiz-msp-azbrief-01',
    [string]$HostedAgentName = 'azbrief-analysis-hosted',
    [string]$ModelDeployment = '',
    [ValidateSet('managed_mcp', 'hosted')]
    [string]$CoordinatorLearnTransport = 'managed_mcp',
    [string]$AzdEnvironment = 'kt-stg',
    [string[]]$TargetSubscriptionIds = @(),
    [switch]$ProjectOnly,
    [switch]$PromptsOnly,
    [switch]$SkipTests,
    [switch]$AllowDirtyRuntime,
    [string]$FromPackage = '',
    [switch]$RunSmokeTest,
    [string]$SmokeUpdateUrl = ''
)

Set-StrictMode -Off
$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $repoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    $venvPython = Join-Path $repoRoot '.venv/bin/python'
}
if (-not (Test-Path -LiteralPath $venvPython)) {
    throw "Virtual environment Python not found under '$repoRoot\.venv'. Create .venv and install requirements.txt first."
}
$venvBinDir = Split-Path -Parent $venvPython
if ($venvBinDir -and (Test-Path -LiteralPath $venvBinDir -PathType Container)) {
    $env:PATH = "$venvBinDir$([System.IO.Path]::PathSeparator)$env:PATH"
}

function Write-Step([string]$Message) {
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Invoke-AzJson {
    $allowFailure = $args -contains '-AllowFailure'
    $cleanArgs = @($args | Where-Object { $_ -ne '-AllowFailure' })
    $errFile = [System.IO.Path]::GetTempFileName()
    $prevPref = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $stdout = & az @cleanArgs -o json 2>$errFile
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
    if ($null -eq $stdout) { return $null }
    $txt = ($stdout -join "`n").Trim()
    if ([string]::IsNullOrWhiteSpace($txt)) { return $null }
    return ($txt | ConvertFrom-Json) | ForEach-Object { $_ }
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

if (-not $ConfigPath) {
    $defaultCfg = Join-Path $repoRoot 'infra\appservice\deploy.config.json'
    if (-not (Test-Path -LiteralPath $defaultCfg)) {
        $defaultCfg = Join-Path $repoRoot 'infra\appservice\deploy.config.example.json'
    }
    if (Test-Path -LiteralPath $defaultCfg) { $ConfigPath = $defaultCfg }
}

if ($ConfigPath -and (Test-Path -LiteralPath $ConfigPath)) {
    $cfg = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
    if (-not $PSBoundParameters.ContainsKey('SubscriptionId') -and $cfg.PSObject.Properties['subscriptionId'] -and $cfg.subscriptionId) {
        $SubscriptionId = [string]$cfg.subscriptionId
    }
    if ($cfg.PSObject.Properties['foundryEndpoint'] -and $cfg.foundryEndpoint -match '^https://([^./]+)\.services\.ai\.azure\.com/api/projects/([^/?#]+)') {
        if (-not $PSBoundParameters.ContainsKey('FoundryAccountName')) { $FoundryAccountName = $Matches[1] }
        if (-not $PSBoundParameters.ContainsKey('FoundryProjectName')) { $FoundryProjectName = $Matches[2] }
    }
    if (-not $PSBoundParameters.ContainsKey('HostedAgentName') -and $cfg.PSObject.Properties['foundryAgentName'] -and $cfg.foundryAgentName) {
        $HostedAgentName = [string]$cfg.foundryAgentName
    }
    if (-not $PSBoundParameters.ContainsKey('TargetSubscriptionIds') -and $cfg.PSObject.Properties['targetSubscriptionIds'] -and $cfg.targetSubscriptionIds) {
        $TargetSubscriptionIds = @($cfg.targetSubscriptionIds | ForEach-Object { [string]$_ } | Where-Object { $_ })
    }
}

$tempFiles = [System.Collections.Generic.List[string]]::new()
function New-TempJsonFile([object]$Payload) {
    $p = [System.IO.Path]::GetTempFileName()
    $tempFiles.Add($p)
    [System.IO.File]::WriteAllText($p, ($Payload | ConvertTo-Json -Depth 10 -Compress), [System.Text.UTF8Encoding]::new($false))
    return $p
}

try {
    $env:AZBRIEF_SKIP_DOTENV = '1'

    Write-Step "Checking Azure CLI login and selecting subscription '$SubscriptionId'"
    if ($SubscriptionId) {
        & az account set --subscription $SubscriptionId
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to select subscription '$SubscriptionId'. Run 'az login' first."
        }
    }
    $acctCtx = Invoke-AzJson account show
    $SubscriptionId = [string]$acctCtx.id
    $tenantId = [string]$acctCtx.tenantId
    $TargetSubscriptionIds = @($TargetSubscriptionIds | Where-Object { $_ })
    if (@($TargetSubscriptionIds).Count -eq 0) {
        $TargetSubscriptionIds = @($SubscriptionId)
    }
    Write-Host "    Tenant:       $tenantId"
    Write-Host "    Subscription: $($acctCtx.name) ($SubscriptionId)"

    Write-Step "Inspecting shared Microsoft Foundry account '$FoundryAccountName'"
    $fdAcct = Invoke-AzJson cognitiveservices account show -g $FoundryAccountResourceGroup -n $FoundryAccountName -AllowFailure
    if (-not $fdAcct) {
        $foundList = @((Invoke-AzJson resource list --resource-type 'Microsoft.CognitiveServices/accounts' -AllowFailure) | Where-Object { $_ -and $_.name -ieq $FoundryAccountName })
        if (@($foundList).Count -eq 0) {
            throw "Shared Foundry account '$FoundryAccountName' was not found in subscription '$SubscriptionId'."
        }
        $FoundryAccountResourceGroup = [string]$foundList[0].resourceGroup
        $fdAcct = Invoke-AzJson cognitiveservices account show -g $FoundryAccountResourceGroup -n $FoundryAccountName
    }

    $fdAccountId = [string]$fdAcct.id
    $fdLocation = [string]$fdAcct.location
    $fdPna = [string]$fdAcct.properties.publicNetworkAccess
    $fdDefaultAct = if ($fdAcct.properties.networkAcls -and $fdAcct.properties.networkAcls.defaultAction) { [string]$fdAcct.properties.networkAcls.defaultAction } else { 'Allow' }
    $fdHasNetInjection = ($null -ne $fdAcct.properties.networkInjections -and @($fdAcct.properties.networkInjections | Where-Object { $null -ne $_ }).Count -gt 0)
    Write-Host "    Resource ID:  $fdAccountId"
    Write-Host "    Location:     $fdLocation"
    Write-Host "    PublicAccess: $fdPna (defaultAction=$fdDefaultAct)"
    Write-Host "    AgentEgress:  $(if ($fdHasNetInjection) { 'VNet-Injected / Managed VNet' } else { 'Public Egress (networkInjections=null)' })"
    if (-not $fdHasNetInjection -and ($fdPna -ieq 'Disabled' -or $fdDefaultAct -ieq 'Deny')) {
        Write-Warning (
            "Foundry account '$FoundryAccountName' was created with networkInjections=null (Public Egress for Hosted Agents) " +
            "while publicNetworkAccess=$fdPna / defaultAction=$fdDefaultAct. Hosted Agents calling Prompt Agents on this same account " +
            "will receive '403 Access denied due to Virtual Network/Firewall rules' at runtime unless the Foundry account either " +
            "(a) was provisioned with Managed VNet / BYO VNet networkInjections, or (b) permits Hosted Agent egress on networkAcls."
        )
    }

    $projectArmId = "$fdAccountId/projects/$FoundryProjectName"
    $projectEndpoint = "https://$FoundryAccountName.services.ai.azure.com/api/projects/$FoundryProjectName"
    $projectApiUrl = "https://management.azure.com$projectArmId`?api-version=2025-04-01-preview"

    Write-Step "Ensuring AzBrief Foundry project '$FoundryProjectName' exists under '$FoundryAccountName'"
    $existingProj = Invoke-AzJson rest --method get --url $projectApiUrl -AllowFailure
    if ($existingProj -and $existingProj.id) {
        Write-Host "    Project already exists: $($existingProj.id)"
    } elseif ($PSCmdlet.ShouldProcess($projectArmId, "Create Microsoft Foundry project '$FoundryProjectName'")) {
        $aiRg = Invoke-AzJson group show -n $FoundryAccountResourceGroup -AllowFailure
        $projTags = @{}
        if ($aiRg -and $aiRg.tags) {
            foreach ($tp in $aiRg.tags.PSObject.Properties) {
                if (-not $tp.Name.StartsWith('hidden-', [System.StringComparison]::OrdinalIgnoreCase)) {
                    $projTags[$tp.Name] = [string]$tp.Value
                }
            }
        }
        $projTags['Application'] = 'azbrief'
        if ($projTags.ContainsKey('Name')) { $projTags['Name'] = $FoundryProjectName }

        $bodyFile = New-TempJsonFile @{
            kind       = 'AIServices'
            location   = $fdLocation
            tags       = $projTags
            identity   = @{ type = 'SystemAssigned' }
            properties = @{
                displayName = 'AzBrief Enterprise'
                description = 'Azure Update Intelligence Agent project on KT shared Foundry'
            }
        }
        $createdProj = Invoke-AzJson rest --method put --url $projectApiUrl --body "@$bodyFile"
        Write-Host "    Created Foundry project: $($createdProj.id)"
    }

    Write-Host "    Project Endpoint: $projectEndpoint"
    if ($ProjectOnly) {
        Write-Host "`nProject-only check/creation completed." -ForegroundColor Green
        return
    }

    $fdHost = "$FoundryAccountName.services.ai.azure.com"
    if ($fdPna -ieq 'Disabled') {
        Write-Step "Checking Private Link DNS resolution for '$fdHost' (publicNetworkAccess=Disabled)"
        $resolvedIps = @()
        try {
            $resolvedIps = @([System.Net.Dns]::GetHostAddresses($fdHost) | ForEach-Object { $_.IPAddressToString })
        } catch {
            $resolvedIps = @()
        }
        $hasPrivateIp = @($resolvedIps | Where-Object { Test-PrivateIpAddress $_ }).Count -gt 0
        if (-not $hasPrivateIp) {
            throw (
                "Shared Foundry '$FoundryAccountName' currently has publicNetworkAccess=Disabled while '$fdHost' resolves to [$($resolvedIps -join ', ')].`n" +
                "Run '.\scripts\recreate_kt_foundry.ps1' to configure Selected Networks & Private Endpoints (allowing deployer IPs) and deploy all Prompt + Hosted Agents."
            )
        }
        Write-Host "    Private Link DNS OK: $fdHost -> $($resolvedIps -join ', ')"
    } else {
        Write-Host "    Foundry Networking mode: Selected Networks & Private Endpoints (deploying via allowed IP rules)."
    }

    Write-Step "Resolving model deployment on '$FoundryAccountName'"
    $deployments = @((Invoke-AzJson cognitiveservices account deployment list -g $FoundryAccountResourceGroup -n $FoundryAccountName -AllowFailure) | Where-Object { $null -ne $_ })
    $chatDeployments = @(
        $deployments | Where-Object {
            $_ -and $_.properties -and $_.properties.model -and
            ([string]($_.properties.model.name) -notmatch '(?i)(embedding|whisper|tts|dall-e|ada-002|moderation|rerank)') -and
            ([string]($_.name) -notmatch '(?i)(embedding|whisper|tts|dall-e|rerank)')
        }
    )

    if ([string]::IsNullOrWhiteSpace($ModelDeployment)) {
        if (@($chatDeployments).Count -eq 1) {
            $ModelDeployment = [string]$chatDeployments[0].name
            Write-Host "    Auto-selected single chat model deployment: $ModelDeployment ($($chatDeployments[0].properties.model.name))"
        } elseif (@($chatDeployments).Count -gt 1) {
            $preferred = @(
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
            Write-Host "    Available model deployments on '$FoundryAccountName':"
            foreach ($d in $preferred) {
                Write-Host "      - $($d.name) (model=$($d.properties.model.name), version=$($d.properties.model.version), sku=$($d.sku.name), capacity=$($d.sku.capacity))"
            }
            $defaultPick = [string]$preferred[0].name
            if ([Environment]::UserInteractive -and (-not $env:CI) -and (-not $env:GITHUB_ACTIONS)) {
                $picked = (Read-Host "Select model deployment for AzBrief Prompt Agents [default: $defaultPick]").Trim()
                $ModelDeployment = if ($picked) { $picked } else { $defaultPick }
            } else {
                $ModelDeployment = $defaultPick
                Write-Host "    Selected preferred model deployment: $ModelDeployment"
            }
        } else {
            throw (
                "No chat/responses model deployments were found on '$FoundryAccountName' (rg '$FoundryAccountResourceGroup'). " +
                "Deploy a supported chat model (e.g., gpt-4.1, gpt-4o, or gpt-5 family) onto '$FoundryAccountName' in Foundry Portal or pass -ModelDeployment <name> after creating it."
            )
        }
    } else {
        $matched = @($deployments | Where-Object { $_ -and $_.name -ieq $ModelDeployment })
        if (@($matched).Count -eq 0) {
            Write-Warning "Model deployment '$ModelDeployment' was not listed under '$FoundryAccountName'; proceeding with explicit name."
        } else {
            Write-Host "    Verified model deployment: $($matched[0].name) (model=$($matched[0].properties.model.name))"
        }
    }

    $coordinatorAgent = 'azbrief-coordinator'
    $resourceGraphAgent = 'azbrief-resource-graph'
    $azureApiAgent = 'azbrief-azure-api'
    $reportWriterAgent = 'azbrief-report-writer'
    $qualityReviewerAgent = 'azbrief-quality-reviewer'

    $env:AZURE_TENANT_ID = $tenantId
    $env:AZURE_SUBSCRIPTION_ID = ($TargetSubscriptionIds -join ',')
    $env:FOUNDRY_PROJECT_ENDPOINT = $projectEndpoint
    $env:FOUNDRY_MODEL_DEPLOYMENT = $ModelDeployment
    $env:FOUNDRY_COORDINATOR_LEARN_TRANSPORT = $CoordinatorLearnTransport
    $env:FOUNDRY_COORDINATOR_AGENT_NAME = $coordinatorAgent
    $env:FOUNDRY_RESOURCE_GRAPH_AGENT_NAME = $resourceGraphAgent
    $env:FOUNDRY_AZURE_API_AGENT_NAME = $azureApiAgent
    $env:FOUNDRY_REPORT_WRITER_AGENT_NAME = $reportWriterAgent
    $env:FOUNDRY_QUALITY_REVIEWER_AGENT_NAME = $qualityReviewerAgent
    $env:FOUNDRY_HOSTED_AGENT_NAME = ''

    if ($PSCmdlet.ShouldProcess($projectEndpoint, "Provision 5 Specialist Prompt Agents (model=$ModelDeployment)")) {
        Write-Step "Provisioning 5 Specialist Prompt Agents in '$FoundryProjectName' (model=$ModelDeployment)"
        & $venvPython -m scripts.provision_foundry_agents --model $ModelDeployment
        if ($LASTEXITCODE -ne 0) {
            throw "Provisioning Specialist Prompt Agents failed (exit $LASTEXITCODE). Ensure your user has 'Azure AI User' or 'Azure AI Developer' on '$FoundryAccountName'."
        }

        Write-Step "Verifying 5-agent specialist roster contract (--check)"
        & $venvPython -m scripts.provision_foundry_agents --check --model $ModelDeployment
        if ($LASTEXITCODE -ne 0) {
            throw "Specialist Prompt Agent roster check failed (exit $LASTEXITCODE)."
        }
    }

    if ($PromptsOnly) {
        Write-Host "`nPrompt Agents provisioning completed." -ForegroundColor Green
        return
    }

    Write-Step "Writing azd environment '$AzdEnvironment' (.azure/$AzdEnvironment/.env)"
    $azdRoot = Join-Path $repoRoot '.azure'
    $azdEnvDir = Join-Path $azdRoot $AzdEnvironment
    if ($PSCmdlet.ShouldProcess($azdEnvDir, "Write azd environment configuration")) {
        New-Item -ItemType Directory -Path $azdEnvDir -Force | Out-Null
        $rootCfgPath = Join-Path $azdRoot 'config.json'
        if (-not (Test-Path -LiteralPath $rootCfgPath)) {
            [System.IO.File]::WriteAllText(
                $rootCfgPath,
                (@{ version = 1; defaultEnvironment = $AzdEnvironment } | ConvertTo-Json -Depth 4),
                [System.Text.UTF8Encoding]::new($false)
            )
        }
        $envCfgPath = Join-Path $azdEnvDir 'config.json'
        if (-not (Test-Path -LiteralPath $envCfgPath)) {
            [System.IO.File]::WriteAllText($envCfgPath, '{}', [System.Text.UTF8Encoding]::new($false))
        }

        $dotenvLines = @(
            "AZURE_ENV_NAME=""$AzdEnvironment""",
            "AZURE_LOCATION=""$fdLocation""",
            "AZURE_TENANT_ID=""$tenantId""",
            "AZURE_SUBSCRIPTION_ID=""$($TargetSubscriptionIds -join ',')""",
            "AZURE_RESOURCE_GROUP=""$FoundryAccountResourceGroup""",
            "AZURE_AI_ACCOUNT_NAME=""$FoundryAccountName""",
            "AZURE_AI_PROJECT_NAME=""$FoundryProjectName""",
            "AZURE_AI_PROJECT_ID=""$projectArmId""",
            "AZURE_AI_PROJECT_ENDPOINT=""$projectEndpoint""",
            "AZURE_AI_MODEL_DEPLOYMENT_NAME=""$ModelDeployment""",
            "FOUNDRY_PROJECT_ENDPOINT=""$projectEndpoint""",
            "FOUNDRY_HOSTED_AGENT_NAME=""$HostedAgentName""",
            "FOUNDRY_MODEL_DEPLOYMENT=""$ModelDeployment""",
            "FOUNDRY_COORDINATOR_LEARN_TRANSPORT=""$CoordinatorLearnTransport""",
            "FOUNDRY_COORDINATOR_AGENT_NAME=""$coordinatorAgent""",
            "FOUNDRY_RESOURCE_GRAPH_AGENT_NAME=""$resourceGraphAgent""",
            "FOUNDRY_AZURE_API_AGENT_NAME=""$azureApiAgent""",
            "FOUNDRY_REPORT_WRITER_AGENT_NAME=""$reportWriterAgent""",
            "FOUNDRY_QUALITY_REVIEWER_AGENT_NAME=""$qualityReviewerAgent""",
            "AZBRIEF_PROMPT_COORDINATOR_AGENT_NAME=""$coordinatorAgent""",
            "AZBRIEF_PROMPT_RESOURCE_GRAPH_AGENT_NAME=""$resourceGraphAgent""",
            "AZBRIEF_PROMPT_AZURE_API_AGENT_NAME=""$azureApiAgent""",
            "AZBRIEF_PROMPT_REPORT_WRITER_AGENT_NAME=""$reportWriterAgent""",
            "AZBRIEF_PROMPT_QUALITY_REVIEWER_AGENT_NAME=""$qualityReviewerAgent"""
        )
        [System.IO.File]::WriteAllText(
            (Join-Path $azdEnvDir '.env'),
            (($dotenvLines -join "`n") + "`n"),
            [System.Text.UTF8Encoding]::new($false)
        )
    }

    Write-Step "Deploying Hosted Agent '$HostedAgentName' (codeConfiguration: remote_build, zero ACR/Docker)"
    $deployHostedScript = Join-Path $PSScriptRoot 'deploy_hosted_agent.ps1'
    $hostedParams = @{
        Environment = $AzdEnvironment
        Service     = $HostedAgentName
    }
    if (-not $RunSmokeTest) {
        $hostedParams['SkipSmokeTest'] = $true
    } elseif ($SmokeUpdateUrl) {
        $hostedParams['SmokeUpdateUrl'] = $SmokeUpdateUrl
    }
    if ($SkipTests) {
        $hostedParams['SkipTests'] = $true
    }
    if ($AllowDirtyRuntime) {
        $hostedParams['AllowDirtyRuntime'] = $true
    }
    if ($FromPackage) {
        $hostedParams['FromPackage'] = $FromPackage
    }
    if ($WhatIfPreference) {
        $hostedParams['WhatIf'] = $true
    }
    & $deployHostedScript @hostedParams

    $hostedPrincipalId = ''
    if (-not $WhatIfPreference) {
        $agentJsonRaw = @'
import json, os
from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential

ep = os.environ["FOUNDRY_PROJECT_ENDPOINT"]
name = os.environ.get("FOUNDRY_HOSTED_AGENT_NAME") or "azbrief-analysis-hosted"
with DefaultAzureCredential() as cred, AIProjectClient(endpoint=ep, credential=cred) as client:
    ag = client.agents.get(agent_name=name)
    data = ag.as_dict() if hasattr(ag, "as_dict") else dict(ag)
    ident = data.get("instance_identity") or data.get("identity") or {}
    pid = ident.get("principal_id") or ident.get("principalId") or ""
    print(json.dumps({"principal_id": pid}))
'@ | & $venvPython - 2>$null
        if ($LASTEXITCODE -eq 0 -and $agentJsonRaw) {
            try {
                $parsedIdent = ($agentJsonRaw | Out-String).Trim() | ConvertFrom-Json
                $hostedPrincipalId = [string]$parsedIdent.principal_id
            } catch {
                $hostedPrincipalId = ''
            }
        }
    }

    Write-Host "`nFoundry onboarding completed for '$FoundryProjectName'." -ForegroundColor Green
    Write-Host "  Project Endpoint:  $projectEndpoint"
    Write-Host "  Prompt Agents:     $coordinatorAgent, $resourceGraphAgent, $azureApiAgent, $reportWriterAgent, $qualityReviewerAgent"
    Write-Host "  Hosted Agent:      $HostedAgentName"
    if ($hostedPrincipalId) {
        Write-Host "  Hosted Principal:  $hostedPrincipalId"
    }
    Write-Host "`n[Next Step for KT RBAC Administrator — Hosted Agent Runtime Permissions]" -ForegroundColor Yellow
    $pidDisplay = if ($hostedPrincipalId) { $hostedPrincipalId } else { '<Hosted Agent instance_identity.principal_id from Foundry Portal>' }
    Write-Host "  1. Grant 'Azure AI User' (53ca6127-db72-4b80-b1b0-d745d6d5456d) to Hosted Agent principal '$pidDisplay' on '$fdAccountId' (so Hosted Agent can invoke the 5 Prompt Agents)"
    Write-Host "  2. Grant 'Reader' (acdd72a7-3385-48ef-bd42-f606fba81ae7) to Hosted Agent principal '$pidDisplay' on target subscriptions ($($TargetSubscriptionIds -join ', '))"
    Write-Host "  3. After RBAC propagation, verify end-to-end with: .\scripts\deploy_kt_foundry.ps1 -AzdEnvironment $AzdEnvironment -RunSmokeTest"
} finally {
    foreach ($tf in $tempFiles) {
        Remove-Item -LiteralPath $tf -Force -ErrorAction SilentlyContinue
    }
}
