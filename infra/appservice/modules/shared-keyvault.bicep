// Secrets and access on the SHARED Key Vault (Azure RBAC authorization model).
// Deployed into the vault's resource group by main.bicep.
//
// Secrets are written through the Key Vault ARM resource, i.e. the management plane, so a
// vault whose data plane is private-endpoint-only still accepts them. A secret is only written
// when its value is supplied; an empty value leaves the existing secret untouched.

targetScope = 'resourceGroup'

@description('Existing shared Key Vault name.')
param keyVaultName string

@description('Principal ID of the AzBrief user-assigned managed identity.')
param principalId string

param apiKeySecretName string

@secure()
param apiKey string = ''

param adminEntraClientSecretName string

@secure()
param adminEntraClientSecret string = ''

var keyVaultSecretsUser = '4633458b-17de-408a-b874-0445c86b69e6'

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: keyVaultName
}

// Read-only secret access for the app's Key Vault references.
resource secretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: keyVault
  name: guid(keyVault.id, principalId, keyVaultSecretsUser)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsUser)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

resource apiKeySecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (!empty(apiKey)) {
  parent: keyVault
  name: apiKeySecretName
  properties: {
    value: apiKey
    contentType: 'text/plain'
  }
}

resource adminEntraClientSecretResource 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (!empty(adminEntraClientSecret)) {
  parent: keyVault
  name: adminEntraClientSecretName
  properties: {
    value: adminEntraClientSecret
    contentType: 'text/plain'
  }
}
