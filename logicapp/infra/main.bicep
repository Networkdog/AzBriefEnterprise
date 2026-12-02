// KT Landing Zone Shared Multi-Tool Email Relay — Logic App Standard
//
// Follows all 6 KT Cloud MSP Governance Principles (kt-appservice-deploy-kit v1.3.0):
//   1. Shared Resources First: Reuses existing `asp-az01-stg-cloudwiz-msp-logic-01` (when compatible)
//      and dedicated Logic App host runtime Storage `staz01stgcloudwizmsprt01` (never `staz01stgcloudwizmsp01`),
//      shared Key Vault `kv-az01-stg-cloudwiz-msp`, Log Analytics `law-az01-stg-cloudwiz-msp`, and `sbn-*-pe`.
//   2. Dedicated RG Isolation: Deploys `logic-az01-stg-cloudwiz-msp-mail-01`, UAMI `id-az01-stg-cloudwiz-msp-mail-01`,
//      and inbound `pe-sites-*` into dedicated `rg-az01-og084902-stg-cloudwiz-msp-mail-01` (never `*-common-01`).
//   3. Zero VMs, Zero Container PaaS/Docker, Zero Databases.
//   4. User-Assigned Managed Identity ONLY (`identity.type: 'UserAssigned'`) + zero Role Assignments (`assignDataPlaneRbac = false`).
//   5. `publicNetworkAccess: 'Disabled'` on first PUT + OAuth host storage (`AzureWebJobsStorage__credential = 'managedIdentity'`).
//   6. IP allowlisting strictly prohibited outside `sub-az01-og084902-stg-cloudwiz` (`85917d52-02ad-493b-a2f7-d6180b0750aa`).

targetScope = 'resourceGroup'

@description('Azure region for the shared Logic App Standard mail relay.')
param location string = resourceGroup().location

@minLength(3)
@maxLength(56)
@description('Name of the shared Logic App Standard resource.')
param logicAppName string = 'logic-az01-stg-cloudwiz-msp-mail-01'

@description('Name of the Workflow Standard (WS1) plan created when existingWorkflowPlanId is empty.')
param workflowPlanName string = 'wsp-az01-stg-cloudwiz-msp-mail-01'

@allowed([
  'WS1'
  'WS2'
  'WS3'
])
@description('Workflow Standard SKU tier size.')
param workflowPlanSku string = 'WS1'

@description('Optional existing Workflow Standard (WS1+) or App Service Plan ARM ID (e.g. asp-az01-stg-cloudwiz-msp-logic-01).')
param existingWorkflowPlanId string = ''

@description('Whether the target plan is a WorkflowStandard elastic plan (enables functionsRuntimeScaleMonitoringEnabled).')
param isWorkflowStandardPlan bool = true

@description('Dedicated User-Assigned Managed Identity name for the shared mail relay.')
param managedIdentityName string = 'id-az01-stg-cloudwiz-msp-mail-01'

@description('Optional existing User-Assigned Managed Identity ARM ID.')
param existingManagedIdentityId string = ''

@description('Resource ID of the shared Storage Account (allowSharedKeyAccess=false, private endpoints enabled).')
param existingStorageAccountId string

@description('Optional resource ID of the shared Log Analytics Workspace (law-*).')
param existingLogAnalyticsWorkspaceId string = ''

@description('Skip creating diag-<logicAppName> when Azure Policy DINE already streams to the workspace.')
param skipDiagnosticSettings bool = false

@allowed([
  'Disabled'
  'Enabled'
])
@description('Public network access on Logic App and SCM (Disabled by default for KT Policy compliance).')
param logicAppPublicNetworkAccess string = 'Disabled'

@description('Allowed IPv4 CIDRs when logicAppPublicNetworkAccess is Enabled.')
param allowedIpCidrs array = []

@description('Dedicated subnet (/28+, delegated to Microsoft.Web/serverFarms) for Logic App VNet integration.')
param vnetIntegrationSubnetId string = ''

