#requires -Version 7.0
<#
.SYNOPSIS
    Provision or update the shared App Service platform foundation for dev/POC testing.

.DESCRIPTION
    In KT production, the VNet, subnets, shared Linux App Service Plan, shared Storage Account,
    shared Key Vault, Private Endpoints, Private DNS zones, and Microsoft Foundry already exist.
    This script deploys `infra/appservice/platform.bicep` into a dev/POC resource group so
    developers can stand up an identical private-endpoint + VNet-integrated + SelectedNetworks
    testbed in their own Azure subscription and optionally emit a ready-to-use parameters file
    for `scripts/deploy_appservice.ps1`.

.EXAMPLE
    ./scripts/provision_appservice_platform.ps1 -ResourceGroup RG-AZBRIEF-APPSVC -Location koreacentral `
        -FoundryAccountResourceId "/subscriptions/.../accounts/aif-msp-common" `
        -FoundryProjectName "proj-default" `
        -WriteParametersFile ./infra/appservice/main.parameters.json
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ResourceGroup,

    [string]$Location = "koreacentral",

    [string]$SubscriptionId = $env:AZURE_SUBSCRIPTION_ID,

    [string]$BaseName = "azbrief",

    [ValidateSet("B1", "B2", "S1", "P0v3", "P1v3")]
    [string]$AppServicePlanSku = "B1",

    [string]$StorageAccountName = "",

    [string]$KeyVaultName = "",

    [string]$FoundryAccountResourceId = "",

    [string]$FoundryProjectName = "proj-default",

    [string]$FoundryModelDeploymentName = "gpt-6-luna",

    [string]$WebAppName = "",

    [string]$AdminEntraClientId = "",

    [string]$AdminAllowedPrincipals = "",

    [string]$WriteParametersFile = "",

    [switch]$WhatIfOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$templatePath = Join-Path $repoRoot "infra/appservice/platform.bicep"

if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    throw "Azure CLI (az) is required."
}

$accountJson = & az account show --only-show-errors --output json
if ($LASTEXITCODE -ne 0) { throw "Run 'az login' before provisioning platform resources." }
$account = $accountJson | ConvertFrom-Json
if ($SubscriptionId -and $account.id -ne $SubscriptionId) {
    & az account set --subscription $SubscriptionId --only-show-errors
    if ($LASTEXITCODE -ne 0) { throw "Failed to select subscription $SubscriptionId." }
}

$exists = (& az group exists --name $ResourceGroup --only-show-errors).Trim()
if ($exists -ne "true") {
    Write-Host "==> Creating resource group '$ResourceGroup' in '$Location'" -ForegroundColor Cyan
    & az group create --name $ResourceGroup --location $Location --only-show-errors | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Failed to create resource group '$ResourceGroup'." }
}

$deployParams = @(
    "baseName=$BaseName",
    "location=$Location",
    "appServicePlanSku=$AppServicePlanSku"
)
if ($StorageAccountName) { $deployParams += "storageAccountName=$StorageAccountName" }
if ($KeyVaultName) { $deployParams += "keyVaultName=$KeyVaultName" }

$deploymentName = "azbrief-platform-$(Get-Date -Format yyyyMMddHHmmss)"
if ($WhatIfOnly) {
    Write-Host "==> Running what-if for infra/appservice/platform.bicep" -ForegroundColor Cyan
    & az deployment group what-if --resource-group $ResourceGroup --name $deploymentName `
        --template-file $templatePath --parameters @deployParams --only-show-errors
    if ($LASTEXITCODE -ne 0) { throw "platform.bicep what-if failed." }
    return
}

Write-Host "==> Deploying shared platform foundation (VNet, subnets, Linux Plan, private Storage & Key Vault)" -ForegroundColor Cyan
$outputJson = & az deployment group create --resource-group $ResourceGroup --name $deploymentName `
    --template-file $templatePath --parameters @deployParams --only-show-errors --output json
if ($LASTEXITCODE -ne 0) { throw "platform.bicep deployment failed." }

$deployment = $outputJson | ConvertFrom-Json -Depth 50
$outputs = $deployment.properties.outputs

$summary = [ordered]@{
    appServicePlanResourceId        = [string]$outputs.appServicePlanResourceId.value
    storageAccountResourceId        = [string]$outputs.storageAccountResourceId.value
    keyVaultResourceId              = [string]$outputs.keyVaultResourceId.value
    appServiceSubnetResourceId      = [string]$outputs.appServiceSubnetResourceId.value
    privateEndpointSubnetResourceId = [string]$outputs.privateEndpointSubnetResourceId.value
    clientSubnetResourceId          = [string]$outputs.clientSubnetResourceId.value
}

if ($WriteParametersFile) {
    if (-not $FoundryAccountResourceId) {
        throw "-FoundryAccountResourceId is required when -WriteParametersFile is specified."
    }
    $paramDoc = [ordered]@{
        '$schema'      = "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#"
        contentVersion = "1.0.0.0"
        parameters     = [ordered]@{
            baseName                       = @{ value = $BaseName }
            webAppName                     = @{ value = $WebAppName }
            location                       = @{ value = $Location }
            appServicePlanResourceId       = @{ value = $summary.appServicePlanResourceId }
            storageAccountResourceId       = @{ value = $summary.storageAccountResourceId }
            keyVaultResourceId             = @{ value = $summary.keyVaultResourceId }
            foundryAccountResourceId       = @{ value = $FoundryAccountResourceId }
            foundryProjectName             = @{ value = $FoundryProjectName }
            foundryHostedAgentName         = @{ value = "$BaseName-analysis-hosted" }
            foundryModelDeploymentName     = @{ value = $FoundryModelDeploymentName }
            pythonVersion                  = @{ value = "3.12" }
            virtualNetworkSubnetResourceId = @{ value = $summary.appServiceSubnetResourceId }
            routeAllOutboundTraffic        = @{ value = $true }
            inboundAccessMode              = @{ value = "SelectedNetworks" }
            allowedSubnetResourceIds       = @{ value = @($summary.clientSubnetResourceId) }
            allowedIpRanges                = @{ value = @() }
            scmUseMainIpRestrictions       = @{ value = $false }
            scheduleCronExpression         = @{ value = "0 2 * * *" }
            adminConfigurationSource       = @{ value = "managed" }
            automaticRunTimesUtc           = @{ value = "[]" }
            runTimeBudgetSeconds           = @{ value = 39600 }
            adminEntraClientId             = @{ value = $AdminEntraClientId }
            adminAllowedPrincipals         = @{ value = $AdminAllowedPrincipals }
            archiveAllowedPrincipals       = @{ value = "" }
            enableMail                     = @{ value = $false }
            emailSenderAddress             = @{ value = "" }
            emailRecipientAddress          = @{ value = "" }
            subscribers                    = @{ value = "" }
        }
    }
    $targetPath = [System.IO.Path]::GetFullPath($WriteParametersFile)
    New-Item -ItemType Directory -Path (Split-Path -Parent $targetPath) -Force | Out-Null
    $paramDoc | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $targetPath -Encoding utf8NoBOM
    Write-Host "Wrote parameters file: $targetPath" -ForegroundColor Green
}

[pscustomobject]$summary
