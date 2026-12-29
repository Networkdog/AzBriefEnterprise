"""A synthetic retail company for offline evaluations.

Every name, identifier, and setting is invented. The resources imitate the property layout of
Azure Resource Graph closely enough for the researcher to inspect configuration, not just
existence, so report quality can be judged without access to a customer tenant.
"""

from __future__ import annotations

import random
from typing import Any, Optional

ORGANIZATION = (
    "한빛리테일(가상 기업)은 전국 매장 340곳과 온라인몰을 운영하는 유통 기업입니다. 온라인몰(shop), "
    "주문·결제(order), 매출 분석(data), ERP(erp)를 Azure Korea Central에서 운영하고, 사내 데이터센터와는 "
    "ExpressRoute로 연결합니다. 11월 할인 행사 기간에는 평소의 6배까지 주문이 몰립니다. 결제 시스템은 "
    "전자금융감독규정과 PCI DSS 심사를 받으며, 운영 변경은 매주 수요일 새벽 점검 시간에만 적용합니다. "
    "플랫폼팀 6명이 네트워크와 공용 서비스를, 각 업무팀이 애플리케이션을 담당합니다."
)

_PROD = "11111111-1111-4111-8111-111111111111"
_HUB = "22222222-2222-4222-8222-222222222222"
_DEV = "33333333-3333-4333-8333-333333333333"
_NAMES = {_PROD: "hanbit-prod", _HUB: "hanbit-platform", _DEV: "hanbit-dev"}
_GROUPS = {
    "rg-shop-prod-krc": (_PROD, {"workload": "온라인몰", "env": "prod", "owner": "shop-team"}),
    "rg-order-prod-krc": (_PROD, {"workload": "주문·결제", "env": "prod", "compliance": "PCI-DSS"}),
    "rg-data-prod-krc": (_PROD, {"workload": "매출 분석", "env": "prod", "owner": "data-team"}),
    "rg-erp-prod-krc": (_PROD, {"workload": "ERP", "env": "prod", "maintenance": "수요일 02-05시"}),
    "rg-partner-prod-krc": (_PROD, {"workload": "협력사 파일 교환", "env": "prod"}),
    "rg-hub-krc": (_HUB, {"workload": "네트워크 허브", "owner": "platform-team"}),
    "rg-ai-krc": (_HUB, {"workload": "고객센터 AI 상담", "env": "pilot"}),
    "rg-dev-krc": (_DEV, {"workload": "개발·검증", "env": "dev"}),
}


def _resource(
    name: str,
    resource_type: str,
    group: str,
    properties: Optional[dict[str, Any]] = None,
    *,
    sku: Optional[dict[str, Any]] = None,
    kind: str = "",
    zones: Optional[list[str]] = None,
    location: str = "koreacentral",
) -> dict[str, Any]:
    subscription, tags = _GROUPS[group]
    namespace, _, path = resource_type.partition("/")
    parts = path.split("/")
    names = name.split("/")
    segments = "/".join(f"{part}/{item}" for part, item in zip(parts, names))
    return {
        "id": f"/subscriptions/{subscription}/resourceGroups/{group}/providers/{namespace}/{segments}",
        "name": name,
        "type": resource_type.lower(),
        "location": location,
        "resourceGroup": group,
        "subscriptionId": subscription,
        "kind": kind,
        "sku": sku,
        "zones": zones,
        "tags": tags,
        "identity": None,
        "properties": {"provisioningState": "Succeeded", **(properties or {})},
    }


_PLAN_TIERS = {"asp-order-prod": "PremiumV3", "asp-dev": "Dynamic"}


def _site(
    name: str, group: str, plan: str, kind: str, runtime: str, **extra: Any
) -> dict[str, Any]:
    linux_runtime = runtime if "linux" in kind else ""
    group_id = f"/subscriptions/{_GROUPS[group][0]}/resourceGroups/{group}"
    return _resource(
        name,
        "Microsoft.Web/sites",
        group,
        {
            "state": "Running",
            "httpsOnly": True,
            "publicNetworkAccess": "Enabled",
            "reserved": "linux" in kind,
            "serverFarmId": f"{group_id}/providers/Microsoft.Web/serverfarms/{plan}",
            "sku": _PLAN_TIERS[plan],
            "siteProperties": {
                "properties": [
                    {"name": "LinuxFxVersion", "value": linux_runtime},
                    {"name": "WindowsFxVersion", "value": None},
                ]
            },
            "siteConfig": {
                "linuxFxVersion": linux_runtime,
                "minTlsVersion": None,
                "javaVersion": None,
                "netFrameworkVersion": None,
            },
            **extra,
        },
        kind=kind,
    )