@description('Route all outbound traffic (including Microsoft Graph) through the integrated VNet.')
param vnetRouteAllEnabled bool = false

@description('Shared Private Endpoint subnet (sbn-*-pe) for inbound pe-sites-<logicAppName>.')
param privateEndpointSubnetId string = ''

@description('Resource Group where the inbound Private Endpoint is created (defaults to current RG).')
param privateEndpointResourceGroup string = ''

@description('Create inbound sites Private Endpoint on privateEndpointSubnetId.')
param enableLogicAppPrivateEndpoint bool = true

@description('Optional local privatelink.azurewebsites.net DNS zone ID. Leave empty when KT Hub DINE manages DNS.')
param sitesPrivateDnsZoneId string = ''

@description('Comma-separated allow-listed sender mailbox addresses (fail-closed when empty).')
param mailAllowedSenders string = ''

@description('Optional default sender mailbox used when a caller omits senderAddress.')
param mailDefaultSender string = ''

@description('Optional comma-separated allow-listed callerApp identifiers (e.g. azbrief,azfirewallagent,armbackup). Empty allows any authenticated caller.')
param mailAllowedCallers string = ''

@description('Optional Azure Communication Services data-plane endpoint (e.g. https://acs-common.korea.communication.azure.com). When empty, Microsoft Graph sendMail is used.')
param mailAcsEndpoint string = ''

@description('Optional Microsoft Entra Client ID to require Easy Auth Bearer tokens on the HTTP trigger.')
param callerEntraClientId string = ''

@description('Assign Storage data-plane RBAC inside ARM (false by default for Contributor operators).')
param assignDataPlaneRbac bool = false

param tags object = {
  Application: 'shared-mail-relay'
  Environment: 'stg'
  Service: 'OG084902'
  ServiceGrade: 'C'
}

var createPlan = empty(existingWorkflowPlanId)
var createIdentity = empty(existingManagedIdentityId)
var miParts = split(existingManagedIdentityId, '/')
var miSubId = createIdentity ? subscription().subscriptionId : miParts[2]
var miRgName = createIdentity ? resourceGroup().name : miParts[4]
var existingMiName = createIdentity ? '' : last(miParts)

var storageParts = split(existingStorageAccountId, '/')
var storageSubId = storageParts[2]
var storageRgName = storageParts[4]
var storageAccountName = last(storageParts)

var blobServiceUri = 'https://${storageAccountName}.blob.${environment().suffixes.storage}'
var queueServiceUri = 'https://${storageAccountName}.queue.${environment().suffixes.storage}'
var tableServiceUri = 'https://${storageAccountName}.table.${environment().suffixes.storage}'

var identityTags = contains(tags, 'Name') ? union(tags, { Name: managedIdentityName }) : tags
var planTags = contains(tags, 'Name') ? union(tags, { Name: workflowPlanName }) : tags
var logicAppTags = contains(tags, 'Name') ? union(tags, { Name: logicAppName }) : tags

resource userIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = if (createIdentity) {
  name: managedIdentityName
  location: location
  tags: identityTags
}

resource existingUserIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = if (!createIdentity) {
  name: existingMiName
  scope: resourceGroup(miSubId, miRgName)
}

var effectiveIdentityId = createIdentity ? userIdentity!.id : existingUserIdentity!.id
var effectiveIdentityPrincipalId = createIdentity ? userIdentity!.properties.principalId : existingUserIdentity!.properties.principalId
var effectiveIdentityClientId = createIdentity ? userIdentity!.properties.clientId : existingUserIdentity!.properties.clientId
var effectiveIdentityName = createIdentity ? managedIdentityName : existingMiName

resource workflowPlan 'Microsoft.Web/serverfarms@2023-12-01' = if (createPlan) {
  name: workflowPlanName
  location: location
  tags: planTags
  sku: {
    name: workflowPlanSku
    tier: 'WorkflowStandard'
  }
  properties: {
    targetWorkerCount: 1
    maximumElasticWorkerCount: 1
  }
}

