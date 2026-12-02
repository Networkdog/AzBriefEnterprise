// Standalone / CI Storage setup module.
// Skipped by default on shared KT customer deployments (provisionStorageResources = false, assignDataPlaneRbac = false)
// because AzBrief's User-Assigned Managed Identity lazily creates its private container at runtime.
targetScope = 'resourceGroup'

param storageAccountName string
param containerName string
param tableName string = ''
param queuePrefix string = ''
param queueRoles array = []
param principalId string
param assignRbac bool = false
param resourceScopedRbac bool = true
param blobRoleId string = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
param createStorageChildResources bool = true

var tableDataContributorRoleId = '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
var queueDataContributorRoleId = '974c5e8b-45b9-4653-ba55-5f855dd0fb88'

resource storage 'Microsoft.Storage/storageAccounts@2025-06-01' existing = {
  name: storageAccountName
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2025-06-01' existing = if (createStorageChildResources || (assignRbac && resourceScopedRbac)) {
  parent: storage
  name: 'default'
}

resource artifactsContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2025-06-01' = if (createStorageChildResources) {
  parent: blobService
  name: containerName
  properties: {
    publicAccess: 'None'
  }
}

resource tableService 'Microsoft.Storage/storageAccounts/tableServices@2025-06-01' existing = if (createStorageChildResources && !empty(tableName)) {
  parent: storage
  name: 'default'
}

resource stateTable 'Microsoft.Storage/storageAccounts/tableServices/tables@2025-06-01' = if (createStorageChildResources && !empty(tableName)) {
  parent: tableService
  name: tableName
}

resource queueService 'Microsoft.Storage/storageAccounts/queueServices@2025-06-01' existing = if (createStorageChildResources && !empty(queueRoles)) {
  parent: storage
  name: 'default'
}

resource queues 'Microsoft.Storage/storageAccounts/queueServices/queues@2025-06-01' = [
  for role in (createStorageChildResources ? queueRoles : []): {
    parent: queueService
    name: '${queuePrefix}${role}'
  }
]

resource containerBlobRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (assignRbac && resourceScopedRbac && createStorageChildResources) {
  name: guid(artifactsContainer!.id, principalId, blobRoleId)
  scope: artifactsContainer
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

resource accountBlobRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (assignRbac && !resourceScopedRbac) {
  name: guid(storage.id, principalId, blobRoleId)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

resource accountTableRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (assignRbac && !resourceScopedRbac && !empty(tableName)) {
  name: guid(storage.id, principalId, tableDataContributorRoleId)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', tableDataContributorRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

resource accountQueueRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (assignRbac && !resourceScopedRbac && !empty(queuePrefix)) {
  name: guid(storage.id, principalId, queueDataContributorRoleId)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', queueDataContributorRoleId)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}
