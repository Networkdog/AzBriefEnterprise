// AzBrief Enterprise — KT Landing Zone & Shared MSP Infrastructure App Service (Linux) Bicep Template.
//
// Supports two operational modes in one declarative template:
//   1. KT Shared MSP Infrastructure (recommended):
//      Connects to existing shared Linux App Service Plan (`asp-az01-stg-cloudwiz-msp-web-01`),
//      Storage Account (`staz01stgcloudwizmsp01`), Microsoft Foundry (`aif-az01-stg-cloudwiz-msp-01`),
//      Log Analytics (`law-az01-stg-cloudwiz-msp`), and VNet/PE subnet (`sbn-*-pe`).
//      When Key Vault secrets are required, provisions or connects to a dedicated per-app RBAC Key Vault
//      in the dedicated app Resource Group (never the shared hosting Key Vault).
//      Performs ZERO Role Assignments (`assignDataPlaneRbac = false`) and ZERO deployer Storage
//      writes (`provisionStorageResources = false`).
//   2. Standalone Provisioning:
//      Provisions dedicated Linux App Service Plan, OAuth-only Storage, RBAC Key Vault, and Web App.
//
// Compile offline ARM JSON:
//   az bicep build --file infra/appservice/main.bicep --outfile infra/appservice/azuredeploy.json

targetScope = 'resourceGroup'

@description('Azure region for newly created resources.')
param location string = resourceGroup().location

@minLength(3)
@maxLength(56)
@description('Globally unique Linux Web App name.')
param webAppName string

@allowed([
  '3.12'
  '3.13'
  '3.14'
])
@description('Python runtime version on App Service Linux.')
param pythonVersion string = '3.12'

param appServicePlanSku string = 'P0v3'
param enableAlwaysOn bool = true
param existingAppServicePlanId string = ''
param managedIdentityName string = ''
param existingManagedIdentityId string = ''
param existingStorageAccountId string = ''
param existingKeyVaultId string = ''
@description('Optional explicit name for a dedicated Key Vault provisioned in the app Resource Group when secrets are needed.')
param dedicatedKeyVaultName string = ''
param existingLogAnalyticsWorkspaceId string = ''
param skipDiagnosticSettings bool = false
param storageNamespaceOverride string = ''
param blobContainerName string = 'azbrief'

@allowed([
  'Disabled'
  'Enabled'
])
@description('Inbound public network access on App Service and SCM (Disabled by default for KT Policy 1ecd1aa5e35f50d5ab9c6d0d).')
param webAppPublicNetworkAccess string = 'Disabled'
param allowedIpCidrs array = []
param useOryxBuild bool = false
param enablePrivateNetworking bool = true
param vnetIntegrationSubnetId string = ''
param vnetRouteAllEnabled bool = false
param privateEndpointSubnetId string = ''
param privateEndpointResourceGroup string = ''
param enableWebAppPrivateEndpoint bool = true
param storagePrivateEndpointGroups array = []
param createKeyVaultPrivateEndpoint bool = false

param sitesPrivateDnsZoneId string = ''
param blobPrivateDnsZoneId string = ''
param tablePrivateDnsZoneId string = ''
param queuePrivateDnsZoneId string = ''
param vaultPrivateDnsZoneId string = ''

@description('Excluded by default (false) so Contributor operators never trigger Microsoft.Authorization/*/write.')
param assignDataPlaneRbac bool = false
param resourceScopedDataPlaneRbac bool = true

@description('False by default: AzBrief lazily auto-creates its isolated Blob container via Managed Identity at runtime.')
param provisionStorageResources bool = false

@allowed([
  'password'
  'entra'
])
param authProvider string = 'password'
param useKeyVaultSecret bool = false
param adminUsername string = 'admin'

@description('Salted PBKDF2-SHA256 / OWASP scrypt verifier for built-in password mode when adminPassword is unset (default initial credentials: admin / password).')
#disable-next-line secure-secrets-in-params
param adminPasswordHash string = 'pbkdf2_sha256:600000:0505ade079a8a3dabbe87ed5811e57b0:d722e986d4b1494fe3a52cac14a785a4d705238437d31cb462eb8f357b57e475'

