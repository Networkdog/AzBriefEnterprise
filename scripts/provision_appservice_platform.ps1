#requires -Version 7.0
<#
.SYNOPSIS
    Provision the shared App Service foundation a customer platform team would own, for dev/POC.

.DESCRIPTION
    Deploys `infra/appservice/platform.bicep` (VNet, subnets, Linux App Service Plan, private
    Storage Account and Key Vault with Private Endpoints) into a developer subscription, so that
    `infra/appservice/Deploy-AppService.ps1` runs under the same network rules as at a customer.
    -WriteConfigFile writes the matching configuration for that script.

.EXAMPLE
    ./scripts/provision_appservice_platform.ps1 -ResourceGroup rg-azbrief-platform `
        -WebAppName app-azbrief-dev01 `
        -FoundryEndpoint https://<account>.services.ai.azure.com/api/projects/<project> `
        -WriteConfigFile ./infra/appservice/deploy.config.json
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

    [string]$WebAppName = "",

    [string]$WebAppResourceGroup = "",

    [string]$FoundryEndpoint = "",

    [string]$WriteConfigFile = "",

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

if ($WriteConfigFile) {
    if (-not $WebAppName) { throw "-WebAppName is required with -WriteConfigFile." }
    $config = [ordered]@{
        subscriptionId              = (& az account show --query id --output tsv --only-show-errors).Trim()
        resourceGroup               = if ($WebAppResourceGroup) { $WebAppResourceGroup } else { $ResourceGroup }
        webAppName                  = $WebAppName
        location                    = $Location
        appServicePlan              = $summary.appServicePlanResourceId
        storageAccount              = $summary.storageAccountResourceId
        vnetIntegrationSubnetId     = $summary.appServiceSubnetResourceId
        privateEndpointSubnetId     = $summary.privateEndpointSubnetResourceId
        enableWebAppPrivateEndpoint = $true
        foundryEndpoint             = $FoundryEndpoint
        enableMail                  = $false
    }
    $targetPath = [System.IO.Path]::GetFullPath($WriteConfigFile)
    New-Item -ItemType Directory -Path (Split-Path -Parent $targetPath) -Force | Out-Null
    $config | ConvertTo-Json | Set-Content -LiteralPath $targetPath -Encoding utf8NoBOM
    Write-Host "Wrote $targetPath" -ForegroundColor Green
}

[pscustomobject]$summary
