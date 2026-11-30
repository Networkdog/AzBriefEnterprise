// Shared platform foundation for development / POC testing of the KT App Service topology.
//
// In KT production, the customer platform team pre-creates the VNet, subnets, shared Linux App
// Service Plan, shared Storage Account + Private Endpoint, shared Key Vault + Private Endpoint,
// and Microsoft Foundry. This template provisions an equivalent private-endpoint + VNet foundation
// in a developer or POC subscription so `main.bicep` can be tested end-to-end under identical
// network rules:
//   * snet-appsvc: delegated to Microsoft.Web/serverFarms (outbound VNet integration + internet)
//   * snet-pe:     Private Endpoints for Storage Blob and Key Vault (publicNetworkAccess Disabled)
//   * snet-client: Microsoft.Web service endpoint for Selected VNet inbound access testing

targetScope = 'resourceGroup'

@minLength(2)
@maxLength(12)
param baseName string = 'azbrief'

param location string = resourceGroup().location

param vnetName string = 'vnet-${baseName}-appsvc'
param vnetAddressPrefix string = '10.60.0.0/24'
param appServiceSubnetName string = 'snet-appsvc'
param appServiceSubnetPrefix string = '10.60.0.0/26'
param privateEndpointSubnetName string = 'snet-pe'
param privateEndpointSubnetPrefix string = '10.60.0.64/27'
param clientSubnetName string = 'snet-client'
param clientSubnetPrefix string = '10.60.0.96/27'

param appServicePlanName string = 'asp-${baseName}-shared'

@allowed([
  'B1'
  'B2'
  'S1'
  'P0v3'
  'P1v3'
])
param appServicePlanSku string = 'B1'

param storageAccountName string = ''
param keyVaultName string = ''

param tags object = {
  application: 'azbrief-enterprise'
  hosting: 'app-service-foundation'
}

var suffix = take(uniqueString(resourceGroup().id), 5)
var effectiveStorageName = empty(storageAccountName) ? 'st${replace(baseName, '-', '')}${suffix}' : storageAccountName
var effectiveKeyVaultName = empty(keyVaultName) ? 'kv-${baseName}-${suffix}' : keyVaultName

resource appServiceNsg 'Microsoft.Network/networkSecurityGroups@2023-11-01' = {
  name: '${vnetName}-${appServiceSubnetName}-nsg-${location}'
  location: location
  tags: tags
}

resource peNsg 'Microsoft.Network/networkSecurityGroups@2023-11-01' = {
  name: '${vnetName}-${privateEndpointSubnetName}-nsg-${location}'
  location: location
  tags: tags
}

resource clientNsg 'Microsoft.Network/networkSecurityGroups@2023-11-01' = {
  name: '${vnetName}-${clientSubnetName}-nsg-${location}'
  location: location
  tags: tags
}

resource vnet 'Microsoft.Network/virtualNetworks@2023-11-01' = {
  name: vnetName
  location: location
  tags: tags
  properties: {
    addressSpace: {
      addressPrefixes: [
        vnetAddressPrefix
      ]
    }
    subnets: [
      {
        name: appServiceSubnetName
        properties: {
          addressPrefix: appServiceSubnetPrefix
          networkSecurityGroup: {
            id: appServiceNsg.id
          }
          delegations: [
            {
              name: 'delegation'
              properties: {
                serviceName: 'Microsoft.Web/serverFarms'
              }
            }
          ]
        }
      }
      {
        name: privateEndpointSubnetName
        properties: {
          addressPrefix: privateEndpointSubnetPrefix
          networkSecurityGroup: {
            id: peNsg.id
          }
          privateEndpointNetworkPolicies: 'Disabled'
        }
      }
      {
        name: clientSubnetName
        properties: {
          addressPrefix: clientSubnetPrefix
          networkSecurityGroup: {
            id: clientNsg.id
          }
          serviceEndpoints: [
            {
              service: 'Microsoft.Web'
            }
          ]
        }
      }
    ]
  }
}

resource appServicePlan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: appServicePlanName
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

resource storageAccount 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: effectiveStorageName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_LRS'
  }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    publicNetworkAccess: 'Disabled'
    networkAcls: {
      bypass: 'AzureServices'
      defaultAction: 'Deny'
    }
  }
}

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: effectiveKeyVaultName
  location: location
  tags: tags
  properties: {
    tenantId: tenant().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    publicNetworkAccess: 'Disabled'
    networkAcls: {
      bypass: 'AzureServices'
      defaultAction: 'Deny'
    }
  }
}

resource blobDnsZone 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: 'privatelink.blob.${environment().suffixes.storage}'
  location: 'global'
  tags: tags
}

resource blobDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: blobDnsZone
  name: 'link-appsvc'
  location: 'global'
  properties: {
    registrationEnabled: false
    virtualNetwork: {
      id: vnet.id
    }
  }
}

resource kvDnsZone 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: 'privatelink.vaultcore.azure.net'
  location: 'global'
  tags: tags
}

resource kvDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: kvDnsZone
  name: 'link-appsvc'
  location: 'global'
  properties: {
    registrationEnabled: false
    virtualNetwork: {
      id: vnet.id
    }
  }
}

resource blobPe 'Microsoft.Network/privateEndpoints@2023-11-01' = {
  name: 'pe-${baseName}-blob'
  location: location
  tags: tags
  properties: {
    subnet: {
      id: '${vnet.id}/subnets/${privateEndpointSubnetName}'
    }
    privateLinkServiceConnections: [
      {
        name: 'blob'
        properties: {
          privateLinkServiceId: storageAccount.id
          groupIds: [
            'blob'
          ]
        }
      }
    ]
  }
}

resource blobPeDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2023-11-01' = {
  parent: blobPe
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [
      {
        name: 'blob'
        properties: {
          privateDnsZoneId: blobDnsZone.id
        }
      }
    ]
  }
}

resource kvPe 'Microsoft.Network/privateEndpoints@2023-11-01' = {
  name: 'pe-${baseName}-kv'
  location: location
  tags: tags
  properties: {
    subnet: {
      id: '${vnet.id}/subnets/${privateEndpointSubnetName}'
    }
    privateLinkServiceConnections: [
      {
        name: 'vault'
        properties: {
          privateLinkServiceId: keyVault.id
          groupIds: [
            'vault'
          ]
        }
      }
    ]
  }
}

resource kvPeDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2023-11-01' = {
  parent: kvPe
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [
      {
        name: 'vault'
        properties: {
          privateDnsZoneId: kvDnsZone.id
        }
      }
    ]
  }
}

output appServicePlanResourceId string = appServicePlan.id
output storageAccountResourceId string = storageAccount.id
output keyVaultResourceId string = keyVault.id
output appServiceSubnetResourceId string = '${vnet.id}/subnets/${appServiceSubnetName}'
output privateEndpointSubnetResourceId string = '${vnet.id}/subnets/${privateEndpointSubnetName}'
output clientSubnetResourceId string = '${vnet.id}/subnets/${clientSubnetName}'