@secure()
param adminPassword string = ''

@secure()
param apiKey string = ''
param apiKeySecretName string = ''

param entraTenantId string = tenant().tenantId
param entraClientId string = ''
@secure()
param entraClientSecret string = ''
param operatorObjectIds string = ''

param targetSubscriptionIds string = ''
param foundryEndpoint string = ''
param foundryAgentName string = 'azbrief-analysis-hosted'
param foundryAgentVersion string = ''

param scheduleCronExpression string = '0 2 * * *'
param adminConfigurationSource string = 'managed'
param automaticRunTimesUtc string = '[]'
param runTimeBudgetSeconds int = 39600
param webJobIdleTimeoutSeconds int = 7200

param enableMail bool = false
param emailSenderAddress string = ''
param emailRecipientAddress string = ''
param mailLogicAppSecretName string = ''
param mailLogicAppAudience string = ''
param subscribers string = ''

param tags object = {
  Application: 'azbrief'
  HostingPlatform: 'app-service'
}

var uniqueSuffix = uniqueString(subscription().subscriptionId, resourceGroup().id, webAppName)
var createPlan = empty(existingAppServicePlanId)
var createManagedIdentity = empty(existingManagedIdentityId)
var createStorage = empty(existingStorageAccountId)
var needsKeyVault = contains(
  [
    useKeyVaultSecret
    !empty(existingKeyVaultId)
    !empty(dedicatedKeyVaultName)
    !empty(adminPassword)
    !empty(apiKey)
    authProvider == 'entra' && (!empty(entraClientId) || !empty(entraClientSecret))
    enableMail && !empty(mailLogicAppSecretName)
  ],
  true
)
var createKeyVault = needsKeyVault && empty(existingKeyVaultId)
var hasKeyVault = createKeyVault || !empty(existingKeyVaultId)

var defaultIdentityName = take(
  startsWith(toLower(webAppName), 'app-')
    ? 'umi-${substring(webAppName, 4)}'
    : (startsWith(toLower(webAppName), 'as-') ? 'umi-${substring(webAppName, 3)}' : 'umi-${webAppName}'),
  128
)
var effectiveIdentityName = !empty(managedIdentityName) ? managedIdentityName : defaultIdentityName
var identityTags = contains(tags, 'Name') ? union(tags, { Name: effectiveIdentityName }) : tags
var miParts = split(existingManagedIdentityId, '/')
var miSubId = createManagedIdentity ? subscription().subscriptionId : miParts[2]
var miRgName = createManagedIdentity ? resourceGroup().name : miParts[4]
var existingMiName = createManagedIdentity ? '' : last(miParts)

var freeOrSharedSkus = [
  'F1'
  'D1'
  'FREE'
  'SHARED'
]
var effectiveAlwaysOn = enableAlwaysOn && (!createPlan || !contains(freeOrSharedSkus, toUpper(appServicePlanSku)))

var rawNamespace = !empty(storageNamespaceOverride)
  ? toLower(storageNamespaceOverride)
  : replace(replace(toLower(webAppName), 'app-', ''), 'as-', '')
var cleanAlphaNum = replace(rawNamespace, '-', '')
var namespace = take(empty(rawNamespace) ? 'azbrief' : rawNamespace, 44)
var containerName = !empty(storageNamespaceOverride) ? '${namespace}-artifacts' : blobContainerName
var tableName = 'app${take(empty(cleanAlphaNum) ? 'azbrief' : cleanAlphaNum, 24)}state'
var queuePrefix = '${namespace}-'

var adminSecretName = '${webAppName}-admin-password'
var effectiveApiKeySecretName = !empty(apiKeySecretName) ? apiKeySecretName : '${webAppName}-api-key'
var entraSecretName = '${webAppName}-entra-client-secret'

var generatedStorageName = take('st${take(cleanAlphaNum, 10)}${uniqueSuffix}', 24)
var defaultDedicatedKvName = take('kv-${take(cleanAlphaNum, 13)}-${take(uniqueSuffix, 6)}', 24)
var generatedKeyVaultName = !empty(dedicatedKeyVaultName) ? dedicatedKeyVaultName : defaultDedicatedKvName
var kvResourceTags = contains(tags, 'Name') ? union(tags, { Name: generatedKeyVaultName }) : tags

