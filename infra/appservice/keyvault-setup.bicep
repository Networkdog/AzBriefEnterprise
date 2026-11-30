// Stores application secrets (admin password override, API key, Entra secret) in Key Vault via ARM
// only when non-empty, and optionally grants least-privilege Key Vault Secrets User RBAC when assignRbac == true.
targetScope = 'resourceGroup'

param keyVaultName string
param secretName string
@secure()
param adminPassword string = ''
param storeSecret bool = false
param apiKeySecretName string = ''
@secure()
param apiKey string = ''
param entraClientSecretName string = ''
@secure()
param entraClientSecret string = ''
param principalId string
param assignRbac bool = false
param secretScopedRbac bool = true

var keyVaultSecretsUserRoleId = '4633458b-17de-408a-b874-0445c86b69e6'

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: keyVaultName
}

resource passwordSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (storeSecret && !empty(adminPassword)) {
  parent: keyVault
  name: secretName
  properties: {
    value: adminPassword
    contentType: 'text/plain'
  }
}

resource passwordSecretRef 'Microsoft.KeyVault/vaults/secrets@2023-07-01' existing = if (storeSecret) {
  parent: keyVault
  name: secretName
}

resource apiKeySecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (!empty(apiKeySecretName) && !empty(apiKey)) {
  parent: keyVault
  name: apiKeySecretName
  properties: {
    value: apiKey
    contentType: 'text/plain'
  }
}

resource entraSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (!empty(entraClientSecretName) && !empty(entraClientSecret)) {
  parent: keyVault
  name: entraClientSecretName
  properties: {
    value: entraClientSecret
    contentType: 'text/plain'
  }
}

resource singleSecretUserRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (assignRbac && storeSecret && secretScopedRbac) {
  name: guid(keyVault.id, secretName, principalId, keyVaultSecretsUserRoleId)
  scope: passwordSecretRef
  dependsOn: [
    passwordSecret
  ]
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsUserRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

resource vaultSecretsUserRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (assignRbac && (!secretScopedRbac || !storeSecret)) {
  name: guid(keyVault.id, principalId, keyVaultSecretsUserRoleId)
  scope: keyVault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsUserRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

output vaultUri string = keyVault.properties.vaultUri
