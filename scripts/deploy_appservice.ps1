#requires -Version 7.0
<#
.SYNOPSIS
    One-shot deployment of AzBrief Enterprise to Azure App Service.

.DESCRIPTION
    Assumes a shared Linux App Service Plan, Storage Account, Key Vault (RBAC) and Microsoft
    Foundry account/project already exist. In one run it:

      1. validates the parameter file and the Azure CLI session
      2. (optional) creates the Entra app registration used for Admin / Archive sign-in
      3. creates the API key secret on first deployment (or when -RotateApiKey is given)
      4. deploys infra/appservice/main.bicep (identity, web app, Easy Auth, role assignments,
         blob container, Key Vault secrets)
      5. (optional) provisions the Foundry Prompt Agents and deploys the Hosted Agent
      6. builds the zip package (src + vendored Linux wheels + startup.sh + triggered WebJob)
         and zip-deploys it (no server-side build)
      7. verifies /health, the WebJob registration, and that browser and API-key paths are
         protected the way the template intends

    Re-running it is safe: secrets are only written when new, and the infrastructure and
    package steps are idempotent. Use -SkipInfrastructure for a code-only redeploy.

.EXAMPLE
    ./scripts/deploy_appservice.ps1 -ResourceGroup rg-azbrief -ParametersFile ./infra/appservice/main.parameters.json

.EXAMPLE
    ./scripts/deploy_appservice.ps1 -ResourceGroup rg-azbrief -ParametersFile ./main.parameters.json `
        -CreateAdminEntraApp -ProvisionFoundryAgents -DeployHostedAgent -RunDispatcherOnce

.NOTES
    Grant Microsoft Graph Mail.Send (scoped via Exchange Online Application RBAC to the sender
    mailbox) to the managed identity before setting `enableMail=true`.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ResourceGroup,

    [string]$SubscriptionId = $env:AZURE_SUBSCRIPTION_ID,

    [string]$ParametersFile = "",

    [string]$Location = "",

    [string]$DeploymentName = "",

    [switch]$CreateResourceGroup,

    [switch]$WhatIfOnly,

    [switch]$SkipInfrastructure,

    [switch]$SkipPreflight,

    [switch]$InfrastructureOnly,

    [switch]$AllowCurrentClientIp,

    [string[]]$ExtraAllowedIpRanges = @(),

    [string[]]$ExtraAllowedSubnetIds = @(),

    [switch]$RotateApiKey,

    [switch]$CreateAdminEntraApp,

    [SecureString]$AdminEntraClientSecret,

    [switch]$ProvisionFoundryAgents,

    [string]$FoundryModelDeployment = "",

    [switch]$DeployHostedAgent,

    [string]$HostedAgentEnvironment = "hosted-dev",

    [switch]$AllowDirtyHostedRuntime,

    [string]$DispatcherSchedule = "0 */5 * * * *",

    [string]$PackagePath = "",

    [switch]$UseExistingPackage,

    [switch]$SkipSmokeTest,

    [switch]$RunDispatcherOnce,

    [ValidateRange(60, 3600)]
    [int]$HealthTimeoutSeconds = 600
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$bicepPath = Join-Path $repoRoot "infra/appservice/main.bicep"
$defaultParametersPath = Join-Path $repoRoot "infra/appservice/main.parameters.json"
$webApiVersion = "2023-12-01"
$webJobName = "azbrief-digest-dispatcher"

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Invoke-Az {
    param(
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [switch]$Json,
        [switch]$AllowFailure
    )

    $allArguments = @($Arguments) + @("--only-show-errors")
    if ($Json) { $allArguments += @("--output", "json") }
    $output = & az @allArguments
    if ($LASTEXITCODE -ne 0) {
        if ($AllowFailure) { return $null }
        throw "az $($Arguments[0..([Math]::Min(3, $Arguments.Count - 1))] -join ' ') failed with exit code $LASTEXITCODE"
    }
    if (-not $Json) { return $output }
    $text = ($output -join "`n").Trim()
    if (-not $text) { return $null }
    return $text | ConvertFrom-Json -Depth 100
}

function ConvertTo-PlainText {
    param([SecureString]$Value)
    return [System.Net.NetworkCredential]::new("", $Value).Password
}