var storageParts = split(existingStorageAccountId, '/')
var storageSubId = createStorage ? subscription().subscriptionId : storageParts[2]
var storageRgName = createStorage ? resourceGroup().name : storageParts[4]
var effectiveStorageName = createStorage ? generatedStorageName : last(storageParts)

var kvParts = split(existingKeyVaultId, '/')
var kvSubId = createKeyVault ? subscription().subscriptionId : (hasKeyVault ? kvParts[2] : subscription().subscriptionId)
var kvRgName = createKeyVault ? resourceGroup().name : (hasKeyVault ? kvParts[4] : resourceGroup().name)
var effectiveKeyVaultName = createKeyVault ? generatedKeyVaultName : (hasKeyVault ? last(kvParts) : '')

var blobEndpoint = 'https://${effectiveStorageName}.blob.${environment().suffixes.storage}'
var vaultUri = hasKeyVault ? 'https://${effectiveKeyVaultName}${environment().suffixes.keyvaultDns}/' : ''
var webAppUrl = 'https://${webAppName}.azurewebsites.net'

var targetSubList = split(targetSubscriptionIds, ',')
var primaryTargetSub = !empty(targetSubscriptionIds) && !empty(trim(targetSubList[0]))
  ? trim(targetSubList[0])
  : subscription().subscriptionId

var effectiveVnetSubnetId = vnetIntegrationSubnetId
var effectivePeSubnetId = privateEndpointSubnetId
var effectivePeRgName = !empty(privateEndpointResourceGroup) ? privateEndpointResourceGroup : resourceGroup().name

resource userAssignedIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = if (createManagedIdentity) {
  name: effectiveIdentityName
  location: location
  tags: identityTags
}

resource existingUserAssignedIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = if (!createManagedIdentity) {
  name: existingMiName
  scope: resourceGroup(miSubId, miRgName)
}

var effectiveIdentityId = createManagedIdentity ? userAssignedIdentity!.id : existingUserAssignedIdentity!.id
var effectiveIdentityPrincipalId = createManagedIdentity
  ? userAssignedIdentity!.properties.principalId
  : existingUserAssignedIdentity!.properties.principalId
var effectiveIdentityClientId = createManagedIdentity
  ? userAssignedIdentity!.properties.clientId
  : existingUserAssignedIdentity!.properties.clientId
var effectiveIdentityDisplayName = createManagedIdentity ? effectiveIdentityName : existingMiName

resource appServicePlan 'Microsoft.Web/serverfarms@2023-12-01' = if (createPlan) {
  name: 'asp-${webAppName}'
  location: location
  tags: tags
  kind: 'linux'
  sku: {
    name: appServicePlanSku
  }
  properties: {
    reserved: true
  }
}

resource storage 'Microsoft.Storage/storageAccounts@2025-06-01' = if (createStorage) {
  name: generatedStorageName
  location: location
  tags: tags
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
  properties: {
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    allowCrossTenantReplication: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    publicNetworkAccess: enablePrivateNetworking && !empty(effectivePeSubnetId) ? 'Disabled' : 'Enabled'
    networkAcls: {
      bypass: 'AzureServices'
      defaultAction: enablePrivateNetworking && !empty(effectivePeSubnetId) ? 'Deny' : 'Allow'
    }
  }
}

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = if (createKeyVault) {
  name: generatedKeyVaultName
  location: location
  tags: kvResourceTags
  properties: {
    tenantId: tenant().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 90
    publicNetworkAccess: enablePrivateNetworking && !empty(effectivePeSubnetId) ? 'Disabled' : 'Enabled'
    networkAcls: {
      bypass: 'AzureServices'
      defaultAction: enablePrivateNetworking && !empty(effectivePeSubnetId) ? 'Deny' : 'Allow'
    }
  }
}

