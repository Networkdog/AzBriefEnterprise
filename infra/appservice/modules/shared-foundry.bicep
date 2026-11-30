// Access on the SHARED Microsoft Foundry account for the AzBrief control-plane identity.
// Deployed into the Foundry account's resource group by main.bicep.

targetScope = 'resourceGroup'

@description('Existing Foundry (Microsoft.CognitiveServices/accounts) name.')
param foundryAccountName string

@description('Principal ID of the AzBrief user-assigned managed identity.')
param principalId string

// "Foundry User" (formerly Azure AI User): invoke the Hosted Agent through the project
// Responses API and list agents. Nothing that can change a deployment or model.
var foundryUser = '53ca6127-db72-4b80-b1b0-d745d6d5456d'

resource foundryAccount 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = {
  name: foundryAccountName
}

resource foundryUserAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: foundryAccount
  name: guid(foundryAccount.id, principalId, foundryUser)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUser)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}
