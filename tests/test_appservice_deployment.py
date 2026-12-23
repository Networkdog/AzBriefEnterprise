"""Static contract tests for the App Service topology: package, WebJob, Bicep, deploy script, Logic App."""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
import yaml

from scripts import package_appservice
from src.config import Settings

ROOT = Path(__file__).resolve().parent.parent
BICEP = ROOT / "infra" / "appservice" / "main.bicep"
PARAMETERS_EXAMPLE = ROOT / "infra" / "appservice" / "main.parameters.example.json"
DEPLOY_SCRIPT = ROOT / "scripts" / "deploy_appservice.ps1"
WEBJOB_DIR = ROOT / "appservice" / "webjobs" / "triggered" / "azbrief-digest-dispatcher"
JOB_ARCHIVE_DIR = "App_Data/jobs/triggered/azbrief-digest-dispatcher"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestPackage:
    def test_contains_the_control_plane_startup_script_and_webjob(self):
        entries = package_appservice.collect_entries()

        assert "src/main.py" in entries
        assert "src/scheduler.py" in entries
        assert "requirements.txt" in entries
        assert "startup.sh" in entries
        assert f"{JOB_ARCHIVE_DIR}/run.sh" in entries
        assert f"{JOB_ARCHIVE_DIR}/settings.job" in entries

    def test_excludes_bytecode_and_local_caches(self):
        names = package_appservice.collect_entries()

        assert not [n for n in names if "__pycache__" in n or n.endswith((".pyc", ".pyo"))]
        assert not [n for n in names if n.endswith("community_insights_cache.json")]
        assert not [n for n in names if n.startswith(("tests/", "infra/", "scripts/", ".env"))]

    def test_shell_scripts_use_lf_endings_whatever_the_checkout_did(self):
        entries = package_appservice.collect_entries()

        for name, content in entries.items():
            if name.endswith(".sh"):
                assert b"\r" not in content, name

    def test_zip_marks_shell_scripts_executable_and_is_reproducible(self, tmp_path):
        first = tmp_path / "one.zip"
        second = tmp_path / "two.zip"

        digest = package_appservice.build_package(first)
        assert package_appservice.build_package(second) == digest

        with zipfile.ZipFile(first) as archive:
            modes = {i.filename: (i.external_attr >> 16) & 0o777 for i in archive.infolist()}
        assert modes["startup.sh"] == 0o755
        assert modes[f"{JOB_ARCHIVE_DIR}/run.sh"] == 0o755
        assert modes["src/main.py"] == 0o644

    def test_same_length_content_change_updates_zip_mtime_for_kudusync(self):
        old_ts = package_appservice._content_date_time(b"_COMPATIBLE = '2.50.2'\n")
        new_ts = package_appservice._content_date_time(b"_COMPATIBLE = '2.50.4'\n")
        assert old_ts != new_ts
        assert package_appservice._content_date_time(b"_COMPATIBLE = '2.50.4'\n") == new_ts

    def test_dispatcher_schedule_is_written_to_settings_job(self):
        entries = package_appservice.collect_entries("0 */10 * * * *")

        settings = json.loads(entries[f"{JOB_ARCHIVE_DIR}/settings.job"])
        assert settings["schedule"] == "0 */10 * * * *"
        assert settings["is_singleton"] is True

    @pytest.mark.parametrize(
        "schedule", ["", "*/5 * * * *", "every five minutes", "0 */5 * * * * *"]
    )
    def test_rejects_anything_but_a_six_field_ncrontab_expression(self, schedule):
        with pytest.raises(ValueError):
            package_appservice.collect_entries(schedule)

    def test_runtime_dependencies_exclude_the_retired_mail_sdk(self):
        requirements = _text(ROOT / "requirements.txt")

        assert "azure-communication-email" not in requirements
        assert "uvicorn" in requirements


