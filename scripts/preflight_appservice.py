"""Read-only preflight validator for AzBrief Enterprise App Service deployments.

Validates ARM parameter files offline (resource ID shapes, KT SelectedNetworks VNet/IP
rules, CIDR syntax, cron expressions, environment-owned settings) and optionally
verifies live Azure resources (shared Linux App Service Plan SKU/region, VNet integration
subnet delegation to ``Microsoft.Web/serverFarms``, client subnet ``Microsoft.Web``
service endpoints, Key Vault RBAC posture, Storage Account, and Foundry project) without
mutating customer infrastructure.

    python -m scripts.preflight_appservice --parameters-file infra/appservice/main.parameters.json
    python -m scripts.preflight_appservice --parameters-file main.parameters.json --live -g rg-azbrief
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from croniter import croniter

from src.config import Subscriber

_SUBNET_ID_RE = re.compile(
    r"^/subscriptions/[0-9a-fA-F-]{36}/resourceGroups/[A-Za-z0-9_.()-]+/"
    r"providers/Microsoft\.Network/virtualNetworks/[A-Za-z0-9_.()-]+/subnets/[A-Za-z0-9_.()-]+$",
    re.IGNORECASE,
)
_TYPED_RESOURCE_RE = {
    "appServicePlanResourceId": (
        re.compile(
            r"^/subscriptions/[0-9a-fA-F-]{36}/resourceGroups/[A-Za-z0-9_.()-]+/"
            r"providers/Microsoft\.Web/serverfarms/[A-Za-z0-9_.()-]+$",
            re.IGNORECASE,
        ),
        "Microsoft.Web/serverfarms",
    ),
    "storageAccountResourceId": (
        re.compile(
            r"^/subscriptions/[0-9a-fA-F-]{36}/resourceGroups/[A-Za-z0-9_.()-]+/"
            r"providers/Microsoft\.Storage/storageAccounts/[a-z0-9]{3,24}$",
            re.IGNORECASE,
        ),
        "Microsoft.Storage/storageAccounts",
    ),
    "keyVaultResourceId": (
        re.compile(
            r"^/subscriptions/[0-9a-fA-F-]{36}/resourceGroups/[A-Za-z0-9_.()-]+/"
            r"providers/Microsoft\.KeyVault/vaults/[A-Za-z0-9-]{3,24}$",
            re.IGNORECASE,
        ),
        "Microsoft.KeyVault/vaults",
    ),
    "foundryAccountResourceId": (
        re.compile(
            r"^/subscriptions/[0-9a-fA-F-]{36}/resourceGroups/[A-Za-z0-9_.()-]+/"
            r"providers/Microsoft\.CognitiveServices/accounts/[A-Za-z0-9-]+$",
            re.IGNORECASE,
        ),
        "Microsoft.CognitiveServices/accounts",
    ),
}
_PLACEHOLDER_RE = re.compile(r"<[^>]+>")
_ALLOWED_INBOUND_MODES = {"SelectedNetworks", "Public", "PrivateOnly"}
_UNSUPPORTED_PLAN_TIERS = {"free", "shared"}


class PreflightError(ValueError):
    """Raised when offline or live preflight detects an invalid deployment configuration."""


def _unwrap_parameters(document: dict[str, Any]) -> dict[str, Any]:
    raw = document.get("parameters", document)
    if not isinstance(raw, dict):
        raise PreflightError("Parameter document must contain a JSON 'parameters' object.")
    unwrapped: dict[str, Any] = {}
    for key, entry in raw.items():
        if isinstance(entry, dict) and "value" in entry:
            unwrapped[key] = entry["value"]
        else:
            unwrapped[key] = entry
    return unwrapped


def _check_no_placeholders(value: Any, path: str) -> None:
    if isinstance(value, str) and _PLACEHOLDER_RE.search(value):
        raise PreflightError(f"Parameter '{path}' still contains placeholder '{value}'.")
    if isinstance(value, list):
        for index, item in enumerate(value):
            _check_no_placeholders(item, f"{path}[{index}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_no_placeholders(item, f"{path}.{key}")


def normalize_cidr_entry(
    raw: str, *, forbid_any: bool = False, field_name: str = "allowedIpRanges"
) -> str:
    """Validate and normalize an IP or CIDR rule for App Service ``ipSecurityRestrictions``."""
    candidate = str(raw).strip()
    if not candidate:
        raise PreflightError(f"'{field_name}' must not contain empty strings.")
    try:
        network = (
            ipaddress.ip_network(candidate, strict=False)
            if "/" in candidate
            else ipaddress.ip_network(ipaddress.ip_address(candidate))
        )
    except ValueError as exc:
        raise PreflightError(f"'{field_name}' contains invalid IP/CIDR '{raw}': {exc}") from exc
    if forbid_any and network.prefixlen == 0:
        raise PreflightError(
            f"'{field_name}' cannot allow unrestricted '{candidate}' when inboundAccessMode is SelectedNetworks."
        )
    return str(network)


def validate_parameters(
    params: dict[str, Any],
    *,
    extra_ip_ranges: list[str] | None = None,
    extra_subnet_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Validate unfolded parameter values offline and return normalized summary metadata."""
    _check_no_placeholders(params, "parameters")

    for name, (pattern, expected_type) in _TYPED_RESOURCE_RE.items():
        value = str(params.get(name, "") or "").strip()
        if not value:
            raise PreflightError(f"Required parameter '{name}' is missing.")
        if not pattern.fullmatch(value):
            raise PreflightError(
                f"Parameter '{name}' must be a valid '{expected_type}' ARM resource ID."
            )

    project_name = str(params.get("foundryProjectName", "") or "").strip()
    if not project_name:
        raise PreflightError("Required parameter 'foundryProjectName' is missing.")

    inbound_mode = str(params.get("inboundAccessMode", "SelectedNetworks") or "SelectedNetworks")
    if inbound_mode not in _ALLOWED_INBOUND_MODES:
        raise PreflightError(
            f"inboundAccessMode must be one of {sorted(_ALLOWED_INBOUND_MODES)}, got '{inbound_mode}'."
        )

    integration_subnet = str(params.get("virtualNetworkSubnetResourceId", "") or "").strip()
    if integration_subnet and not _SUBNET_ID_RE.fullmatch(integration_subnet):
        raise PreflightError(
            "virtualNetworkSubnetResourceId must be a full VNet subnet ARM resource ID."
        )

    custom_dns = params.get("customDnsServers") or []
    if not isinstance(custom_dns, list) or len(custom_dns) > 2:
        raise PreflightError("customDnsServers must be a list of at most 2 IP addresses.")
    for dns_ip in custom_dns:
        try:
            ipaddress.ip_address(str(dns_ip).strip())
        except ValueError as exc:
            raise PreflightError(f"customDnsServers contains invalid IP '{dns_ip}'.") from exc

    raw_subnets = list(params.get("allowedSubnetResourceIds") or []) + list(extra_subnet_ids or [])
    raw_ips = list(params.get("allowedIpRanges") or []) + list(extra_ip_ranges or [])
    for field_name, subnet_list in (
        ("allowedSubnetResourceIds", raw_subnets),
        ("scmAllowedSubnetResourceIds", list(params.get("scmAllowedSubnetResourceIds") or [])),
    ):
        for subnet_id in subnet_list:
            text = str(subnet_id).strip()
            if not _SUBNET_ID_RE.fullmatch(text):
                raise PreflightError(
                    f"'{field_name}' entry '{subnet_id}' is not a valid subnet ARM resource ID."
                )
            if integration_subnet and text.casefold() == integration_subnet.casefold():
                raise PreflightError(
                    f"'{field_name}' cannot reuse the outbound VNet integration subnet '{text}'."
                )

    forbid_any = inbound_mode == "SelectedNetworks"
    normalized_ips = [
        normalize_cidr_entry(entry, forbid_any=forbid_any, field_name="allowedIpRanges")
        for entry in raw_ips
    ]
    normalized_scm_ips = [
        normalize_cidr_entry(entry, forbid_any=forbid_any, field_name="scmAllowedIpRanges")
        for entry in (params.get("scmAllowedIpRanges") or [])
    ]

    cron_expr = str(params.get("scheduleCronExpression", "0 2 * * *") or "0 2 * * *").strip()
    if len(cron_expr.split()) != 5 or not croniter.is_valid(cron_expr):
        raise PreflightError(
            f"scheduleCronExpression '{cron_expr}' is not a valid five-field cron expression."
        )

    config_source = str(params.get("adminConfigurationSource", "managed") or "managed")
    if config_source not in {"managed", "environment"}:
        raise PreflightError(
            f"adminConfigurationSource must be 'managed' or 'environment', got '{config_source}'."
        )

    run_times_raw = str(params.get("automaticRunTimesUtc", "[]") or "[]").strip()
    try:
        run_times = json.loads(run_times_raw)
    except json.JSONDecodeError as exc:
        raise PreflightError("automaticRunTimesUtc must be valid JSON.") from exc
    if not isinstance(run_times, list):
        raise PreflightError("automaticRunTimesUtc must be a JSON array of HH:MM strings.")
    for item in run_times:
        if not isinstance(item, str) or not re.fullmatch(
            r"(?:[01]\d|2[0-3]):[0-5]\d", item.strip()
        ):
            raise PreflightError(f"automaticRunTimesUtc contains invalid UTC HH:MM time '{item}'.")

    subscribers_raw = str(params.get("subscribers", "") or "").strip()
    if subscribers_raw:
        try:
            subscribers_list = json.loads(subscribers_raw)
            if not isinstance(subscribers_list, list):
                raise ValueError("must be a JSON list")
            for sub in subscribers_list:
                Subscriber(**sub)
        except Exception as exc:
            raise PreflightError(f"subscribers parameter is invalid: {exc}") from exc

    return {
        "inboundAccessMode": inbound_mode,
        "vnetIntegrationEnabled": bool(integration_subnet),
        "routeAllOutboundTraffic": bool(params.get("routeAllOutboundTraffic", True)),
        "allowedSubnetCount": len(raw_subnets),
        "allowedIpCount": len(normalized_ips),
        "normalizedAllowedIpRanges": normalized_ips,
        "normalizedScmAllowedIpRanges": normalized_scm_ips,
    }