var entraUiEnabled = authProvider == 'entra' && !empty(entraClientId) && !empty(operatorObjectIds)
var browserUiEnabled = authProvider == 'password' || entraUiEnabled
var bindKvPassword = authProvider == 'password' && hasKeyVault && (useKeyVaultSecret || !empty(adminPassword))
var bindKvApiKey = hasKeyVault && (useKeyVaultSecret || !empty(apiKey))
var bindKvMailRelay = enableMail && hasKeyVault && !empty(mailLogicAppSecretName)

// App Service는 참조를 해석한 뒤 환경 변수에 값만 남기므로 진단에는 참조 경로만 별도로 전달합니다.
var keyVaultReferences = {
  API_KEY: bindKvApiKey ? '@Microsoft.KeyVault(SecretUri=${vaultUri}secrets/${effectiveApiKeySecretName})' : ''
  ADMIN_PASSWORD: bindKvPassword ? '@Microsoft.KeyVault(SecretUri=${vaultUri}secrets/${adminSecretName})' : ''
  MAIL_LOGIC_APP_URL: bindKvMailRelay ? '@Microsoft.KeyVault(SecretUri=${vaultUri}secrets/${mailLogicAppSecretName})' : ''
  MICROSOFT_PROVIDER_AUTHENTICATION_SECRET: authProvider == 'entra' && hasKeyVault && !empty(entraClientId) ? '@Microsoft.KeyVault(SecretUri=${vaultUri}secrets/${entraSecretName})' : ''
}

var baseAppSettings = [
  { name: 'WEBSITES_PORT', value: '8000' }
  { name: 'SCM_DO_BUILD_DURING_DEPLOYMENT', value: useOryxBuild ? '1' : '0' }
  { name: 'ENABLE_ORYX_BUILD', value: useOryxBuild ? 'true' : 'false' }
  // Linux App Service runs the triggered WebJob (azbrief-digest-dispatcher) only when Kudu agent is enabled.
  { name: 'WEBSITE_SKIP_RUNNING_KUDUAGENT', value: 'false' }
  { name: 'WEBJOBS_IDLE_TIMEOUT', value: string(webJobIdleTimeoutSeconds) }
  { name: 'PYTHONUNBUFFERED', value: '1' }
  { name: 'AZURE_TENANT_ID', value: !empty(entraTenantId) ? entraTenantId : tenant().tenantId }
  { name: 'AZURE_CLIENT_ID', value: effectiveIdentityClientId }
  { name: 'AZBRIEF_MANAGED_IDENTITY_CLIENT_ID', value: effectiveIdentityClientId }
  { name: 'AZBRIEF_MANAGED_IDENTITY_RESOURCE_ID', value: effectiveIdentityId }
  { name: 'AZBRIEF_KEY_VAULT_REFERENCES', value: string(keyVaultReferences) }
  { name: 'AZURE_SUBSCRIPTION_ID', value: primaryTargetSub }
  { name: 'AZBRIEF_SUBSCRIPTION_IDS', value: targetSubscriptionIds }
  { name: 'FOUNDRY_PROJECT_ENDPOINT', value: foundryEndpoint }
  { name: 'FOUNDRY_HOSTED_AGENT_NAME', value: foundryAgentName }
  { name: 'FOUNDRY_HOSTED_AGENT_VERSION', value: foundryAgentVersion }
  { name: 'FOUNDRY_HOSTED_AGENT_TIMEOUT_S', value: '1800' }
  { name: 'SCHEDULE_CRON_EXPRESSION', value: scheduleCronExpression }
  { name: 'SCHEDULE_DISPATCH_ENABLED', value: 'true' }
  { name: 'ADMIN_CONFIGURATION_SOURCE', value: adminConfigurationSource }
  { name: 'AUTOMATIC_RUN_TIMES_UTC', value: automaticRunTimesUtc }
  { name: 'RUN_TIME_BUDGET_S', value: string(runTimeBudgetSeconds) }
  { name: 'CHECKPOINT_BLOB_URL', value: '${blobEndpoint}/${containerName}/state/checkpoint.json' }
  {
    name: 'ADMIN_CONFIG_BLOB_URL'
    value: adminConfigurationSource == 'environment' ? '' : '${blobEndpoint}/${containerName}/state/admin-config.json'
  }
  { name: 'ARCHIVE_BLOB_CONTAINER_URL', value: '${blobEndpoint}/${containerName}' }
  { name: 'ARCHIVE_BASE_URL', value: webAppUrl }
  { name: 'ARCHIVE_UI_ENABLED', value: string(browserUiEnabled) }
  { name: 'ADMIN_UI_ENABLED', value: string(browserUiEnabled) }
  { name: 'AUTH_PROVIDER', value: authProvider }
  { name: 'MAIL_ENABLED', value: string(enableMail) }
  {
    name: 'MAIL_LOGIC_APP_URL'
    value: keyVaultReferences.MAIL_LOGIC_APP_URL
  }
  { name: 'MAIL_LOGIC_APP_AUDIENCE', value: mailLogicAppAudience }
  { name: 'EMAIL_SENDER_ADDRESS', value: emailSenderAddress }
  { name: 'EMAIL_RECIPIENT_ADDRESS', value: emailRecipientAddress }
  { name: 'SUBSCRIBERS', value: subscribers }
  {
    name: 'API_KEY'
    value: keyVaultReferences.API_KEY
  }
  { name: 'LOG_LEVEL', value: 'INFO' }
  { name: 'LOG_FILE_ENABLED', value: 'false' }
  { name: 'AZBRIEF_VERBOSE', value: 'false' }
  { name: 'TRUST_PROXY_HEADERS', value: 'true' }
  { name: 'OTEL_ENABLED', value: 'false' }
]