function New-RandomSecret {
    param([int]$ByteCount = 32)
    $bytes = [byte[]]::new($ByteCount)
    [System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
    return [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

function Get-ParameterValue {
    param($Parameters, [string]$Name, $Default = $null)
    $property = $Parameters.PSObject.Properties[$Name]
    if ($null -eq $property) { return $Default }
    $value = $property.Value.PSObject.Properties["value"]
    if ($null -eq $value -or $null -eq $value.Value) { return $Default }
    return $value.Value
}

function Assert-NoPlaceholders {
    param($Parameters, [string]$Source)
    foreach ($property in $Parameters.PSObject.Properties) {
        $value = $property.Value.PSObject.Properties["value"]
        if ($null -eq $value) { continue }
        if ($value.Value -is [string] -and $value.Value -match "<[^>]+>") {
            throw "$Source still contains the placeholder '$($value.Value)' for '$($property.Name)'."
        }
    }
}

function Test-ArmResource {
    param([string]$ResourceId, [string]$ApiVersion)
    $result = & az rest --method get --url "https://management.azure.com$($ResourceId)?api-version=$ApiVersion" --only-show-errors 2>$null
    return $LASTEXITCODE -eq 0
}

function Get-PythonCommand {
    foreach ($candidate in @(
            (Join-Path $repoRoot ".venv/Scripts/python.exe"),
            (Join-Path $repoRoot ".venv/bin/python")
        )) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    throw "Python was not found. Activate the project virtual environment first."
}

function Write-SecretParametersFile {
    param([hashtable]$Values)
    $path = Join-Path ([System.IO.Path]::GetTempPath()) "azbrief-secrets-$([guid]::NewGuid().ToString('N')).json"
    $parameters = [ordered]@{}
    foreach ($key in $Values.Keys) { $parameters[$key] = @{ value = $Values[$key] } }
    $document = [ordered]@{
        '$schema'      = "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#"
        contentVersion = "1.0.0.0"
        parameters     = $parameters
    }
    $document | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $path -Encoding utf8NoBOM
    if (-not $IsWindows) { & chmod 600 $path }
    return $path
}

# ── 1. Preflight ─────────────────────────────────────────────────────────────

Write-Step "Preflight"
if (-not (Get-Command az -ErrorAction SilentlyContinue)) { throw "Azure CLI (az) is required." }

$account = Invoke-Az -Arguments @("account", "show") -Json -AllowFailure
if (-not $account) { throw "Not signed in. Run 'az login' first." }
if ($SubscriptionId -and $account.id -ne $SubscriptionId) {
    Invoke-Az -Arguments @("account", "set", "--subscription", $SubscriptionId) | Out-Null
    $account = Invoke-Az -Arguments @("account", "show") -Json
}
$SubscriptionId = $account.id
Write-Host "Subscription: $($account.name) ($SubscriptionId)  Tenant: $($account.tenantId)"

if (-not $ParametersFile) { $ParametersFile = $defaultParametersPath }
if (-not $SkipInfrastructure) {
    if (-not (Test-Path -LiteralPath $ParametersFile -PathType Leaf)) {
        throw "Parameters file '$ParametersFile' was not found. Copy infra/appservice/main.parameters.example.json to main.parameters.json and fill it in."
    }
}
$parameterDocument = if (Test-Path -LiteralPath $ParametersFile -PathType Leaf) {
    Get-Content -LiteralPath $ParametersFile -Raw | ConvertFrom-Json -Depth 100
}
else { $null }
$parameters = if ($parameterDocument) { $parameterDocument.parameters } else { $null }
if ($parameters -and -not $SkipInfrastructure) { Assert-NoPlaceholders -Parameters $parameters -Source $ParametersFile }

$pythonCommand = Get-PythonCommand
# Deployment settings come from the parameters file and this script, never from a developer's
# local .env (which would silently redirect provisioning to another Foundry project).
$env:AZBRIEF_SKIP_DOTENV = "1"

$runtimeExtraIps = [System.Collections.Generic.List[string]]::new()
foreach ($ip in $ExtraAllowedIpRanges) {
    if (-not [string]::IsNullOrWhiteSpace($ip)) { $runtimeExtraIps.Add($ip.Trim()) }
}
if ($AllowCurrentClientIp) {
    $detectedIp = (Invoke-RestMethod -Uri "https://api.ipify.org" -TimeoutSec 15).ToString().Trim()
    if (-not $detectedIp) { throw "Could not detect current public IPv4 address for -AllowCurrentClientIp." }
    $cidr = if ($detectedIp.Contains("/")) { $detectedIp } else { "$detectedIp/32" }
    if (-not $runtimeExtraIps.Contains($cidr)) { $runtimeExtraIps.Add($cidr) }
    Write-Host "Added caller IP '$cidr' to runtime allow-list override."
}

if (-not $SkipInfrastructure -and -not $SkipPreflight) {
    Write-Step "Running read-only App Service preflight (VNet subnets, Linux Plan, Key Vault RBAC, Foundry)"
    $preflightArgs = @("-m", "scripts.preflight_appservice", "--parameters-file", $ParametersFile, "--live")
    foreach ($ip in $runtimeExtraIps) { $preflightArgs += @("--extra-ip", $ip) }
    foreach ($subnetId in $ExtraAllowedSubnetIds) {
        if (-not [string]::IsNullOrWhiteSpace($subnetId)) {
            $preflightArgs += @("--extra-subnet-id", $subnetId.Trim())
        }
    }
    Push-Location $repoRoot
    try {
        & $pythonCommand @preflightArgs
        if ($LASTEXITCODE -ne 0) { throw "App Service preflight failed with exit code $LASTEXITCODE." }
    }
    finally { Pop-Location }
}

$groupExists = ((Invoke-Az -Arguments @("group", "exists", "--name", $ResourceGroup)) -join "") -eq "true"
if (-not $groupExists) {
    if (-not $CreateResourceGroup) {
        throw "Resource group '$ResourceGroup' does not exist. Create it or pass -CreateResourceGroup -Location <region>."
    }
    if (-not $Location) { throw "-Location is required with -CreateResourceGroup." }
    Write-Host "Creating resource group $ResourceGroup in $Location"
    Invoke-Az -Arguments @("group", "create", "--name", $ResourceGroup, "--location", $Location) | Out-Null
}

$webAppName = ""
$webHost = ""

if (-not $SkipInfrastructure) {
    $keyVaultId = [string](Get-ParameterValue $parameters "keyVaultResourceId")
    if (-not $keyVaultId) { throw "keyVaultResourceId is missing from $ParametersFile." }
    $apiKeySecretName = [string](Get-ParameterValue $parameters "apiKeySecretName" "azbrief-api-key")
    $adminClientId = [string](Get-ParameterValue $parameters "adminEntraClientId" "")
    $configuredWebAppName = [string](Get-ParameterValue $parameters "webAppName" "")
    $secretOverrides = @{}

    # ── 2. Entra app registration for browser sign-in ───────────────────────
    if ($CreateAdminEntraApp) {
        if (-not $configuredWebAppName) {
            throw "-CreateAdminEntraApp needs an explicit webAppName in $ParametersFile so the redirect URI is known."
        }
        if ($adminClientId) { throw "adminEntraClientId is already set in $ParametersFile; remove it or drop -CreateAdminEntraApp." }
        Write-Step "Creating the Entra app registration for Admin / Archive sign-in"
        $redirect = "https://$configuredWebAppName.azurewebsites.net/.auth/login/aad/callback"
        $app = Invoke-Az -Arguments @(
            "ad", "app", "create",
            "--display-name", "AzBrief Admin ($configuredWebAppName)",
            "--sign-in-audience", "AzureADMyOrg",
            "--web-redirect-uris", $redirect,
            "--enable-id-token-issuance", "true"
        ) -Json
        $adminClientId = $app.appId
        $credential = Invoke-Az -Arguments @(
            "ad", "app", "credential", "reset",
            "--id", $adminClientId,
            "--display-name", "azbrief-easyauth",
            "--years", "1"
        ) -Json
        $secretOverrides["adminEntraClientId"] = $adminClientId
        $secretOverrides["adminEntraClientSecret"] = [string]$credential.password
        Write-Host "Created app registration $adminClientId"
    }
    elseif ($AdminEntraClientSecret) {
        $secretOverrides["adminEntraClientSecret"] = ConvertTo-PlainText $AdminEntraClientSecret
    }
    if ($runtimeExtraIps.Count -gt 0) {
        $existingIps = @(Get-ParameterValue $parameters "allowedIpRanges" @())
        $mergedIps = [System.Collections.Generic.List[string]]::new()
        foreach ($entry in ($existingIps + $runtimeExtraIps)) {
            $trimmed = [string]$entry
            if ($trimmed -and -not $mergedIps.Contains($trimmed)) { $mergedIps.Add($trimmed) }
        }
        $secretOverrides["allowedIpRanges"] = @($mergedIps)
    }
    if ($ExtraAllowedSubnetIds.Count -gt 0) {
        $existingSubnets = @(Get-ParameterValue $parameters "allowedSubnetResourceIds" @())
        $mergedSubnets = [System.Collections.Generic.List[string]]::new()
        foreach ($entry in ($existingSubnets + $ExtraAllowedSubnetIds)) {
            $trimmed = ([string]$entry).Trim()
            if ($trimmed -and -not $mergedSubnets.Contains($trimmed)) { $mergedSubnets.Add($trimmed) }
        }
        $secretOverrides["allowedSubnetResourceIds"] = @($mergedSubnets)
    }

    # ── 3. API key ──────────────────────────────────────────────────────────
    # Existence is checked through the management plane so a private-endpoint-only vault works.
    Write-Step "API key secret"
    $secretId = "$keyVaultId/secrets/$apiKeySecretName"
    $secretExists = Test-ArmResource -ResourceId $secretId -ApiVersion "2023-07-01"
    if ($RotateApiKey -or -not $secretExists) {
        $secretOverrides["apiKey"] = New-RandomSecret
        Write-Host "A new API key will be stored in Key Vault secret '$apiKeySecretName'."
    }
    else {
        Write-Host "Keeping the existing API key secret '$apiKeySecretName'."
    }

    # ── 4. Infrastructure ───────────────────────────────────────────────────
    if (-not $DeploymentName) { $DeploymentName = "azbrief-appservice-$(Get-Date -Format yyyyMMddHHmmss)" }
    $secretsFile = ""
    try {
        $deploymentArguments = @("deployment", "group")
        if ($secretOverrides.Count -gt 0) { $secretsFile = Write-SecretParametersFile -Values $secretOverrides }
        $parameterArguments = @("--parameters", "@$ParametersFile")
        if ($secretsFile) { $parameterArguments += @("--parameters", "@$secretsFile") }
        if ($Location) { $parameterArguments += @("--parameters", "location=$Location") }

        if ($WhatIfOnly) {
            Write-Step "What-if (no changes are made)"
            & az @deploymentArguments what-if --resource-group $ResourceGroup --name $DeploymentName `
                --template-file $bicepPath @parameterArguments --only-show-errors
            if ($LASTEXITCODE -ne 0) { throw "what-if failed with exit code $LASTEXITCODE" }
            return
        }

        Write-Step "Deploying infra/appservice/main.bicep"
        $deployment = Invoke-Az -Arguments (@("deployment", "group", "create", "--resource-group", $ResourceGroup,
                "--name", $DeploymentName, "--template-file", $bicepPath) + $parameterArguments) -Json
    }
    finally {
        if ($secretsFile -and (Test-Path -LiteralPath $secretsFile)) { Remove-Item -LiteralPath $secretsFile -Force }
    }

    $outputs = $deployment.properties.outputs
    $webAppName = [string]$outputs.webAppName.value
    $webHost = [string]$outputs.webAppDefaultHostName.value
    $redirectUri = [string]$outputs.entraRedirectUri.value
    $adminClientId = if ($secretOverrides.ContainsKey("adminEntraClientId")) { $secretOverrides["adminEntraClientId"] } else { $adminClientId }
    Write-Host "Web app: $webAppName ($webHost)"

    # Best effort: make sure the Entra app accepts the Easy Auth callback of this host.
    if ($adminClientId) {
        try {
            $registration = Invoke-Az -Arguments @("ad", "app", "show", "--id", $adminClientId) -Json
            $uris = @($registration.web.redirectUris)
            if ($uris -notcontains $redirectUri) {
                Invoke-Az -Arguments (@("ad", "app", "update", "--id", $adminClientId, "--web-redirect-uris") + $uris + @($redirectUri)) | Out-Null
                Write-Host "Added redirect URI $redirectUri"
            }
        }
        catch {
            Write-Warning "Could not update the Entra redirect URIs automatically. Add '$redirectUri' to app $adminClientId manually."
        }
    }
}
else {
    $webAppName = if ($parameters) { [string](Get-ParameterValue $parameters "webAppName" "") } else { "" }
    if (-not $webAppName) {
        $sites = Invoke-Az -Arguments @("webapp", "list", "--resource-group", $ResourceGroup, "--query", "[?tags.application=='azbrief-enterprise' && tags.hosting=='app-service'].{name:name,host:defaultHostName}") -Json
        $sites = @($sites)
        if ($sites.Count -ne 1) { throw "Could not pick one AzBrief web app in '$ResourceGroup'; set webAppName in the parameters file." }
        $webAppName = $sites[0].name
    }
    $site = Invoke-Az -Arguments @("webapp", "show", "--resource-group", $ResourceGroup, "--name", $webAppName) -Json
    $webHost = [string]$site.defaultHostName
}

if ($InfrastructureOnly) {
    Write-Step "Infrastructure deployed (-InfrastructureOnly): skipping the package and verification"
    return
}

# ── 5. Foundry agents (optional) ─────────────────────────────────────────────

if ($ProvisionFoundryAgents) {
    Write-Step "Provisioning the Foundry Prompt Agents"
    if (-not $env:FOUNDRY_PROJECT_ENDPOINT -and $parameters) {
        $foundryAccount = [string](Get-ParameterValue $parameters "foundryAccountResourceId")
        $project = [string](Get-ParameterValue $parameters "foundryProjectName")
        if ($foundryAccount -and $project) {
            $env:FOUNDRY_PROJECT_ENDPOINT = "https://$($foundryAccount.Split('/')[-1]).services.ai.azure.com/api/projects/$project"
        }
    }
    if ($FoundryModelDeployment) {
        $env:FOUNDRY_MODEL_DEPLOYMENT = $FoundryModelDeployment
    }
    elseif (-not $env:FOUNDRY_MODEL_DEPLOYMENT -and $parameters) {
        $env:FOUNDRY_MODEL_DEPLOYMENT = [string](Get-ParameterValue $parameters "foundryModelDeploymentName" "gpt-4o")
    }
    Push-Location $repoRoot
    try {
        & $pythonCommand -m scripts.provision_foundry_agents
        if ($LASTEXITCODE -ne 0) { throw "provision_foundry_agents failed with exit code $LASTEXITCODE" }
        & $pythonCommand -m scripts.provision_foundry_agents --check
        if ($LASTEXITCODE -ne 0) { throw "The Foundry roster check failed with exit code $LASTEXITCODE" }
    }
    finally { Pop-Location }
}

if ($DeployHostedAgent) {
    Write-Step "Deploying the Foundry Hosted Agent"
    $hostedDeployArgs = @{ Environment = $HostedAgentEnvironment }
    if ($AllowDirtyHostedRuntime) { $hostedDeployArgs["AllowDirtyRuntime"] = $true }
    & (Join-Path $PSScriptRoot "deploy_hosted_agent.ps1") @hostedDeployArgs
    if ($LASTEXITCODE -ne 0) { throw "deploy_hosted_agent.ps1 failed with exit code $LASTEXITCODE" }
}

# ── 7. Package and zip deploy ────────────────────────────────────────────────

$pythonVersion = if ($parameters) { [string](Get-ParameterValue $parameters "pythonVersion" "3.12") } else { "3.12" }
if (-not $PackagePath) { $PackagePath = Join-Path $repoRoot "dist/azbrief-appservice.zip" }
if ($UseExistingPackage) {
    if (-not (Test-Path -LiteralPath $PackagePath -PathType Leaf)) {
        throw "-UseExistingPackage was set, but '$PackagePath' does not exist."
    }
    Write-Step "Reusing existing zip package '$PackagePath'"
}
else {
    Write-Step "Building the zip package (Linux wheels are vendored; there is no server-side build)"
    Push-Location $repoRoot
    try {
        & $pythonCommand -m scripts.package_appservice --output $PackagePath --dispatcher-schedule $DispatcherSchedule `
            --vendor-dependencies --python-version $pythonVersion
        if ($LASTEXITCODE -ne 0) { throw "package_appservice failed with exit code $LASTEXITCODE" }
    }
    finally { Pop-Location }
}

Write-Step "Zip deploying to $webAppName"
# Upload asynchronously and poll ARM /deployments: a large vendored package can outlive the
# ~4 minute front-end timeout of a synchronous deploy, and ARM status avoids client/server clock skew.
$siteDeploymentsUrl = "https://management.azure.com/subscriptions/$SubscriptionId/resourceGroups/$ResourceGroup/providers/Microsoft.Web/sites/$webAppName/deployments?api-version=$webApiVersion"
$beforeDeployments = Invoke-Az -Arguments @("rest", "--method", "get", "--url", $siteDeploymentsUrl) -Json -AllowFailure
$previousDeploymentId = if ($beforeDeployments -and @($beforeDeployments.value).Count -gt 0) {
    [string]$beforeDeployments.value[0].properties.id
} else { "" }

Invoke-Az -Arguments @("webapp", "deploy", "--resource-group", $ResourceGroup, "--name", $webAppName,
    "--src-path", $PackagePath, "--type", "zip", "--clean", "true", "--restart", "true",
    "--async", "true", "--track-status", "false") | Out-Null

$buildDeadline = (Get-Date).AddMinutes(20)
$buildState = ""
while ((Get-Date) -lt $buildDeadline) {
    Start-Sleep -Seconds 10
    $currentDeployments = Invoke-Az -Arguments @("rest", "--method", "get", "--url", $siteDeploymentsUrl) -Json -AllowFailure
    if (-not $currentDeployments -or @($currentDeployments.value).Count -eq 0) { continue }
    $latest = $currentDeployments.value[0].properties
    if ($previousDeploymentId -and [string]$latest.id -eq $previousDeploymentId) { continue }
    # Kudu DeployStatus: 4 = Success, 3 = Failed
    if ([int]$latest.status -eq 4) { $buildState = "succeeded"; break }
    if ([int]$latest.status -eq 3) { $buildState = "failed"; break }
}
if ($buildState -ne "succeeded") {
    throw "The zip deployment did not complete successfully (state: '$(if ($buildState) { $buildState } else { 'timed out' })'). Inspect: az webapp log deployment show -g $ResourceGroup -n $webAppName"
}
Write-Host "Zip deployment succeeded (deployment id: $($latest.id))."

# ── 8. Verification ──────────────────────────────────────────────────────────

if (-not $SkipSmokeTest) {
    Write-Step "Verifying the deployment"
    $baseUrl = "https://$webHost"
    $deadline = (Get-Date).AddSeconds($HealthTimeoutSeconds)
    $healthy = $false
    while ((Get-Date) -lt $deadline) {
        try {
            $response = Invoke-WebRequest -Uri "$baseUrl/health" -TimeoutSec 20 -SkipHttpErrorCheck
            if ($response.StatusCode -eq 200) {
                $health = $response.Content | ConvertFrom-Json
                Write-Host "/health -> 200 status=$($health.status)"
                if ($health.status -ne "healthy") {
                    Write-Warning "The app is up but reports '$($health.status)'. Check the Hosted Agent settings and the managed identity."
                }
                $healthy = $true
                break
            }
        }
        catch { Write-Verbose $_.Exception.Message }
        Start-Sleep -Seconds 10
    }
    if (-not $healthy) { throw "$baseUrl/health did not return 200 within $HealthTimeoutSeconds seconds. Inspect: az webapp log tail -g $ResourceGroup -n $webAppName" }

    $siteId = "/subscriptions/$SubscriptionId/resourceGroups/$ResourceGroup/providers/Microsoft.Web/sites/$webAppName"
    $siteState = Invoke-Az -Arguments @("rest", "--method", "get", "--url",
        "https://management.azure.com$($siteId)?api-version=$webApiVersion") -Json
    $siteConfig = Invoke-Az -Arguments @("rest", "--method", "get", "--url",
        "https://management.azure.com$siteId/config/web?api-version=$webApiVersion") -Json
    Write-Host ("Network posture: publicNetworkAccess={0}, vnetSubnet={1}, vnetRouteAll={2}, defaultAction={3}" -f `
        $siteState.properties.publicNetworkAccess, `
        ([bool]$siteState.properties.virtualNetworkSubnetId), `
        $siteState.properties.vnetRouteAllEnabled, `
        $siteConfig.properties.ipSecurityRestrictionsDefaultAction)

    $jobs = Invoke-Az -Arguments @("rest", "--method", "get", "--url",
        "https://management.azure.com$siteId/triggeredwebjobs?api-version=$webApiVersion") -Json
    $job = @($jobs.value) | Where-Object { $_.name -like "*$webJobName" } | Select-Object -First 1
    if (-not $job) { throw "The triggered WebJob '$webJobName' is not registered on $webAppName." }
    Write-Host "WebJob '$webJobName' registered; schedule = $($job.properties.settings.schedule)"

    # The API-key surfaces must not be swallowed by the sign-in redirect, and the browser
    # surfaces must demand it (or be switched off).
    # PowerShell 7 throws on an unfollowed redirect, so read the status from the exception too.
    function Get-ProbeStatus([string]$Uri) {
        try {
            return [int](Invoke-WebRequest -Uri $Uri -MaximumRedirection 0 -SkipHttpErrorCheck -TimeoutSec 30).StatusCode
        }
        catch {
            if ($_.Exception.PSObject.Properties["Response"] -and $null -ne $_.Exception.Response) {
                return [int]$_.Exception.Response.StatusCode
            }
            $handler = [System.Net.Http.HttpClientHandler]::new()
            $handler.AllowAutoRedirect = $false
            $client = [System.Net.Http.HttpClient]::new($handler)
            try {
                $client.Timeout = [TimeSpan]::FromSeconds(30)
                $resp = $client.GetAsync($Uri).GetAwaiter().GetResult()
                return [int]$resp.StatusCode
            }
            finally {
                $client.Dispose()
                $handler.Dispose()
            }
        }
    }
    $apiStatus = Get-ProbeStatus "$baseUrl/api/analyze"
    if ($apiStatus -in 301, 302, 307) {
        throw "/api/analyze redirects to a sign-in page. Easy Auth excludedPaths do not cover API-key callers."
    }
    Write-Host "/api/analyze without a key -> $apiStatus (expected 401/403/405)"
    $adminStatus = Get-ProbeStatus "$baseUrl/admin"
    if ($adminStatus -eq 200) { throw "/admin answered 200 to an anonymous caller." }
    Write-Host "/admin anonymous -> $adminStatus (expected 302/401/404)"

    if ($RunDispatcherOnce) {
        Write-Host "Starting the dispatcher WebJob once"
        Invoke-Az -Arguments @("rest", "--method", "post", "--url",
            "https://management.azure.com$siteId/triggeredwebjobs/$webJobName/run?api-version=$webApiVersion") | Out-Null
        Write-Host "Follow it with: az webapp log tail -g $ResourceGroup -n $webAppName"
    }
}

Write-Step "Done"
[pscustomobject]@{
    WebApp         = $webAppName
    Url            = "https://$webHost"
    Admin          = "https://$webHost/admin"
    Archive        = "https://$webHost/archive"
    WebJob         = $webJobName
    Package        = $PackagePath
    NextSteps      = @(
        "Grant the Hosted Agent instance identity (azd ai agent show -> instance_identity.principal_id) 'Azure AI User' on the Foundry account (it calls the Prompt Agents) and its tenant/subscription evidence roles (Reader; Billing Reader if needed).",
        "Grant Microsoft Graph Mail.Send (scoped via Exchange Online Application RBAC to the sender mailbox) to the web app managed identity, then redeploy with enableMail=true."
    )
}
