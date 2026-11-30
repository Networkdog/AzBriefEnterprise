#requires -Version 7.0
<#
.SYNOPSIS
    Bootstrap passwordless GitHub Actions OIDC authentication and repository variables for AzBrief App Service deployment.

.DESCRIPTION
    Configures Azure OIDC (no stored client secrets) so pushes to `main` or `workflow_dispatch` runs of
    `.github/workflows/deploy-appservice.yml` deploy AzBrief Enterprise to the target Azure App Service:
      1. Creates or reuses User-Assigned Managed Identity `id-<WebAppName>-github` in `-ResourceGroup`.
      2. Registers Federated Identity Credentials for `repo:<GitHubRepository>:ref:refs/heads/<Branch>`
         (plus GitHub's immutable OIDC subject prefix when active on the repository).
      3. Grants Website Contributor + Reader on `-ResourceGroup`, subnet-scoped Network Contributor
         on any SelectedNetworks client subnets referenced by the Web App's access restrictions
         (required by ARM when updating `ipSecurityRestrictions` that contain `vnetSubnetResourceId`),
         and Contributor + User Access Administrator when `-AllowInfrastructureProvisioning` is specified.
      4. Sets `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`,
         `AZURE_WEBAPP_NAME`, and `AZURE_LOCATION` repository variables on GitHub when `-ApplyGitHubVariables` is passed.

.EXAMPLE
    ./scripts/setup_github_actions.ps1 `
        -WebAppName app-azbrief-41367 `
        -ResourceGroup RG-AZBRIEF-APPSVC `
        -Location koreacentral `
        -GitHubRepository Networkdog/AzBriefEnterprise `
        -ApplyGitHubVariables
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9-]{1,58}[a-zA-Z0-9]$')]
    [string]$WebAppName,

    [Parameter(Mandatory = $true)]
    [string]$ResourceGroup,

    [string]$Location = "koreacentral",

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[^/\s]+/[^/\s]+$')]
    [string]$GitHubRepository,

    [string]$Branch = "main",

    [string]$SubscriptionId = $env:AZURE_SUBSCRIPTION_ID,

    [string]$OidcSubjectPrefix = "",

    [switch]$AllowInfrastructureProvisioning,

    [switch]$ApplyGitHubVariables
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Resolve-GitHubToken([string]$Repo) {
    if ($env:GH_TOKEN) { return $env:GH_TOKEN }
    if ($env:GITHUB_TOKEN) { return $env:GITHUB_TOKEN }
    if (Get-Command gh -ErrorAction SilentlyContinue) {
        $tok = (& gh auth token 2>$null)
        if ($LASTEXITCODE -eq 0 -and $tok) { return $tok.Trim() }
    }
    if (Get-Command git -ErrorAction SilentlyContinue) {
        $psi = [System.Diagnostics.ProcessStartInfo]::new()
        $psi.FileName = "git"
        $psi.Arguments = "credential fill"
        $psi.RedirectStandardInput = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.UseShellExecute = $false
        $proc = [System.Diagnostics.Process]::Start($psi)
        $proc.StandardInput.Write("protocol=https`nhost=github.com`npath=$Repo.git`n`n")
        $proc.StandardInput.Close()
        $out = $proc.StandardOutput.ReadToEnd()
        $proc.WaitForExit()
        if ($proc.ExitCode -eq 0) {
            foreach ($line in ($out -split "`r?`n")) {
                if ($line -match '^password=(.+)$') { return $Matches[1].Trim() }
            }
        }
    }
    return $null
}

function Set-GitHubRepoVariable([string]$Repo, [string]$Token, [string]$Key, [string]$Value) {
    $headers = @{
        Authorization          = "Bearer $Token"
        Accept                 = "application/vnd.github+json"
        "X-GitHub-Api-Version" = "2022-11-28"
        "User-Agent"           = "azbrief-github-setup"
    }
    $bodyJson = (@{ name = $Key; value = $Value } | ConvertTo-Json -Compress)
    try {
        Invoke-RestMethod -Method Patch -Uri "https://api.github.com/repos/$Repo/actions/variables/$Key" `
            -Headers $headers -ContentType "application/json" -Body $bodyJson | Out-Null
    }
    catch {
        Invoke-RestMethod -Method Post -Uri "https://api.github.com/repos/$Repo/actions/variables" `
            -Headers $headers -ContentType "application/json" -Body $bodyJson | Out-Null
    }
}

if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    throw "Azure CLI (az) is required."
}
if ($SubscriptionId) {
    & az account set --subscription $SubscriptionId --only-show-errors
    if ($LASTEXITCODE -ne 0) { throw "Failed to select subscription $SubscriptionId." }
}
$account = (& az account show --only-show-errors --output json) | ConvertFrom-Json
if (-not $account) { throw "Run 'az login' first." }
$subId = [string]$account.id
$tenantId = [string]$account.tenantId

$ghToken = Resolve-GitHubToken $GitHubRepository
if (-not $OidcSubjectPrefix -and $ghToken) {
    try {
        $oidcCfg = Invoke-RestMethod -Method Get `
            -Uri "https://api.github.com/repos/$GitHubRepository/actions/oidc/customization/sub" `
            -Headers @{
                Authorization          = "Bearer $ghToken"
                Accept                 = "application/vnd.github+json"
                "X-GitHub-Api-Version" = "2022-11-28"
                "User-Agent"           = "azbrief-github-setup"
            }
        if ($oidcCfg.PSObject.Properties["sub_claim_prefix"] -and $oidcCfg.sub_claim_prefix) {
            $OidcSubjectPrefix = [string]$oidcCfg.sub_claim_prefix
            Write-Host "==> Detected GitHub OIDC subject prefix: $OidcSubjectPrefix" -ForegroundColor Cyan
        }
    }
    catch { }
}

$identityName = "id-$WebAppName-github"
Write-Host "==> Configuring GitHub OIDC Managed Identity '$identityName' in '$ResourceGroup'..." -ForegroundColor Cyan
$identity = (& az identity create -g $ResourceGroup -n $identityName -l $Location --only-show-errors -o json) | ConvertFrom-Json
$clientId = [string]$identity.clientId
$principalId = [string]$identity.principalId

$safeBranch = ($Branch -replace '[^a-zA-Z0-9_-]', '-')
$subjectsToRegister = [ordered]@{
    "github-$safeBranch" = "repo:${GitHubRepository}:ref:refs/heads/${Branch}"
}
if ($OidcSubjectPrefix -and $OidcSubjectPrefix -ne "repo:${GitHubRepository}") {
    $subjectsToRegister["github-$safeBranch-immutable"] = "${OidcSubjectPrefix}:ref:refs/heads/${Branch}"
}

foreach ($fedEntry in $subjectsToRegister.GetEnumerator()) {
    & az identity federated-credential create `
        --name $fedEntry.Key `
        --identity-name $identityName `
        --resource-group $ResourceGroup `
        --issuer "https://token.actions.githubusercontent.com" `
        --subject $fedEntry.Value `
        --audiences "api://AzureADTokenExchange" --only-show-errors -o none 2>$null
    if ($LASTEXITCODE -ne 0) {
        & az identity federated-credential update `
            --name $fedEntry.Key `
            --identity-name $identityName `
            --resource-group $ResourceGroup `
            --issuer "https://token.actions.githubusercontent.com" `
            --subject $fedEntry.Value `
            --audiences "api://AzureADTokenExchange" --only-show-errors -o none | Out-Null
    }
    Write-Host "    Federated credential '$($fedEntry.Key)' -> $($fedEntry.Value)"
}

Write-Host "==> Assigning least-privilege App Service deployment RBAC..." -ForegroundColor Cyan
$rgScope = "/subscriptions/$subId/resourceGroups/$ResourceGroup"
$websiteContributorRole = "de139f84-1756-47ae-9be6-808fbbe84772"
$readerRole = "acdd72a7-3385-48ef-bd42-f606fba81ae7"
$networkContributorRole = "4d97b98b-1d4f-4787-a291-c67834d212e7"
$roles = @($websiteContributorRole, $readerRole)
if ($AllowInfrastructureProvisioning) {
    $roles += @("b24988ac-6180-42a0-ab88-20f7382dd24c", "18d7d88d-d35e-4fb5-a5c3-7773c20a72d9")
}
foreach ($role in $roles) {
    & az role assignment create --assignee-object-id $principalId --assignee-principal-type ServicePrincipal `
        --role $role --scope $rgScope --only-show-errors -o none 2>$null
}