var passwordAuthSettings = authProvider == 'password'
  ? [
      { name: 'ADMIN_USERNAME', value: adminUsername }
      { name: 'ADMIN_PASSWORD_HASH', value: adminPasswordHash }
      {
        name: 'ADMIN_PASSWORD'
        value: keyVaultReferences.ADMIN_PASSWORD
      }
    ]
  : []

var entraAuthSettings = authProvider == 'entra'
  ? concat(
      [
        { name: 'ADMIN_ALLOWED_PRINCIPALS', value: operatorObjectIds }
        { name: 'ARCHIVE_ALLOWED_PRINCIPALS', value: operatorObjectIds }
      ],
      hasKeyVault && !empty(entraClientId)
        ? [
            {
              name: 'MICROSOFT_PROVIDER_AUTHENTICATION_SECRET'
              value: keyVaultReferences.MICROSOFT_PROVIDER_AUTHENTICATION_SECRET
            }
          ]
        : []
    )
  : []

var restrictInboundIps = webAppPublicNetworkAccess == 'Disabled' || !empty(allowedIpCidrs)
var inboundIpRules = [
  for (cidr, idx) in allowedIpCidrs: {
    name: 'allow-client-${idx + 1}'
    ipAddress: contains(string(cidr), '/') ? string(cidr) : '${string(cidr)}/32'
    action: 'Allow'
    priority: 100 + (idx * 10)
  }
]
var webAppResourceTags = contains(tags, 'Name') ? union(tags, { Name: webAppName }) : tags

resource webApp 'Microsoft.Web/sites@2023-12-01' = {
  name: webAppName
  location: location
  tags: webAppResourceTags
  kind: 'app,linux'
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${effectiveIdentityId}': {}
    }
  }
  properties: {
    serverFarmId: createPlan ? appServicePlan!.id : existingAppServicePlanId
    httpsOnly: true
    publicNetworkAccess: webAppPublicNetworkAccess
    clientAffinityEnabled: false
    keyVaultReferenceIdentity: effectiveIdentityId
    virtualNetworkSubnetId: empty(effectiveVnetSubnetId) ? null : effectiveVnetSubnetId
    vnetRouteAllEnabled: !empty(effectiveVnetSubnetId) && vnetRouteAllEnabled
    siteConfig: {
      linuxFxVersion: 'PYTHON|${pythonVersion}'
      appCommandLine: 'bash /home/site/wwwroot/startup.sh'
      alwaysOn: effectiveAlwaysOn
      http20Enabled: true
      ftpsState: 'Disabled'
      minTlsVersion: '1.2'
      scmMinTlsVersion: '1.2'
      publicNetworkAccess: webAppPublicNetworkAccess
      remoteDebuggingEnabled: false
      numberOfWorkers: 1
      vnetRouteAllEnabled: !empty(effectiveVnetSubnetId) && vnetRouteAllEnabled
      ipSecurityRestrictions: inboundIpRules
      ipSecurityRestrictionsDefaultAction: restrictInboundIps ? 'Deny' : 'Allow'
      scmIpSecurityRestrictions: inboundIpRules
      scmIpSecurityRestrictionsDefaultAction: restrictInboundIps ? 'Deny' : 'Allow'
      scmIpSecurityRestrictionsUseMain: false
      healthCheckPath: '/api/health'
      appSettings: concat(baseAppSettings, passwordAuthSettings, entraAuthSettings)
    }
  }
}