var restrictInboundIps = logicAppPublicNetworkAccess == 'Disabled' || !empty(allowedIpCidrs)
var inboundIpRules = [
  for (cidr, idx) in allowedIpCidrs: {
    name: 'allow-client-${idx + 1}'
    ipAddress: contains(string(cidr), '/') ? string(cidr) : '${string(cidr)}/32'
    action: 'Allow'
    priority: 100 + (idx * 10)
  }
]

var appSettings = [
  { name: 'APP_KIND', value: 'workflowApp' }
  { name: 'AzureFunctionsJobHost__extensionBundle__id', value: 'Microsoft.Azure.Functions.ExtensionBundle.Workflows' }
  { name: 'AzureFunctionsJobHost__extensionBundle__version', value: '[1.*, 2.0.0)' }
  { name: 'FUNCTIONS_EXTENSION_VERSION', value: '~4' }
  { name: 'FUNCTIONS_WORKER_RUNTIME', value: 'node' }
  { name: 'WEBSITE_NODE_DEFAULT_VERSION', value: '~20' }
  // Managed Identity host storage (no account keys — compliant with allowSharedKeyAccess: false).
  // Per Microsoft Learn for Standard Logic Apps on WorkflowServicePlan (WS1+), set ONLY
  // AzureWebJobsStorage__managedIdentityResourceId (not clientId simultaneously) and store
  // host secrets on App Service persistent storage (AzureWebJobsSecretStorageType = 'Files')
  // so SecretManager never demands a Storage Account connection string or SAS URI.
  { name: 'AzureWebJobsSecretStorageType', value: 'Files' }
  { name: 'AzureWebJobsStorage__credential', value: 'managedIdentity' }
  { name: 'AzureWebJobsStorage__managedIdentityResourceId', value: effectiveIdentityId }
  { name: 'AzureWebJobsStorage__blobServiceUri', value: blobServiceUri }
  { name: 'AzureWebJobsStorage__queueServiceUri', value: queueServiceUri }
  { name: 'AzureWebJobsStorage__tableServiceUri', value: tableServiceUri }
  { name: 'AZURE_CLIENT_ID', value: effectiveIdentityClientId }
  { name: 'MAIL_MANAGED_IDENTITY_RESOURCE_ID', value: effectiveIdentityId }
  { name: 'MAIL_ALLOWED_SENDERS', value: mailAllowedSenders }
  { name: 'MAIL_DEFAULT_SENDER', value: mailDefaultSender }
  { name: 'MAIL_ALLOWED_CALLERS', value: mailAllowedCallers }
  { name: 'MAIL_ACS_ENDPOINT', value: mailAcsEndpoint }
]

resource logicApp 'Microsoft.Web/sites@2023-12-01' = {
  name: logicAppName
  location: location
  tags: logicAppTags
  kind: 'functionapp,workflowapp'
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${effectiveIdentityId}': {}
    }
  }
  properties: {
    serverFarmId: createPlan ? workflowPlan!.id : existingWorkflowPlanId
    httpsOnly: true
    clientAffinityEnabled: false
    publicNetworkAccess: logicAppPublicNetworkAccess
    keyVaultReferenceIdentity: effectiveIdentityId
    virtualNetworkSubnetId: empty(vnetIntegrationSubnetId) ? null : vnetIntegrationSubnetId
    vnetRouteAllEnabled: !empty(vnetIntegrationSubnetId) && vnetRouteAllEnabled
    siteConfig: {
      netFrameworkVersion: 'v6.0'
      functionsRuntimeScaleMonitoringEnabled: createPlan || isWorkflowStandardPlan
      http20Enabled: true
      ftpsState: 'Disabled'
      minTlsVersion: '1.2'
      scmMinTlsVersion: '1.2'
      publicNetworkAccess: logicAppPublicNetworkAccess
      remoteDebuggingEnabled: false
      use32BitWorkerProcess: false
      vnetRouteAllEnabled: !empty(vnetIntegrationSubnetId) && vnetRouteAllEnabled
      ipSecurityRestrictions: inboundIpRules
      ipSecurityRestrictionsDefaultAction: restrictInboundIps ? 'Deny' : 'Allow'
      scmIpSecurityRestrictions: inboundIpRules
      scmIpSecurityRestrictionsDefaultAction: restrictInboundIps ? 'Deny' : 'Allow'
      scmIpSecurityRestrictionsUseMain: false
      appSettings: appSettings
    }
  }
}