class TestWebJob:
    def test_settings_job_schedules_a_short_singleton_dispatcher(self):
        settings = json.loads(_text(WEBJOB_DIR / "settings.job"))

        assert re.fullmatch(r"\S+( \S+){5}", settings["schedule"])
        assert settings["is_singleton"] is True
        assert settings["stopping_wait_time"] >= 30

    def test_run_script_starts_the_scheduler_from_the_site_root(self):
        script = _text(WEBJOB_DIR / "run.sh")

        assert script.startswith("#!/bin/bash")
        assert "cd /home/site/wwwroot" in script
        assert script.index(".python_packages/lib/site-packages") < script.index("$PYTHONPATH")
        assert "exec python -m src.scheduler" in script

    def test_startup_script_serves_the_app_on_the_platform_port(self):
        script = _text(ROOT / "appservice" / "startup.sh")

        assert "uvicorn src.main:app" in script
        assert script.index(".python_packages/lib/site-packages") < script.index("$PYTHONPATH")
        assert "WEBSITES_PORT" in script
        assert "--proxy-headers" in script
        # One worker: run store and rate limiter live in process memory.
        assert "--workers" not in script

    def test_scheduler_identifies_itself_as_a_webjob(self):
        source = _text(ROOT / "src" / "scheduler.py")

        assert '"scheduler-webjob"' in source
        assert "Container Apps Job" not in source