# Under SelectedNetworks, PUT on sites/config/web (used by `az webapp config access-restriction`)
# requires `Microsoft.Network/virtualNetworks/subnets/joinViaServiceEndpoint/action` on every
# subnet referenced in ipSecurityRestrictions / scmIpSecurityRestrictions.
$siteWebConfigUrl = "https://management.azure.com$rgScope/providers/Microsoft.Web/sites/$WebAppName/config/web?api-version=2023-12-01"
$siteWebConfigJson = & az rest --method get --url $siteWebConfigUrl --only-show-errors -o json 2>$null
if ($LASTEXITCODE -eq 0 -and $siteWebConfigJson) {
    $siteWebConfig = ($siteWebConfigJson -join "`n") | ConvertFrom-Json -Depth 50
    $subnetIds = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($ruleSet in @($siteWebConfig.properties.ipSecurityRestrictions, $siteWebConfig.properties.scmIpSecurityRestrictions)) {
        if ($null -eq $ruleSet) { continue }
        foreach ($rule in @($ruleSet)) {
            $prop = $rule.PSObject.Properties["vnetSubnetResourceId"]
            if ($prop -and -not [string]::IsNullOrWhiteSpace([string]$prop.Value)) {
                [void]$subnetIds.Add(([string]$prop.Value).Trim())
            }
        }
    }
    foreach ($subnetScope in $subnetIds) {
        & az role assignment create --assignee-object-id $principalId --assignee-principal-type ServicePrincipal `
            --role $networkContributorRole --scope $subnetScope --only-show-errors -o none 2>$null
        Write-Host "    Granted subnet-scoped Network Contributor on '$subnetScope'"
    }
}

$varsToSet = [ordered]@{
    AZURE_CLIENT_ID       = $clientId
    AZURE_TENANT_ID       = $tenantId
    AZURE_SUBSCRIPTION_ID = $subId
    AZURE_RESOURCE_GROUP  = $ResourceGroup
    AZURE_LOCATION        = $Location
    AZURE_WEBAPP_NAME     = $WebAppName
}

if ($ApplyGitHubVariables) {
    Write-Host "==> Writing GitHub Actions variables to '$GitHubRepository'..." -ForegroundColor Cyan
    if (Get-Command gh -ErrorAction SilentlyContinue) {
        foreach ($entry in $varsToSet.GetEnumerator()) {
            & gh variable set $entry.Key --repo $GitHubRepository --body $entry.Value
            if ($LASTEXITCODE -ne 0) { throw "Failed to set GitHub variable $($entry.Key)." }
        }
    }
    elseif ($ghToken) {
        foreach ($entry in $varsToSet.GetEnumerator()) {
            Set-GitHubRepoVariable -Repo $GitHubRepository -Token $ghToken -Key $entry.Key -Value $entry.Value
            Write-Host "    Set $($entry.Key) = $($entry.Value)"
        }
    }
    else {
        throw "Neither GitHub CLI (gh) nor authenticated git HTTPS credentials were found to set repository variables."
    }
    Write-Host "GitHub Actions App Service variables configured." -ForegroundColor Green
}
else {
    Write-Host "Run with -ApplyGitHubVariables or set these GitHub repository variables:" -ForegroundColor Green
    foreach ($entry in $varsToSet.GetEnumerator()) {
        Write-Host ("  {0} = {1}" -f $entry.Key, $entry.Value)
    }
}

[pscustomobject]$varsToSet