resource basicPublishingScm 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2023-12-01' = {
  parent: logicApp
  name: 'scm'
  properties: {
    allow: false
  }
}

resource basicPublishingFtp 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2023-12-01' = {
  parent: logicApp
  name: 'ftp'
  properties: {
    allow: false
  }
}

resource logicAppAuth 'Microsoft.Web/sites/config@2023-12-01' = if (!empty(callerEntraClientId)) {
  parent: logicApp
  name: 'authsettingsV2'
  properties: {
    platform: {
      enabled: true
      runtimeVersion: '~1'
    }
    globalValidation: {
      requireAuthentication: true
      unauthenticatedClientAction: 'Return401'
    }
    identityProviders: {
      azureActiveDirectory: {
        enabled: true
        registration: {
          clientId: callerEntraClientId
          openIdIssuer: '${environment().authentication.loginEndpoint}${tenant().tenantId}/v2.0'
        }
        validation: {
          allowedAudiences: [
            'api://${callerEntraClientId}'
            callerEntraClientId
          ]
        }
      }
    }
  }
}

resource logicAppDiagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (!empty(existingLogAnalyticsWorkspaceId) && !skipDiagnosticSettings) {
  name: 'diag-${logicAppName}'
  scope: logicApp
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

var createPe = enableLogicAppPrivateEndpoint && !empty(privateEndpointSubnetId) && logicAppPublicNetworkAccess == 'Disabled'
var effectivePeRg = !empty(privateEndpointResourceGroup) ? privateEndpointResourceGroup : resourceGroup().name
var uniqueSuffix = uniqueString(subscription().subscriptionId, resourceGroup().id, logicAppName)

module logicAppPrivateEndpoint '../../infra/appservice/shared-private-endpoints.bicep' = if (createPe) {
  name: 'logic-mail-pe-${uniqueSuffix}'
  scope: resourceGroup(subscription().subscriptionId, effectivePeRg)
  params: {
    location: location
    tags: tags
    privateEndpointSubnetId: privateEndpointSubnetId
    createWebAppPrivateEndpoint: true
    webAppId: logicApp.id
    webAppName: logicApp.name
    sitesPrivateDnsZoneId: sitesPrivateDnsZoneId
  }
}

module storageRbac '../../infra/appservice/storage-setup.bicep' = if (assignDataPlaneRbac) {
  name: 'logic-mail-st-rbac-${uniqueSuffix}'
  scope: resourceGroup(storageSubId, storageRgName)
  params: {
    storageAccountName: storageAccountName
    containerName: 'logic-mail-relay'
    tableName: 'logicmailrelaystate'
    queuePrefix: 'logic-mail-'
    principalId: effectiveIdentityPrincipalId
    assignRbac: true
    resourceScopedRbac: false
    blobRoleId: 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
    createStorageChildResources: false
  }
}

output logicAppName string = logicApp.name
output logicAppResourceId string = logicApp.id
output logicAppHostName string = logicApp.properties.defaultHostName
output managedIdentityId string = effectiveIdentityId
output managedIdentityName string = effectiveIdentityName
output managedIdentityClientId string = effectiveIdentityClientId
output principalId string = effectiveIdentityPrincipalId
output logicAppPrivateEndpointId string = createPe ? logicAppPrivateEndpoint!.outputs.webAppPrivateEndpointId : ''