class TestBicep:
    @staticmethod
    @pytest.fixture(scope="class")
    def main() -> str:
        return _text(BICEP)

    def test_web_app_is_a_linux_python_site_with_kt_policy_defaults(self, main):
        assert "kind: 'app,linux'" in main
        assert "linuxFxVersion: 'PYTHON|${pythonVersion}'" in main
        assert "appCommandLine: 'bash /home/site/wwwroot/startup.sh'" in main
        assert "alwaysOn: effectiveAlwaysOn" in main
        assert "httpsOnly: true" in main
        assert "minTlsVersion: '1.2'" in main
        assert "ftpsState: 'Disabled'" in main
        assert "param assignDataPlaneRbac bool = false" in main
        assert "param provisionStorageResources bool = false" in main
        assert "param webAppPublicNetworkAccess string = 'Disabled'" in main
        assert "type: 'UserAssigned'" in main
        assert "SystemAssigned" not in main.split("resource webApp")[1].split("resource ")[0]
        assert "categoryGroup: 'allLogs'" in main

    def test_it_creates_no_container_apps_acr_acs_or_private_dns_zones(self, main):
        for forbidden in (
            "Microsoft.App/",
            "Microsoft.Communication/",
            "Microsoft.ContainerRegistry/",
            "Microsoft.Network/privateDnsZones",
        ):
            assert forbidden not in main, forbidden

    def test_secrets_reach_the_app_only_as_key_vault_references(self, main):
        assert "keyVaultReferenceIdentity: effectiveIdentityId" in main
        assert "@Microsoft.KeyVault(SecretUri=${vaultUri}secrets/" in main
        assert "API_KEY" in main
        assert "MAIL_LOGIC_APP_URL" in main
        outputs = main[main.index("\noutput ") :]
        assert not re.search(
            r"= (apiKey|adminPassword|entraClientSecret)\s*$", outputs, re.M
        )

    def test_easy_auth_requires_sign_in_except_for_health_and_api_key_paths(self, main):
        assert "requireAuthentication: true" in main
        assert "unauthenticatedClientAction: 'RedirectToLoginPage'" in main
        excluded = re.search(r"excludedPaths: \[(.*?)\]", main, re.S).group(1)
        for path in ("/health", "/api/health", "/api/analyze"):
            assert f"'{path}'" in excluded, path
        for protected in ("/admin", "/api/admin", "/archive", "/api/archive"):
            assert protected not in excluded, protected

    def test_basic_publishing_credentials_are_disabled(self, main):
        assert "name: 'scm'" in main
        assert "name: 'ftp'" in main
        assert main.count("allow: false") >= 2

    def test_scheduler_settings_are_wired_for_the_webjob(self, main):
        assert "SCHEDULE_DISPATCH_ENABLED', value: 'true'" in main
        assert "WEBJOBS_IDLE_TIMEOUT" in main
        assert "WEBSITE_SKIP_RUNNING_KUDUAGENT', value: 'false'" in main
        assert "SCM_DO_BUILD_DURING_DEPLOYMENT" in main
        assert "azbrief-digest-dispatcher" in main

    def test_mail_is_off_by_default_and_supports_shared_logic_app_without_acs(self, main):
        assert "param enableMail bool = false" in main
        assert "MAIL_ENABLED" in main
        assert "MAIL_LOGIC_APP_URL" in main
        assert "COMMUNICATION_SERVICES" not in main
        assert (ROOT / "logicapp" / "send-mail" / "workflow.json").is_file()
        assert (ROOT / "logicapp" / "infra" / "main.bicep").is_file()
        assert (ROOT / "logicapp" / "infra" / "azuredeploy.json").is_file()

    def test_every_application_setting_is_known_to_settings(self, main):
        platform_only = {
            "SCM_DO_BUILD_DURING_DEPLOYMENT",
            "ENABLE_ORYX_BUILD",
            "WEBSITES_PORT",
            "WEBJOBS_IDLE_TIMEOUT",
            "WEBSITE_SKIP_RUNNING_KUDUAGENT",
            "PYTHONUNBUFFERED",
            "MICROSOFT_PROVIDER_AUTHENTICATION_SECRET",
            "AZBRIEF_VERBOSE",
            "TRUST_PROXY_HEADERS",
            "SCHEDULE_DISPATCH_ENABLED",  # read by src.scheduler from the environment
        }
        names = set(re.findall(r"name: '([A-Z][A-Z0-9_]+)'", main)) | set(
            re.findall(r"\{ name: '([A-Z][A-Z0-9_]+)'", main)
        )
        names |= set(re.findall(r"^  ([A-Z][A-Z0-9_]+): ", main, re.M))
        settings_fields = {name.upper() for name in Settings.model_fields}

        unknown = {
            name
            for name in names
            if name not in platform_only
            and name not in settings_fields
            and name != "MICROSOFT_PROVIDER_AUTHENTICATION_SECRET"
        }
        assert not unknown, f"Bicep sets application settings Settings does not read: {unknown}"
        assert {"API_KEY", "CHECKPOINT_BLOB_URL", "MAIL_ENABLED", "AUTH_PROVIDER"} <= names

    def test_roles_are_scoped_to_the_resources_that_need_them(self):
        storage = _text(ROOT / "infra/appservice/modules/shared-storage.bicep")
        keyvault = _text(ROOT / "infra/appservice/modules/shared-keyvault.bicep")
        foundry = _text(ROOT / "infra/appservice/modules/shared-foundry.bicep")

        assert "scope: appContainer" in storage
        assert "ba92f5b4-2d11-453d-a403-e96b0029c9fe" in storage
        assert "b7e6dc6d-f1e8-4753-8033-0f276bb0955b" not in storage  # no Blob Data Owner
        assert "4633458b-17de-408a-b874-0445c86b69e6" in keyvault  # Secrets User, not Officer
        assert "b86a8fe4-44ce-4948-aee5-eccb2c155cd7" not in keyvault
        assert "53ca6127-db72-4b80-b1b0-d745d6d5456d" in foundry

    def test_key_vault_secrets_are_written_only_when_a_value_is_supplied(self):
        keyvault = _text(ROOT / "infra/appservice/keyvault-setup.bicep")

        assert "if (storeSecret && !empty(adminPassword))" in keyvault
        assert "if (!empty(apiKeySecretName) && !empty(apiKey))" in keyvault

    def test_kt_deploy_config_and_scripts_are_synchronized(self):
        cfg = json.loads(_text(ROOT / "infra" / "appservice" / "deploy.config.example.json"))
        data_keys = [k for k in cfg if not k.startswith("_")]
        field_ref = cfg["_fieldReference"]
        assert set(data_keys) == set(field_ref)
        assert cfg["resourceGroup"] == "rg-az01-og084902-stg-cloudwiz-msp-azbrief-01"
        assert cfg["foundryEndpoint"] == (
            "https://aif-az01-stg-cloudwiz-msp-01.services.ai.azure.com/"
            "api/projects/proj-az01-stg-cloudwiz-msp-azbrief-01"
        )
        assert cfg["enableMail"] is True
        assert cfg["mailLogicAppSecretName"] == ""
        assert "staz01stgcloudwizmsp01" in cfg["storageAccount"]
        assert "staz01stgcloudwizmsprt01" not in cfg["storageAccount"]
        assert cfg["keyVault"] == ""
        assert "kv-az01-stg-cloudwiz-msp" not in cfg["keyVault"]
        assert cfg["managedIdentityName"] == "umi-az01-stg-cloudwiz-msp-azbrief-01"
        assert cfg["webAppPublicNetworkAccess"] == "Enabled"
        assert {"211.47.20.25/32", "211.47.20.26/32"} <= set(cfg["allowedIpCidrs"])
        for script_name in ("Deploy-AppService.ps1", "deploy-appservice.sh"):
            script_text = _text(ROOT / "infra" / "appservice" / script_name)
            assert "85917d52-02ad-493b-a2f7-d6180b0750aa" in script_text
            assert "-(common|network|ai)-" in script_text
            assert "staz01stgcloudwizmsprt01" in script_text
            assert "kv-az01-stg-cloudwiz-msp" in script_text  # guard blocking shared KV
            assert "211.47.20.25/32" in script_text
            assert "211.47.20.26/32" in script_text
            assert "/projects/" in script_text
            for key in data_keys:
                assert re.search(rf"""['"]{re.escape(key)}['"]""", script_text), (
                    script_name,
                    key,
                )

        bicep_text = _text(BICEP)
        assert "umi-" in bicep_text
        assert "param mailLogicAppSecretName string = ''" in bicep_text
        assert "var shouldCreateKvPe = hasKeyVault && (createKeyVault || createKeyVaultPrivateEndpoint) && hasPeSubnet" in bicep_text

        kt_foundry_script = _text(ROOT / "scripts" / "deploy_kt_foundry.ps1")
        assert "85917d52-02ad-493b-a2f7-d6180b0750aa" in kt_foundry_script
        assert "aif-az01-stg-cloudwiz-msp-01" in kt_foundry_script
        assert "proj-az01-stg-cloudwiz-msp-azbrief-01" in kt_foundry_script
        assert "FOUNDRY_MODEL_DEPLOYMENT" in kt_foundry_script
        assert "AZURE_DEV_USER_AGENT" not in kt_foundry_script

        recreate_script = _text(ROOT / "scripts" / "recreate_kt_foundry.ps1")
        kit_recreate_script = _text(ROOT / "infra" / "appservice" / "Recreate-KtFoundry.ps1")
        assert recreate_script == kit_recreate_script
        assert "85917d52-02ad-493b-a2f7-d6180b0750aa" in recreate_script
        assert "aif-az01-stg-cloudwiz-msp-01" in recreate_script
        assert "vnet-az01-og084902-cloudwiz-msp-01" in recreate_script
        assert "sbn-az01-og084902-cloudwiz-msp-foundry-01" in recreate_script
        assert "Microsoft.App/environments" in recreate_script
        assert "/27" in recreate_script
        assert "cognitiveservices account purge" in recreate_script
        assert "deletedAccounts" in recreate_script
        assert "virtualNetworkLinks" in recreate_script
        assert "Ensure-FoundrySelectedNetworksAndIps" in recreate_script
        assert "foundry-prompt-agents.json" in recreate_script
        assert "azbrief-hosted-source.pkg" in recreate_script
        assert "version  = '2.0.0'" in recreate_script
        assert "AZBRIEF_PROMPT_COORDINATOR_AGENT_NAME" in recreate_script
        assert "AZURE_DEV_USER_AGENT" not in recreate_script
        assert "Microsoft.Authorization/roleAssignments" not in recreate_script
        assert (ROOT / "infra" / "appservice" / "foundry-prompt-agents.json").is_file()
        put_fn_match = re.search(
            r"function Put-CleanCapabilityHostAndWait.*?\n\}",
            recreate_script,
            flags=re.DOTALL,
        )
        assert put_fn_match is not None
        put_fn_body = "\n".join(
            line
            for line in put_fn_match.group(0).splitlines()
            if not line.strip().startswith("#")
        )
        assert "capabilityHostKind = 'Agents'" in put_fn_body
        for forbidden_byo in (
            "threadStorageConnections",
            "storageConnections",
            "vectorStoreConnections",
        ):
            assert forbidden_byo not in put_fn_body

        mail_cfg = json.loads(
            _text(ROOT / "logicapp" / "infra" / "deploy.mail-logicapp.example.json")
        )
        assert mail_cfg["resourceGroup"] == "rg-az01-og084902-stg-cloudwiz-msp-common-01"
        assert mail_cfg["logicAppName"] == "logic-az01-stg-cloudwiz-msp-sendbot-01"
        assert mail_cfg["managedIdentityName"] == "umi-az01-stg-cloudwiz-msp-sendbot-01"
        assert mail_cfg["enableLogicAppPrivateEndpoint"] is True
        assert "sbn-az01-og084902-cloudwiz-msp-pe" in mail_cfg["privateEndpointSubnetId"]
        assert mail_cfg["keyVault"] == ""
        assert "asp-az01-stg-cloudwiz-msp-logic-01" in mail_cfg["existingWorkflowPlanId"]
        assert "staz01stgcloudwizmsprt01" in mail_cfg["storageAccount"]

    def test_redundant_azure_mcp_artifact_is_absent(self):
        assert not (ROOT / "infra" / "appservice" / "azure-mcp-server.bicep").exists()

    @pytest.mark.skipif(shutil.which("bicep") is None, reason="bicep CLI is not installed")
    def test_main_and_logicapp_templates_compile_and_match_tracked_json(self, tmp_path):
        az_bicep = shutil.which("bicep")
        assert az_bicep is not None
        compiled = tmp_path / "azuredeploy.json"
        result = subprocess.run(
            [az_bicep, "build", str(BICEP), "--outfile", str(compiled)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        fresh = json.loads(_text(compiled))
        fresh.get("metadata", {}).pop("_generator", None)
        for tracked_name in ("azuredeploy.json", "main.json"):
            tracked = json.loads(_text(ROOT / "infra" / "appservice" / tracked_name))
            tracked.get("metadata", {}).pop("_generator", None)
            assert tracked == fresh, tracked_name

        logic_bicep = ROOT / "logicapp" / "infra" / "main.bicep"
        logic_out = tmp_path / "logic-azuredeploy.json"
        logic_res = subprocess.run(
            [az_bicep, "build", str(logic_bicep), "--outfile", str(logic_out)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert logic_res.returncode == 0, logic_res.stderr


class TestDeployScript:
    @staticmethod
    @pytest.fixture(scope="class")
    def script() -> str:
        return _text(DEPLOY_SCRIPT)

    def test_script_has_no_syntax_errors(self):
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            pytest.skip("PowerShell 7 is not installed")
        command = (
            "$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
            f"'{DEPLOY_SCRIPT}',[ref]$null,[ref]$e);if($e){{$e|%{{$_.Message}};exit 1}}"
        )
        result = subprocess.run(
            [pwsh, "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=60
        )

        assert result.returncode == 0, result.stdout + result.stderr

    def test_it_runs_the_whole_pipeline_in_order(self, script):
        order = [
            '"deployment", "group", "create"',
            "package_appservice",
            '"webapp", "deploy"',
            "triggeredwebjobs",
        ]
        positions = [script.index(token) for token in order]

        assert positions == sorted(positions)
        assert "#requires -Version 7.0" in script
        assert "main.bicep" in script
        assert "azure-mcp-server.bicep" not in script

    def test_secrets_travel_in_a_temporary_file_that_is_always_removed(self, script):
        assert "Write-SecretParametersFile" in script
        assert "finally" in script and "Remove-Item -LiteralPath $secretsFile" in script
        assert "Write-Host $secretOverrides" not in script
        assert 'Write-Host "$($secretOverrides' not in script

    def test_the_api_key_is_never_printed(self, script):
        for line in script.splitlines():
            if "Write-Host" in line:
                assert 'secretOverrides["apiKey"]' not in line, line
                assert "$($secretOverrides" not in line, line

    def test_a_shared_secret_is_kept_unless_rotation_is_requested(self, script):
        assert "-RotateApiKey" in script or "$RotateApiKey" in script
        assert "Test-ArmResource" in script

    def test_verification_checks_health_webjob_and_auth_boundaries(self, script):
        assert "/health" in script
        assert "/api/analyze" in script
        assert "/admin" in script
        assert "-MaximumRedirection 0" in script
        # PowerShell 7 throws on an unfollowed 302, which an Easy Auth protected /admin returns.
        assert "Get-ProbeStatus" in script

    def test_python_steps_ignore_a_developer_dotenv(self, script):
        hosted = _text(ROOT / "scripts" / "deploy_hosted_agent.ps1")

        assert '$env:AZBRIEF_SKIP_DOTENV = "1"' in script
        assert '$env:AZBRIEF_SKIP_DOTENV = "1"' in hosted
        assert "AZBRIEF_SKIP_DOTENV" in _text(ROOT / "src" / "config.py")

    def test_hosted_deploy_script_parses_and_stages_dirty_worktree_safely(self, script):
        hosted_path = ROOT / "scripts" / "deploy_hosted_agent.ps1"
        hosted = _text(hosted_path)
        pwsh = shutil.which("pwsh")
        if pwsh is not None:
            command = (
                "$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
                f"'{hosted_path}',[ref]$null,[ref]$e);if($e){{$e|%{{$_.Message}};exit 1}}"
            )
            result = subprocess.run(
                [pwsh, "-NoProfile", "-Command", command],
                capture_output=True,
                text=True,
                timeout=60,
            )
            assert result.returncode == 0, result.stdout + result.stderr

        assert '"--others", "--exclude-standard"' in hosted
        assert "Test-Path -LiteralPath (Join-Path $repoRoot $_) -PathType Leaf" in hosted
        assert "AllowDirtyHostedRuntime" in script

    def test_it_does_not_reference_the_retired_container_apps_or_acs_flow(self, script):
        for forbidden in ("containerapp", "az acr", "Communication"):
            assert forbidden.lower() not in script.lower(), forbidden


class TestPreflightValidator:
    @staticmethod
    def _valid_params() -> dict:
        sub = "00000000-0000-0000-0000-000000000001"
        return {
            "location": "koreacentral",
            "appServicePlanResourceId": f"/subscriptions/{sub}/resourceGroups/rg-shared/providers/Microsoft.Web/serverfarms/asp-shared",
            "storageAccountResourceId": f"/subscriptions/{sub}/resourceGroups/rg-shared/providers/Microsoft.Storage/storageAccounts/stshared001",
            "keyVaultResourceId": f"/subscriptions/{sub}/resourceGroups/rg-shared/providers/Microsoft.KeyVault/vaults/kv-shared-001",
            "foundryAccountResourceId": f"/subscriptions/{sub}/resourceGroups/rg-ai/providers/Microsoft.CognitiveServices/accounts/aif-shared",
            "foundryProjectName": "proj-default",
            "virtualNetworkSubnetResourceId": f"/subscriptions/{sub}/resourceGroups/rg-net/providers/Microsoft.Network/virtualNetworks/vnet-kt/subnets/snet-appsvc",
            "routeAllOutboundTraffic": True,
            "inboundAccessMode": "SelectedNetworks",
            "allowedSubnetResourceIds": [
                f"/subscriptions/{sub}/resourceGroups/rg-net/providers/Microsoft.Network/virtualNetworks/vnet-kt/subnets/snet-client"
            ],
            "allowedIpRanges": ["203.0.113.10"],
            "scheduleCronExpression": "0 2 * * *",
            "adminConfigurationSource": "managed",
            "automaticRunTimesUtc": "[]",
        }

    def test_validates_kt_selected_networks_and_normalizes_single_ipv4(self):
        from scripts import preflight_appservice

        summary = preflight_appservice.validate_parameters(self._valid_params())
        assert summary["inboundAccessMode"] == "SelectedNetworks"
        assert summary["vnetIntegrationEnabled"] is True
        assert summary["routeAllOutboundTraffic"] is True
        assert summary["normalizedAllowedIpRanges"] == ["203.0.113.10/32"]

    def test_rejects_wildcard_cidr_in_selected_networks_mode(self):
        from scripts import preflight_appservice

        params = self._valid_params()
        params["allowedIpRanges"] = ["0.0.0.0/0"]
        with pytest.raises(preflight_appservice.PreflightError, match="unrestricted"):
            preflight_appservice.validate_parameters(params)

    def test_rejects_reusing_outbound_integration_subnet_as_inbound_client_subnet(self):
        from scripts import preflight_appservice

        params = self._valid_params()
        params["allowedSubnetResourceIds"] = [params["virtualNetworkSubnetResourceId"]]
        with pytest.raises(preflight_appservice.PreflightError, match="cannot reuse"):
            preflight_appservice.validate_parameters(params)

    def test_live_validation_enforces_delegation_service_endpoint_linux_plan_and_rbac_kv(self):
        from scripts import preflight_appservice

        params = self._valid_params()
        responses = {
            params["appServicePlanResourceId"]: {
                "name": "asp-shared",
                "location": "Korea Central",
                "kind": "linux",
                "sku": {"name": "P1v3", "tier": "PremiumV3"},
                "properties": {"reserved": True},
            },
            params["virtualNetworkSubnetResourceId"]: {
                "properties": {
                    "delegations": [{"properties": {"serviceName": "Microsoft.Web/serverFarms"}}]
                }
            },
            params["allowedSubnetResourceIds"][0]: {
                "properties": {"serviceEndpoints": [{"service": "Microsoft.Web"}]}
            },
            params["storageAccountResourceId"]: {
                "name": "stshared001",
                "properties": {"publicNetworkAccess": "Disabled"},
            },
            params["keyVaultResourceId"]: {
                "name": "kv-shared-001",
                "properties": {"enableRbacAuthorization": True},
            },
            params["foundryAccountResourceId"]: {"name": "aif-shared"},
            f"{params['foundryAccountResourceId']}/projects/proj-default": {"name": "proj-default"},
        }

        live = preflight_appservice.validate_live_resources(
            params, arm_get=lambda rid, _ver: responses[rid]
        )
        assert live["planSku"] == "P1v3"
        assert live["storagePublicNetworkAccess"] == "Disabled"

        # Missing Microsoft.Web service endpoint on client subnet must fail closed
        responses[params["allowedSubnetResourceIds"][0]] = {"properties": {"serviceEndpoints": []}}
        with pytest.raises(preflight_appservice.PreflightError, match="Microsoft.Web"):
            preflight_appservice.validate_live_resources(
                params, arm_get=lambda rid, _ver: responses[rid]
            )


class TestGitHubActionsWorkflow:
    WORKFLOW_PATH = ROOT / ".github" / "workflows" / "deploy-appservice.yml"
    CI_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "ci.yml"
    OIDC_SCRIPT_PATH = ROOT / "scripts" / "setup_github_actions.ps1"

    @classmethod
    def _workflow(cls) -> dict:
        loaded = yaml.safe_load(_text(cls.WORKFLOW_PATH))
        # PyYAML parses bare `on:` as boolean True under YAML 1.1 rules.
        if True in loaded and "on" not in loaded:
            loaded["on"] = loaded.pop(True)
        return loaded

    def test_triggers_on_every_push_to_main_and_manual_dispatch(self):
        wf = self._workflow()
        triggers = wf["on"]

        assert "push" in triggers
        assert triggers["push"]["branches"] == ["main"]
        assert "paths" not in triggers["push"]
        assert "workflow_dispatch" in triggers
        assert wf["concurrency"]["cancel-in-progress"] is False

    def test_uses_oidc_without_stored_secrets_and_gates_on_imports_and_pytest(self):
        wf = self._workflow()
        assert wf["permissions"] == {"contents": "read"}

        package_job = wf["jobs"]["package"]
        package_runs = "\n".join(
            step.get("run", "") for step in package_job["steps"] if "run" in step
        )
        assert "import src, src.main, src.scheduler, src.hosted_agent" in package_runs
        assert "pytest tests/" in package_runs
        assert "--vendor-dependencies" in package_runs

        deploy_job = wf["jobs"]["deploy"]
        assert deploy_job["needs"] == "package"
        assert deploy_job["permissions"] == {"contents": "read", "id-token": "write"}
        uses = [step.get("uses", "") for step in deploy_job["steps"]]
        assert any(u.startswith("azure/login@v2") for u in uses)

    def test_cleans_up_temp_ip_rules_and_verifies_health_webjob_and_auth_boundaries(self):
        wf = self._workflow()
        deploy_steps = wf["jobs"]["deploy"]["steps"]
        deploy_script = "\n".join(step.get("run", "") for step in deploy_steps if "run" in step)

        assert "trap cleanup_temp_rules EXIT" in deploy_script
        assert "allow-gh-runner-temp" in deploy_script
        assert "az webapp deploy" in deploy_script
        assert "/health" in deploy_script
        assert "triggeredwebjobs/azbrief-digest-dispatcher" in deploy_script
        assert "/api/analyze" in deploy_script
        assert "/admin" in deploy_script

        for match in re.finditer(r"python3 -c '([^']+)'", deploy_script, re.S):
            ast.parse(match.group(1))

    def test_ci_workflow_watches_appservice_assets(self):
        ci = yaml.safe_load(_text(self.CI_WORKFLOW_PATH))
        triggers = ci.get("on") or ci[True]
        assert "appservice/**" in triggers["push"]["paths"]
        assert "appservice/**" in triggers["pull_request"]["paths"]

    def test_setup_github_actions_script_parses_and_grants_subnet_rbac_for_selected_networks(self):
        script = _text(self.OIDC_SCRIPT_PATH)
        assert "de139f84-1756-47ae-9be6-808fbbe84772" in script  # Website Contributor
        assert "acdd72a7-3385-48ef-bd42-f606fba81ae7" in script  # Reader
        assert "4d97b98b-1d4f-4787-a291-c67834d212e7" in script  # Network Contributor on subnet
        assert "vnetSubnetResourceId" in script

        pwsh = shutil.which("pwsh")
        if pwsh is None:
            pytest.skip("PowerShell 7 is not installed")
        command = (
            "$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
            f"'{self.OIDC_SCRIPT_PATH}',[ref]$null,[ref]$e);if($e){{$e|%{{$_.Message}};exit 1}}"
        )
        result = subprocess.run(
            [pwsh, "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=60
        )
        assert result.returncode == 0, result.stdout + result.stderr