def _az_rest_get(resource_id: str, api_version: str) -> dict[str, Any]:
    az_bin = shutil.which("az") or "az"
    url = f"https://management.azure.com{resource_id}?api-version={api_version}"
    proc = subprocess.run(
        [az_bin, "rest", "--method", "get", "--url", url, "--only-show-errors", "--output", "json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["ARM lookup failed"]
        raise PreflightError(f"Could not read '{resource_id}': {detail[0]}")
    return json.loads(proc.stdout)


def _normalize_region(value: str) -> str:
    return re.sub(r"[\s_-]+", "", (value or "").strip().lower())


def validate_live_resources(
    params: dict[str, Any],
    *,
    arm_get: Callable[[str, str], dict[str, Any]] = _az_rest_get,
    extra_subnet_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Perform read-only ARM checks on shared platform and VNet resources."""
    plan_id = str(params["appServicePlanResourceId"]).strip()
    plan = arm_get(plan_id, "2023-12-01")
    plan_props = plan.get("properties") or {}
    plan_kind = str(plan.get("kind", "") or "").lower()
    if plan_props.get("reserved") is not True and "linux" not in plan_kind:
        raise PreflightError(
            f"Shared App Service Plan '{plan.get('name', plan_id)}' must be a Linux plan (reserved=true)."
        )
    sku_tier = str((plan.get("sku") or {}).get("tier", "") or "").lower()
    if sku_tier in _UNSUPPORTED_PLAN_TIERS:
        raise PreflightError(
            f"Shared App Service Plan tier '{sku_tier}' does not support Always On and VNet Integration."
        )
    declared_location = str(params.get("location", "") or "").strip()
    plan_location = str(plan.get("location", "") or "").strip()
    if (
        declared_location
        and plan_location
        and (_normalize_region(declared_location) != _normalize_region(plan_location))
    ):
        raise PreflightError(
            f"Parameter location '{declared_location}' does not match shared App Service Plan region '{plan_location}'."
        )

    integration_subnet_id = str(params.get("virtualNetworkSubnetResourceId", "") or "").strip()
    if integration_subnet_id:
        subnet = arm_get(integration_subnet_id, "2023-11-01")
        delegations = [
            str(((item.get("properties") or {}).get("serviceName")) or "")
            for item in ((subnet.get("properties") or {}).get("delegations") or [])
        ]
        if not any(d.casefold() == "microsoft.web/serverfarms" for d in delegations):
            raise PreflightError(
                f"VNet integration subnet '{integration_subnet_id}' must be delegated to 'Microsoft.Web/serverFarms' "
                f"(found: {delegations or 'none'})."
            )

    client_subnets = list(params.get("allowedSubnetResourceIds") or []) + list(
        extra_subnet_ids or []
    )
    scm_subnets = list(params.get("scmAllowedSubnetResourceIds") or [])
    for subnet_id in [*client_subnets, *scm_subnets]:
        subnet = arm_get(str(subnet_id).strip(), "2023-11-01")
        endpoints = [
            str(item.get("service") or "")
            for item in ((subnet.get("properties") or {}).get("serviceEndpoints") or [])
        ]
        if not any(ep.casefold() == "microsoft.web" for ep in endpoints):
            raise PreflightError(
                f"Selected VNet subnet '{subnet_id}' is missing the 'Microsoft.Web' service endpoint "
                f"(found: {endpoints or 'none'}). Ask the network administrator to enable Microsoft.Web on that subnet."
            )

    storage = arm_get(str(params["storageAccountResourceId"]).strip(), "2023-05-01")
    kv = arm_get(str(params["keyVaultResourceId"]).strip(), "2023-07-01")
    if (kv.get("properties") or {}).get("enableRbacAuthorization") is not True:
        raise PreflightError(
            f"Shared Key Vault '{kv.get('name')}' must use Azure RBAC authorization (enableRbacAuthorization=true)."
        )

    foundry_id = str(params["foundryAccountResourceId"]).strip()
    foundry = arm_get(foundry_id, "2025-04-01-preview")
    project_name = str(params["foundryProjectName"]).strip()
    arm_get(f"{foundry_id}/projects/{project_name}", "2025-04-01-preview")

    return {
        "planName": plan.get("name"),
        "planSku": (plan.get("sku") or {}).get("name"),
        "planLocation": plan_location,
        "storageName": storage.get("name"),
        "storagePublicNetworkAccess": (storage.get("properties") or {}).get("publicNetworkAccess"),
        "keyVaultName": kv.get("name"),
        "foundryName": foundry.get("name"),
        "foundryProject": project_name,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--parameters-file",
        type=Path,
        required=True,
        help="Path to ARM deployment parameters JSON file",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Query ARM to verify shared Plan, VNet subnets, Storage, Key Vault, and Foundry",
    )
    parser.add_argument(
        "--extra-ip",
        action="append",
        default=[],
        help="Additional runtime IP/CIDR entry to validate alongside allowedIpRanges",
    )
    parser.add_argument(
        "--extra-subnet-id",
        action="append",
        default=[],
        help="Additional runtime VNet subnet resource ID to validate alongside allowedSubnetResourceIds",
    )
    args = parser.parse_args(argv)

    try:
        document = json.loads(args.parameters_file.read_text(encoding="utf-8"))
        params = _unwrap_parameters(document)
        summary = validate_parameters(
            params,
            extra_ip_ranges=args.extra_ip,
            extra_subnet_ids=args.extra_subnet_id,
        )
        if args.live:
            summary["live"] = validate_live_resources(
                params,
                extra_subnet_ids=args.extra_subnet_id,
            )
    except (OSError, json.JSONDecodeError, PreflightError) as exc:
        print(f"preflight failed: {exc}", file=sys.stderr)
        return 2

    print(json.dumps({"ok": True, **summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