resource basicPublishingScm 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2023-12-01' = {
  parent: webApp
  name: 'scm'
  properties: {
    allow: false
  }
}

resource basicPublishingFtp 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2023-12-01' = {
  parent: webApp
  name: 'ftp'
  properties: {
    allow: false
  }
}

resource webAppAuth 'Microsoft.Web/sites/config@2023-12-01' = if (authProvider == 'entra' && !empty(entraClientId)) {
  parent: webApp
  name: 'authsettingsV2'
  properties: {
    platform: {
      enabled: true
      runtimeVersion: '~1'
    }
    globalValidation: {
      requireAuthentication: true
      unauthenticatedClientAction: 'RedirectToLoginPage'
      redirectToProvider: 'azureactivedirectory'
      excludedPaths: [
        '/health'
        '/api/health'
        '/api/analyze'
      ]
    }
    identityProviders: {
      azureActiveDirectory: {
        enabled: true
        registration: {
          clientId: entraClientId
          clientSecretSettingName: 'MICROSOFT_PROVIDER_AUTHENTICATION_SECRET'
          openIdIssuer: '${environment().authentication.loginEndpoint}${!empty(entraTenantId) ? entraTenantId : tenant().tenantId}/v2.0'
        }
        validation: {
          allowedAudiences: [
            'api://${entraClientId}'
            entraClientId
          ]
        }
      }
    }
    login: {
      tokenStore: {
        enabled: false
      }
      preserveUrlFragmentsForLogins: false
      allowedExternalRedirectUrls: [
        webAppUrl
      ]
    }
  }
}

resource webAppDiagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (!empty(existingLogAnalyticsWorkspaceId) && !skipDiagnosticSettings) {
  name: 'diag-${webAppName}'
  scope: webApp
  properties: {
    workspaceId: existingLogAnalyticsWorkspaceId
    logs: [
      { categoryGroup: 'allLogs', enabled: true }
    ]
    metrics: [
      { category: 'AllMetrics', enabled: true }
    ]
  }
}

var hasPeSubnet = !empty(effectivePeSubnetId)
var shouldCreateWebAppPe = enableWebAppPrivateEndpoint && hasPeSubnet
var shouldCreateSharedStoragePes = !createStorage && !empty(storagePrivateEndpointGroups) && hasPeSubnet
var shouldCreateKvPe = hasKeyVault && (createKeyVault || createKeyVaultPrivateEndpoint) && hasPeSubnet
var sharedStoragePeRgName = !empty(privateEndpointResourceGroup) ? privateEndpointResourceGroup : storageRgName
var sharedKvPeRgName = !empty(privateEndpointResourceGroup) ? privateEndpointResourceGroup : kvRgName

module sharedPrivateEndpoints './shared-private-endpoints.bicep' = if (shouldCreateWebAppPe) {
  name: 'app-webapp-pe-${uniqueSuffix}'
  scope: resourceGroup(subscription().subscriptionId, effectivePeRgName)
  params: {
    location: location
    tags: tags
    privateEndpointSubnetId: effectivePeSubnetId
    createWebAppPrivateEndpoint: true
    webAppId: webApp.id
    webAppName: webApp.name
    sitesPrivateDnsZoneId: sitesPrivateDnsZoneId
  }
}