_LINUX_SETTINGS = {
    "MinTlsVersion": "1.2",
    "FtpsState": "Disabled",
    "Http20Enabled": True,
    "LinuxFxVersion": "#######",
    "JavaVersion": None,
    "NetFrameworkVersion": "v4.0",
    "NodeVersion": "",
}
_WINDOWS_SETTINGS = {
    **_LINUX_SETTINGS,
    "MinTlsVersion": "1.0",
    "FtpsState": "AllAllowed",
    "Http20Enabled": False,
    "LinuxFxVersion": "",
}
_SITE_SETTINGS = {
    "functionapp": {**_WINDOWS_SETTINGS, "JavaVersion": "1.8"},
    "app": {**_WINDOWS_SETTINGS, "NetFrameworkVersion": "v8.0"},
}


def _site_settings(resources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows of AppServiceResources, the only table that shows the runtime of Windows apps."""
    return [
        {
            **site,
            "id": f"{site['id']}/config/web",
            "type": "microsoft.web/sites/config",
            "kind": "",
            "sku": None,
            "tags": None,
            "properties": _SITE_SETTINGS.get(site["kind"], _LINUX_SETTINGS),
        }
        for site in resources
        if site["type"] == "microsoft.web/sites"
    ]


def _storage(name: str, group: str, sku: str, **extra: Any) -> dict[str, Any]:
    kind = extra.pop("kind", "StorageV2")
    return _resource(
        name,
        "Microsoft.Storage/storageAccounts",
        group,
        {
            "minimumTlsVersion": "TLS1_2",
            "supportsHttpsTrafficOnly": True,
            "publicNetworkAccess": "Enabled",
            "allowBlobPublicAccess": False,
            "allowSharedKeyAccess": True,
            "isHnsEnabled": False,
            "isSftpEnabled": False,
            "accessTier": "Hot",
            "networkAcls": {"defaultAction": "Allow", "ipRules": []},
            **extra,
        },
        sku={"name": sku, "tier": sku.split("_")[0]},
        kind=kind,
    )


def _virtual_machine(
    name: str, group: str, size: str, publisher: str, offer: str, sku: str, **extra: Any
) -> dict[str, Any]:
    windows = "Windows" in publisher or "SQL" in publisher
    data_disks = extra.pop("data_disks", ())

    def disk(suffix: str, storage: str, size_gb: int) -> dict[str, Any]:
        disk_name = f"{name}-{suffix}"
        disk_id = (
            f"/subscriptions/{_GROUPS[group][0]}/resourceGroups/{group}"
            f"/providers/Microsoft.Compute/disks/{disk_name}"
        )
        managed = {"id": disk_id, "storageAccountType": storage}
        return {"name": disk_name, "diskSizeGB": size_gb, "managedDisk": managed}

    return _resource(
        name,
        "Microsoft.Compute/virtualMachines",
        group,
        {
            "hardwareProfile": {"vmSize": size},
            "storageProfile": {
                "imageReference": {"publisher": publisher, "offer": offer, "sku": sku},
                "osDisk": {
                    "osType": "Windows" if windows else "Linux",
                    **disk("os", "Premium_LRS", 128),
                },
                "dataDisks": [
                    {"lun": lun, **disk(f"data{lun}", storage, size_gb)}
                    for lun, (storage, size_gb) in enumerate(data_disks)
                ],
            },
            "licenseType": "Windows_Server" if windows else None,
            **extra,
        },
    )


def _disks(resources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Managed disks of the virtual machines; Azure lists them as resources of their own."""
    rows = []
    for machine in resources:
        if machine["type"] != "microsoft.compute/virtualmachines":
            continue
        profile = machine["properties"]["storageProfile"]
        for disk in (profile["osDisk"], *profile["dataDisks"]):
            storage = disk["managedDisk"]["storageAccountType"]
            rows.append(
                {
                    **machine,
                    "id": disk["managedDisk"]["id"],
                    "name": disk["name"],
                    "type": "microsoft.compute/disks",
                    "sku": {"name": storage, "tier": storage.split("_")[0]},
                    "managedBy": machine["id"],
                    "properties": {"diskState": "Attached", "diskSizeGB": disk["diskSizeGB"]},
                }
            )
    return rows


def _cluster(name: str, group: str, version: str, tier: str, **extra: Any) -> dict[str, Any]:
    pool = {
        "vmSize": "Standard_D4ds_v5",
        "osType": "Linux",
        "osSKU": "Ubuntu",
        "nodeImageVersion": "AKSUbuntu-2204gen2containerd-202611.03.0",
        "enableAutoScaling": True,
        "availabilityZones": ["1", "2", "3"],
    }
    return _resource(
        name,
        "Microsoft.ContainerService/managedClusters",
        group,
        {
            "kubernetesVersion": version,
            "currentKubernetesVersion": version,
            "networkProfile": {
                "networkPlugin": "azure",
                "networkPluginMode": "overlay",
                "networkPolicy": "calico",
                "networkDataplane": "azure",
                "outboundType": "loadBalancer",
                "loadBalancerSku": "standard",
            },
            "agentPoolProfiles": [
                {
                    **pool,
                    "name": "system",
                    "mode": "System",
                    "count": 3,
                    "minCount": 3,
                    "maxCount": 5,
                },
                {**pool, "name": "apps", "mode": "User", "count": 8, "minCount": 6, "maxCount": 40},
            ],
            "apiServerAccessProfile": {"enablePrivateCluster": False},
            "autoUpgradeProfile": {"upgradeChannel": "patch", "nodeOSUpgradeChannel": "NodeImage"},
            "addonProfiles": {
                "omsagent": {"enabled": True},
                "azureKeyvaultSecretsProvider": {"enabled": True},
                "ingressApplicationGateway": {"enabled": tier == "Standard"},
            },
            "oidcIssuerProfile": {"enabled": True},
            "securityProfile": {"workloadIdentity": {"enabled": True}},
            "disableLocalAccounts": False,
            **extra,
        },
        sku={"name": "Base", "tier": tier},
    )


def _private_endpoint(name: str, group: str, target: str, sub_resource: str) -> dict[str, Any]:
    return _resource(
        name,
        "Microsoft.Network/privateEndpoints",
        group,
        {
            "privateLinkServiceConnections": [
                {"properties": {"privateLinkServiceId": target, "groupIds": [sub_resource]}}
            ]
        },
    )


def _resources() -> list[dict[str, Any]]:
    shop, order, data = "rg-shop-prod-krc", "rg-order-prod-krc", "rg-data-prod-krc"
    erp, partner, hub = "rg-erp-prod-krc", "rg-partner-prod-krc", "rg-hub-krc"
    ai, dev = "rg-ai-krc", "rg-dev-krc"
    zones = ["1", "2", "3"]
    rows = [
        # 온라인몰
        _cluster("aks-shop-prod", shop, "1.32.7", "Standard"),
        _resource(
            "agw-shop-prod",
            "Microsoft.Network/applicationGateways",
            shop,
            {
                "sku": {"name": "WAF_v2", "tier": "WAF_v2"},
                "autoscaleConfiguration": {"minCapacity": 2, "maxCapacity": 20},
                "sslPolicy": {"policyType": "Predefined", "policyName": "AppGwSslPolicy20170401S"},
                "enableHttp2": True,
            },
            zones=zones,
        ),
        _resource(
            "afd-shop-prod",
            "Microsoft.Cdn/profiles",
            shop,
            {"frontDoorId": "00000000-0000-4000-8000-000000000001"},
            sku={"name": "Premium_AzureFrontDoor"},
            location="global",
        ),
        _resource(
            "sql-shop-prod",
            "Microsoft.Sql/servers",
            shop,
            {"version": "12.0", "minimalTlsVersion": "1.2", "publicNetworkAccess": "Disabled"},
        ),
        _resource(
            "sql-shop-prod/shopdb",
            "Microsoft.Sql/servers/databases",
            shop,
            {
                "status": "Online",
                "zoneRedundant": True,
                "currentServiceObjectiveName": "BC_Gen5_8",
                "maxSizeBytes": 1099511627776,
                "readScale": "Enabled",
            },
            sku={"name": "BC_Gen5", "tier": "BusinessCritical", "capacity": 8},
        ),
        _resource(
            "redis-shop-prod",
            "Microsoft.Cache/Redis",
            shop,
            {
                "redisVersion": "6.0",
                "sku": {"name": "Premium", "family": "P", "capacity": 2},
                "minimumTlsVersion": "1.2",
                "publicNetworkAccess": "Disabled",
                "shardCount": 2,
            },
            zones=zones,
        ),
        _storage("stshopimages", shop, "Standard_ZRS", allowBlobPublicAccess=True),
        _resource(
            "kv-shop-prod",
            "Microsoft.KeyVault/vaults",
            shop,
            {
                "sku": {"family": "A", "name": "standard"},
                "enableRbacAuthorization": True,
                "enablePurgeProtection": True,
                "publicNetworkAccess": "Disabled",
            },
        ),
        _resource(
            "acrhanbitprod",
            "Microsoft.ContainerRegistry/registries",
            shop,
            {
                "loginServer": "acrhanbitprod.azurecr.io",
                "zoneRedundancy": "Enabled",
                "publicNetworkAccess": "Disabled",
                "adminUserEnabled": False,
            },
            sku={"name": "Premium", "tier": "Premium"},
        ),
        # 주문·결제
        _resource(
            "asp-order-prod",
            "Microsoft.Web/serverfarms",
            order,
            {"numberOfWorkers": 3, "zoneRedundant": True, "reserved": True},
            sku={"name": "P1v3", "tier": "PremiumV3", "capacity": 3},
            kind="linux",
        ),
        _site("func-order-api", order, "asp-order-prod", "functionapp,linux", "Java|11"),
        _site(
            "func-settlement",
            order,
            "asp-order-prod",
            "functionapp,linux",
            "Java|17",
            publicNetworkAccess="Disabled",
        ),
        _site("func-notify", order, "asp-order-prod", "functionapp,linux", "DOTNET-ISOLATED|8.0"),
        _site("app-order-admin", order, "asp-order-prod", "app,linux", "NODE|20-lts"),
        _resource(
            "sb-order-prod",
            "Microsoft.ServiceBus/namespaces",
            order,
            {
                "minimumTlsVersion": "1.2",
                "publicNetworkAccess": "Enabled",
                "disableLocalAuth": False,
                "zoneRedundant": True,
            },
            sku={"name": "Standard", "tier": "Standard"},
        ),
        _resource(
            "psql-order-prod",
            "Microsoft.DBforPostgreSQL/flexibleServers",
            order,
            {
                "version": "13",
                "state": "Ready",
                "highAvailability": {"mode": "ZoneRedundant", "state": "Healthy"},
                "backup": {"backupRetentionDays": 14, "geoRedundantBackup": "Disabled"},
                "storage": {"storageSizeGB": 1024, "autoGrow": "Enabled"},
                "network": {"publicNetworkAccess": "Disabled"},
                "maintenanceWindow": {"customWindow": "Enabled", "dayOfWeek": 3, "startHour": 17},
            },
            sku={"name": "Standard_D8ds_v5", "tier": "GeneralPurpose"},
        ),
        _resource(
            "cosmos-order-prod",
            "Microsoft.DocumentDB/databaseAccounts",
            order,
            {
                "databaseAccountOfferType": "Standard",
                "backupPolicy": {
                    "type": "Periodic",
                    "periodicModeProperties": {
                        "backupIntervalInMinutes": 240,
                        "backupRetentionIntervalInHours": 8,
                    },
                },
                "publicNetworkAccess": "Enabled",
                "disableLocalAuth": False,
                "enableAutomaticFailover": True,
                "locations": [{"locationName": "Korea Central", "isZoneRedundant": True}],
                "minimalTlsVersion": "Tls12",
            },
            kind="GlobalDocumentDB",
        ),
        _resource(
            "kv-order-prod",
            "Microsoft.KeyVault/vaults",
            order,
            {
                "sku": {"family": "A", "name": "premium"},
                "enableRbacAuthorization": False,
                "enablePurgeProtection": True,
                "publicNetworkAccess": "Enabled",
            },
        ),
        _resource(
            "apim-hanbit-prod",
            "Microsoft.ApiManagement/service",
            order,
            {
                "platformVersion": "stv2.1",
                "virtualNetworkType": "Internal",
                "publicNetworkAccess": "Enabled",
            },
            sku={"name": "Premium", "capacity": 2},
            zones=["1", "2"],
        ),
        # 매출 분석
        _resource(
            "dbw-data-prod",
            "Microsoft.Databricks/workspaces",
            data,
            {
                "publicNetworkAccess": "Enabled",
                "requiredNsgRules": "AllRules",
                "parameters": {
                    "enableNoPublicIp": {"value": True},
                    "customVirtualNetworkId": {"value": ".../virtualNetworks/vnet-data-prod"},
                },
            },
            sku={"name": "premium"},
        ),
        _storage(
            "stdatalakeprod",
            data,
            "Standard_ZRS",
            isHnsEnabled=True,
            publicNetworkAccess="Disabled",
            networkAcls={"defaultAction": "Deny", "ipRules": []},
        ),
        _resource(
            "evhns-data-prod",
            "Microsoft.EventHub/namespaces",
            data,
            {
                "kafkaEnabled": True,
                "isAutoInflateEnabled": True,
                "maximumThroughputUnits": 20,
                "minimumTlsVersion": "1.2",
                "publicNetworkAccess": "Enabled",
            },
            sku={"name": "Standard", "tier": "Standard", "capacity": 4},
        ),
        _resource(
            "adf-data-prod", "Microsoft.DataFactory/factories", data, {"version": "2018-06-01"}
        ),
        _resource(
            "log-hanbit-prod",
            "Microsoft.OperationalInsights/workspaces",
            data,
            {"sku": {"name": "PerGB2018"}, "retentionInDays": 90},
        ),
        # ERP
        *(
            _virtual_machine(
                f"vm-erp-app0{number}",
                erp,
                "Standard_D8s_v3",
                "MicrosoftWindowsServer",
                "WindowsServer",
                "2016-Datacenter",
                availabilitySet={"id": ".../availabilitySets/avail-erp-app"},
            )
            for number in (1, 2)
        ),
        _virtual_machine(
            "vm-erp-db01",
            erp,
            "Standard_E16ds_v4",
            "MicrosoftSQLServer",
            "sql2019-ws2019",
            "enterprise",
            data_disks=(("Premium_LRS", 1024), ("Premium_LRS", 512)),
        ),
        _resource(
            "vm-erp-db01",
            "Microsoft.SqlVirtualMachine/sqlVirtualMachines",
            erp,
            {
                "sqlImageOffer": "SQL2019-WS2019",
                "sqlImageSku": "Enterprise",
                "sqlServerLicenseType": "AHUB",
            },
        ),
        _resource(
            "rsv-erp-prod",
            "Microsoft.RecoveryServices/vaults",
            erp,
            {
                "publicNetworkAccess": "Enabled",
                "redundancySettings": {"standardTierStorageRedundancy": "GeoRedundant"},
                "securitySettings": {"softDeleteSettings": {"softDeleteState": "Enabled"}},
            },
            sku={"name": "RS0", "tier": "Standard"},
        ),
        # 협력사 파일 교환
        _storage(
            "stpartnerfiles",
            partner,
            "Standard_LRS",
            isHnsEnabled=True,
            isSftpEnabled=True,
            isLocalUserEnabled=True,
            networkAcls={
                "defaultAction": "Deny",
                "ipRules": [{"value": "198.51.100.0/24"}, {"value": "203.0.113.16/28"}],
            },
        ),
        _resource(
            "logic-partner-ingest", "Microsoft.Logic/workflows", partner, {"state": "Enabled"}
        ),
        # 네트워크 허브
        *(
            _resource(
                name,
                "Microsoft.Network/virtualNetworks",
                group,
                {
                    "addressSpace": {"addressPrefixes": [prefix]},
                    "subnets": [{"name": item} for item in subnets],
                    "enableDdosProtection": False,
                },
            )
            for name, group, prefix, subnets in (
                ("vnet-hub-krc", hub, "10.0.0.0/20", ["AzureFirewallSubnet", "GatewaySubnet"]),
                ("vnet-shop-prod", shop, "10.10.0.0/16", ["snet-aks", "snet-agw", "snet-pe"]),
                ("vnet-order-prod", order, "10.20.0.0/16", ["snet-func", "snet-apim", "snet-pe"]),
                ("vnet-data-prod", data, "10.30.0.0/16", ["snet-dbw-public", "snet-dbw-private"]),
            )
        ),
        _resource(
            "afw-hub-krc",
            "Microsoft.Network/azureFirewalls",
            hub,
            {"sku": {"name": "AZFW_VNet", "tier": "Premium"}, "threatIntelMode": "Alert"},
            zones=zones,
        ),
        _resource(
            "vgw-hub-vpn",
            "Microsoft.Network/virtualNetworkGateways",
            hub,
            {
                "gatewayType": "Vpn",
                "vpnType": "RouteBased",
                "sku": {"name": "VpnGw2AZ", "tier": "VpnGw2AZ"},
                "activeActive": False,
                "enableBgp": False,
                "vpnClientConfiguration": {
                    "vpnClientProtocols": ["OpenVPN"],
                    "vpnAuthenticationTypes": ["AAD"],
                    "vpnClientAddressPool": {"addressPrefixes": ["172.16.10.0/24"]},
                },
            },
        ),
        _resource(
            "vgw-hub-er",
            "Microsoft.Network/virtualNetworkGateways",
            hub,
            {
                "gatewayType": "ExpressRoute",
                "sku": {"name": "ErGw1AZ", "tier": "ErGw1AZ"},
                "activeActive": False,
            },
        ),
        _resource(
            "erc-hanbit-idc",
            "Microsoft.Network/expressRouteCircuits",
            hub,
            {
                "serviceProviderProperties": {
                    "serviceProviderName": "KINX",
                    "peeringLocation": "Seoul",
                    "bandwidthInMbps": 1000,
                }
            },
            sku={"name": "Standard_MeteredData", "tier": "Standard", "family": "MeteredData"},
        ),
        _resource(
            "natgw-shop-prod",
            "Microsoft.Network/natGateways",
            shop,
            {"idleTimeoutInMinutes": 10},
            sku={"name": "Standard"},
        ),
        _resource("bas-hub-krc", "Microsoft.Network/bastionHosts", hub, sku={"name": "Standard"}),
        *(
            _resource(
                name,
                "Microsoft.Network/publicIPAddresses",
                group,
                {"publicIPAllocationMethod": "Static", "publicIPAddressVersion": "IPv4"},
                sku={"name": sku, "tier": "Regional"},
            )
            for name, group, sku in (
                ("pip-agw-shop", shop, "Standard"),
                ("pip-natgw-shop", shop, "Standard"),
                ("pip-vgw-hub", hub, "Standard"),
                ("pip-dev-jump", dev, "Basic"),
            )
        ),
        _private_endpoint("pe-sql-shop", shop, ".../servers/sql-shop-prod", "sqlServer"),
        _private_endpoint("pe-redis-shop", shop, ".../Redis/redis-shop-prod", "redisCache"),
        _private_endpoint("pe-dfs-datalake", data, ".../storageAccounts/stdatalakeprod", "dfs"),
        # AI 상담 시범 운영
        _resource(
            "aoai-hanbit-cs",
            "Microsoft.CognitiveServices/accounts",
            ai,
            {"publicNetworkAccess": "Disabled", "disableLocalAuth": True},
            sku={"name": "S0"},
            kind="OpenAI",
        ),
        _resource(
            "srch-hanbit-cs",
            "Microsoft.Search/searchServices",
            ai,
            {"replicaCount": 2, "partitionCount": 1, "publicNetworkAccess": "disabled"},
            sku={"name": "standard"},
        ),
        # 개발·검증
        _cluster("aks-shop-dev", dev, "1.31.11", "Free"),
        _virtual_machine(
            "vm-dev-jump01",
            dev,
            "Standard_B2ms",
            "Canonical",
            "0001-com-ubuntu-server-focal",
            "20_04-lts",
        ),
        _storage(
            "stdevtools01",
            dev,
            "Standard_LRS",
            kind="Storage",
            minimumTlsVersion="TLS1_0",
            allowBlobPublicAccess=True,
        ),
        _resource(
            "asp-dev",
            "Microsoft.Web/serverfarms",
            dev,
            sku={"name": "Y1", "tier": "Dynamic"},
            kind="functionapp",
        ),
        _site("func-dev-poc", dev, "asp-dev", "functionapp", "Java 1.8"),
        _resource(
            "psql-order-dev",
            "Microsoft.DBforPostgreSQL/flexibleServers",
            dev,
            {
                "version": "16",
                "highAvailability": {"mode": "Disabled"},
                "backup": {"backupRetentionDays": 7, "geoRedundantBackup": "Disabled"},
                "network": {"publicNetworkAccess": "Enabled"},
            },
            sku={"name": "Standard_B2s", "tier": "Burstable"},
        ),
    ]
    return rows


def sample_tables() -> dict[str, list[dict[str, Any]]]:
    """Resource Graph tables of the synthetic organization."""
    containers = [
        {
            "id": f"/subscriptions/{key}",
            "name": name,
            "type": "microsoft.resources/subscriptions",
            "subscriptionId": key,
            "tags": {},
        }
        for key, name in _NAMES.items()
    ]
    containers += [
        {
            "id": f"/subscriptions/{subscription}/resourceGroups/{group}",
            "name": group,
            "type": "microsoft.resources/subscriptions/resourcegroups",
            "subscriptionId": subscription,
            "resourceGroup": group,
            "location": "koreacentral",
            "tags": tags,
        }
        for group, (subscription, tags) in _GROUPS.items()
    ]
    resources = _resources()
    resources += _disks(resources)
    return {
        "Resources": resources,
        "AppServiceResources": _site_settings(resources),
        "ResourceContainers": containers,
    }


LARGE_ORGANIZATION = (
    "가온그룹(가상 기업)은 통신, 금융, 유통 계열사의 시스템 300여 개를 Azure Korea Central에서 운영합니다. "
    "워크로드마다 운영, 검증, 개발 구독을 따로 두고 구독 이름에 조직 번호와 시스템 이름을 넣습니다. "
    "플랫폼 조직이 정책과 네트워크를 관리하고, 각 시스템의 변경은 담당 팀이 월 1회 정기 점검 때 적용합니다."
)
_SYSTEMS = (
    "billing crm portal settlement coupon membership delivery inventory voicebot callcenter "
    "fraud ledger claims payroll erp dataplatform iot media ticket partner"
).split()
_MIX: tuple[tuple[int, str, dict[str, Any], Optional[dict[str, Any]], str], ...] = tuple(
    (weight, kind, {"provisioningState": "Succeeded", **properties}, sku, flavor)
    for weight, kind, properties, sku, flavor in (
        (
            3,
            "microsoft.web/sites",
            {"httpsOnly": True, "sku": "Dynamic", "siteConfig": {"linuxFxVersion": "Java|11"}},
            None,
            "functionapp,linux",
        ),
        (
            5,
            "microsoft.web/sites",
            {
                "httpsOnly": True,
                "sku": "ElasticPremium",
                "siteConfig": {"linuxFxVersion": "Java|17"},
            },
            None,
            "functionapp,linux",
        ),
        (
            4,
            "microsoft.web/sites",
            {
                "httpsOnly": True,
                "sku": "ElasticPremium",
                "siteConfig": {"linuxFxVersion": "Java|21"},
            },
            None,
            "functionapp,linux",
        ),
        (
            6,
            "microsoft.web/sites",
            {"httpsOnly": True, "sku": "Dynamic", "siteConfig": {"linuxFxVersion": "PYTHON|3.12"}},
            None,
            "functionapp,linux",
        ),
        (
            6,
            "microsoft.web/sites",
            {
                "httpsOnly": True,
                "sku": "PremiumV3",
                "siteConfig": {"linuxFxVersion": "NODE|22-lts"},
            },
            None,
            "app,linux",
        ),
        (
            1,
            "microsoft.web/sites",
            {"httpsOnly": True, "sku": "Dynamic", "siteConfig": {"linuxFxVersion": ""}},
            None,
            "functionapp",
        ),
        (
            3,
            "microsoft.web/sites",
            {"httpsOnly": True, "sku": "PremiumV3", "siteConfig": {"linuxFxVersion": ""}},
            None,
            "app",
        ),
        (
            2,
            "microsoft.storage/storageaccounts",
            {
                "minimumTlsVersion": "TLS1_0",
                "publicNetworkAccess": "Enabled",
                "allowSharedKeyAccess": True,
            },
            {"name": "Standard_LRS"},
            "StorageV2",
        ),
        (
            16,
            "microsoft.storage/storageaccounts",
            {
                "minimumTlsVersion": "TLS1_2",
                "publicNetworkAccess": "Disabled",
                "allowSharedKeyAccess": False,
            },
            {"name": "Standard_ZRS"},
            "StorageV2",
        ),
        (
            14,
            "microsoft.compute/virtualmachines",
            {
                "hardwareProfile": {"vmSize": "Standard_D4s_v5"},
                "storageProfile": {
                    "imageReference": {"publisher": "RedHat", "offer": "RHEL", "sku": "8_10"},
                    "osDisk": {
                        "osType": "Linux",
                        "managedDisk": {"storageAccountType": "Premium_LRS"},
                    },
                },
            },
            None,
            "",
        ),
        (
            6,
            "microsoft.compute/virtualmachines",
            {
                "hardwareProfile": {"vmSize": "Standard_D8s_v3"},
                "storageProfile": {
                    "imageReference": {
                        "publisher": "MicrosoftWindowsServer",
                        "offer": "WindowsServer",
                        "sku": "2019-Datacenter",
                    },
                    "osDisk": {
                        "osType": "Windows",
                        "managedDisk": {"storageAccountType": "Premium_LRS"},
                    },
                },
            },
            None,
            "",
        ),
        (24, "microsoft.compute/disks", {"diskState": "Attached"}, {"name": "Premium_LRS"}, ""),
        (24, "microsoft.network/networkinterfaces", {}, None, ""),
        (12, "microsoft.network/networksecuritygroups", {}, None, ""),
        (10, "microsoft.network/privateendpoints", {}, None, ""),
        (
            5,
            "microsoft.keyvault/vaults",
            {
                "sku": {"name": "standard"},
                "enableRbacAuthorization": True,
                "publicNetworkAccess": "Disabled",
            },
            None,
            "",
        ),
        (
            2,
            "microsoft.containerservice/managedclusters",
            {
                "kubernetesVersion": "1.32.7",
                "networkProfile": {"networkPlugin": "azure"},
                "apiServerAccessProfile": {"enablePrivateCluster": True},
            },
            {"name": "Base", "tier": "Standard"},
            "",
        ),
        (
            3,
            "microsoft.dbforpostgresql/flexibleservers",
            {"version": "14", "highAvailability": {"mode": "ZoneRedundant"}},
            {"name": "Standard_D4ds_v5"},
            "",
        ),
        (
            2,
            "microsoft.sql/servers/databases",
            {"zoneRedundant": False},
            {"name": "GP_Gen5", "tier": "GeneralPurpose"},
            "",
        ),
        (
            3,
            "microsoft.operationalinsights/workspaces",
            {"sku": {"name": "PerGB2018"}, "retentionInDays": 90},
            None,
            "",
        ),
    )
)


def large_sample_tables(
    subscriptions: int = 720, resources: int = 100_000
) -> dict[str, list[dict[str, Any]]]:
    """A tenant with one subscription per workload and stage, for tests of scale."""
    generator = random.Random(20261224)
    owners = []
    for index in range(subscriptions):
        system = _SYSTEMS[index % len(_SYSTEMS)]
        stage = ("prd", "stg", "dev")[index % 3]
        name = f"sub-az01-og{84000 + index // 3:06d}-{stage}-{system}{index // 60 + 1:02d}"
        owners.append((f"00000000-0000-4000-8000-{index:012d}", name, stage, system))
    weights = [entry[0] for entry in _MIX]
    rows = []
    for index in range(resources):
        subscription, _, stage, system = owners[index % subscriptions]
        _, kind, properties, sku, flavor = generator.choices(_MIX, weights)[0]
        short = kind.rsplit("/", 1)[-1][:4]
        name, group = f"{short}-{system}-{stage}-{index:06d}", f"rg-{system}-{stage}-krc"
        rows.append(
            {
                "id": f"/subscriptions/{subscription}/resourceGroups/{group}/providers/{kind}/{name}",
                "name": name,
                "type": kind,
                "location": "koreacentral",
                "resourceGroup": group,
                "subscriptionId": subscription,
                "kind": flavor,
                "sku": sku,
                "tags": {"env": stage, "system": system},
                "properties": properties,
            }
        )
    containers = [
        {
            "id": f"/subscriptions/{key}",
            "name": name,
            "type": "microsoft.resources/subscriptions",
            "subscriptionId": key,
            "tags": {},
        }
        for key, name, _, _ in owners
    ]
    return {
        "Resources": rows,
        "AppServiceResources": _site_settings(rows),
        "ResourceContainers": containers,
    }
