// Blob container and least-privilege access on the SHARED Storage Account.
// Deployed into the storage account's resource group by main.bicep.

targetScope = 'resourceGroup'

@description('Existing shared Storage Account name.')
param storageAccountName string

@description('Principal ID of the AzBrief user-assigned managed identity.')
param principalId string

@description('Single private container holding state blobs (state/*) and archive entries (entries/*).')
param blobContainerName string

var storageBlobDataContributor = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'

resource storageAccount 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: storageAccountName
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' existing = {
  parent: storageAccount
  name: 'default'
}

// Container is created through the control plane, so this works even when the account's
// data plane is reachable only through private endpoints.
resource appContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: blobContainerName
  properties: {
    publicAccess: 'None'
  }
}

// Scoped to the single AzBrief container: the shared account may hold other teams' data.
resource containerContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: appContainer
  name: guid(appContainer.id, principalId, storageBlobDataContributor)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', storageBlobDataContributor)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}