module sharedStoragePrivateEndpoints './shared-private-endpoints.bicep' = if (shouldCreateSharedStoragePes) {
  name: 'app-st-pe-${uniqueSuffix}'
  scope: resourceGroup(storageSubId, sharedStoragePeRgName)
  params: {
    location: location
    tags: tags
    privateEndpointSubnetId: effectivePeSubnetId
    storageGroupsToCreate: storagePrivateEndpointGroups
    storageAccountId: existingStorageAccountId
    storageAccountName: effectiveStorageName
    blobPrivateDnsZoneId: blobPrivateDnsZoneId
    tablePrivateDnsZoneId: tablePrivateDnsZoneId
    queuePrivateDnsZoneId: queuePrivateDnsZoneId
  }
}

module sharedKvPrivateEndpoint './shared-private-endpoints.bicep' = if (shouldCreateKvPe) {
  name: 'app-kv-pe-${uniqueSuffix}'
  scope: resourceGroup(kvSubId, sharedKvPeRgName)
  params: {
    location: location
    tags: tags
    privateEndpointSubnetId: effectivePeSubnetId
    createKeyVaultPrivateEndpoint: true
    keyVaultId: createKeyVault ? keyVault!.id : existingKeyVaultId
    keyVaultName: effectiveKeyVaultName
    vaultPrivateDnsZoneId: vaultPrivateDnsZoneId
  }
}

var shouldRunStorageSetup = createStorage || assignDataPlaneRbac || provisionStorageResources
var hasKeyVaultSecretPayload = !empty(adminPassword) || !empty(apiKey) || !empty(entraClientSecret)
var shouldRunKeyVaultSetup = hasKeyVault && (createKeyVault || assignDataPlaneRbac || hasKeyVaultSecretPayload)

module storageSetup './storage-setup.bicep' = if (shouldRunStorageSetup) {
  name: 'app-storage-setup-${uniqueSuffix}'
  scope: resourceGroup(storageSubId, storageRgName)
  params: {
    storageAccountName: createStorage ? storage!.name : effectiveStorageName
    containerName: containerName
    tableName: tableName
    queuePrefix: queuePrefix
    principalId: effectiveIdentityPrincipalId
    assignRbac: assignDataPlaneRbac
    resourceScopedRbac: resourceScopedDataPlaneRbac
  }
}

module keyVaultSetup './keyvault-setup.bicep' = if (shouldRunKeyVaultSetup) {
  name: 'app-kv-setup-${uniqueSuffix}'
  scope: resourceGroup(kvSubId, kvRgName)
  params: {
    keyVaultName: createKeyVault ? keyVault!.name : effectiveKeyVaultName
    secretName: adminSecretName
    adminPassword: adminPassword
    storeSecret: authProvider == 'password' && !empty(adminPassword)
    apiKeySecretName: effectiveApiKeySecretName
    apiKey: apiKey
    entraClientSecretName: entraSecretName
    entraClientSecret: entraClientSecret
    principalId: effectiveIdentityPrincipalId
    assignRbac: assignDataPlaneRbac
    secretScopedRbac: resourceScopedDataPlaneRbac
  }
}

output webAppName string = webApp.name
output webAppResourceId string = webApp.id
output webAppHostName string = webApp.properties.defaultHostName
output webAppUrl string = webAppUrl
output webJobName string = 'azbrief-digest-dispatcher'
output managedIdentityId string = effectiveIdentityId
output managedIdentityName string = effectiveIdentityDisplayName
output managedIdentityClientId string = effectiveIdentityClientId
output principalId string = effectiveIdentityPrincipalId
output storageAccountId string = createStorage ? storage!.id : existingStorageAccountId
output storageAccountName string = effectiveStorageName
output storageContainerName string = containerName
output storageTableName string = tableName
output storageNamespace string = namespace
output keyVaultId string = createKeyVault ? keyVault!.id : existingKeyVaultId
output keyVaultName string = effectiveKeyVaultName
output keyVaultEntryName string = adminSecretName
output apiKeySecretName string = effectiveApiKeySecretName
output mailLogicAppSecretName string = mailLogicAppSecretName
output webAppPublicNetworkAccess string = webAppPublicNetworkAccess
output webAppPrivateEndpointId string = shouldCreateWebAppPe ? sharedPrivateEndpoints!.outputs.webAppPrivateEndpointId : ''
