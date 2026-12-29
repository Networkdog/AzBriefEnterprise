// Stores application secrets (admin password override, Entra secret) in Key Vault via ARM
// only when non-empty, and optionally grants least-privilege Key Vault Secrets User RBAC when assignRbac == true.
targetScope = 'resourceGroup'

param keyVaultName string
param secretName string
@secure()
param adminPassword string = ''
param storeSecret bool = false
param entraClientSecretName string = ''
@secure()
param entraClientSecret string = ''
param principalId string
param assignRbac bool = false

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

resource entraSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (!empty(entraClientSecretName) && !empty(entraClientSecret)) {
  parent: keyVault
  name: entraClientSecretName
  properties: {
    value: entraClientSecret
    contentType: 'text/plain'
  }
}

// The vault belongs to this app alone, and the app may need more than one of its secrets.
resource vaultSecretsUserRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (assignRbac) {
  name: guid(keyVault.id, principalId, keyVaultSecretsUserRoleId)
  scope: keyVault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsUserRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

output vaultUri string = keyVault.properties.vaultUri
