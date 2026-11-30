// Telemetry access on an EXISTING Application Insights component.
// Deployed into the component's resource group by main.bicep.

targetScope = 'resourceGroup'

@description('Existing Application Insights component name.')
param applicationInsightsName string

@description('Principal ID of the AzBrief user-assigned managed identity.')
param principalId string

var monitoringMetricsPublisher = '3913510d-42f4-4e42-8a64-420c390055eb'

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: applicationInsightsName
}

// Components created with local auth disabled need this role, otherwise the exporter keeps
// retrying "Unauthorized" and floods the log stream.
resource publisher 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: appInsights
  name: guid(appInsights.id, principalId, monitoringMetricsPublisher)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', monitoringMetricsPublisher)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

output connectionString string = appInsights.properties.ConnectionString
