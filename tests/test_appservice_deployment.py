"""Static contract tests of the App Service topology: package, WebJob, Bicep, and customer kit."""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

from scripts import package_appservice
from src.config import Settings
from src.services.microsoft_learn import ALLOWED_FETCH_DOMAINS, DOCUMENTATION_REDIRECT_DOMAINS

ROOT = Path(__file__).resolve().parent.parent
BICEP = ROOT / "infra" / "appservice" / "main.bicep"
KIT = ROOT / "infra" / "appservice"
WEBJOB_DIR = ROOT / "appservice" / "webjobs" / "triggered" / "azbrief-digest-dispatcher"
JOB_ARCHIVE_DIR = "App_Data/jobs/triggered/azbrief-digest-dispatcher"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_bash(script: str, folder: Path, *arguments: str) -> subprocess.CompletedProcess:
    if sys.platform == "win32" or shutil.which("bash") is None:
        pytest.skip("needs a native bash")
    driver = folder / "driver.sh"
    driver.write_text(script, encoding="utf-8")
    return _captured(["bash", str(driver), *arguments])


def _run_pwsh(script: str, folder: Path) -> subprocess.CompletedProcess:
    if shutil.which("pwsh") is None:
        pytest.skip("PowerShell 7 is not installed")
    driver = folder / "driver.ps1"
    driver.write_text(script, encoding="utf-8")
    return _captured(["pwsh", "-NoProfile", "-File", str(driver)])


def _captured(command: list[str]) -> subprocess.CompletedProcess:
    options = {"capture_output": True, "encoding": "utf-8", "errors": "replace", "timeout": 180}
    return subprocess.run(command, **options)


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

    def test_launchers_of_the_packaging_host_stay_out(self, tmp_path, monkeypatch):
        def install(*_args, **_kwargs):
            (tmp_path / "bin").mkdir()
            (tmp_path / "bin" / "uvicorn.exe").write_bytes(b"MZ")
            (tmp_path / "uvicorn-1.dist-info").mkdir()
            record = "../../bin/uvicorn.exe,sha256=abc,2\nuvicorn/main.py,sha256=def,9\n"
            (tmp_path / "uvicorn-1.dist-info" / "RECORD").write_text(record, encoding="utf-8")
            return subprocess.CompletedProcess([], 0)

        monkeypatch.setattr(package_appservice.subprocess, "run", install)
        package_appservice.vendor_dependencies(tmp_path)

        assert [path.name for path in tmp_path.iterdir()] == ["uvicorn-1.dist-info"]
        record = _text(tmp_path / "uvicorn-1.dist-info" / "RECORD")
        assert record == "uvicorn/main.py,sha256=def,9\n"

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


class TestBicep:
    @pytest.fixture(scope="class")
    @staticmethod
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
        assert "MAIL_LOGIC_APP_URL" in main
        outputs = main[main.index("\noutput ") :]
        assert not re.search(r"= (adminPassword|entraClientSecret)\s*$", outputs, re.M)
        # Nothing creates this secret, so a reference to it would never resolve.
        assert "API_KEY" not in main
        # The diagnostics also have to know the references that a customer adds.
        assert "items(union(secretSettings, appSettings))" in main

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
        assert {"CHECKPOINT_BLOB_URL", "MAIL_ENABLED", "AUTH_PROVIDER"} <= names

    def test_a_storage_account_closed_to_the_internet_gets_a_private_endpoint(self, main):
        closed = "enablePrivateNetworking && !empty(effectivePeSubnetId) ? 'Disabled' : 'Enabled'"
        assert closed in main.split("resource storage ")[1].split("\nresource ")[0]
        assert (
            "var shouldCreateStoragePe = hasPeSubnet && "
            "(createStorage ? enablePrivateNetworking : createStoragePrivateEndpoint)" in main
        )
        assert "storageAccountId: createStorage ? storage!.id : existingStorageAccountId" in main

    def test_roles_are_scoped_to_the_resources_that_need_them(self):
        storage = _text(KIT / "storage-setup.bicep")
        keyvault = _text(KIT / "keyvault-setup.bicep")

        assert "ba92f5b4-2d11-453d-a403-e96b0029c9fe" in storage  # Blob Data Contributor
        assert "b7e6dc6d-f1e8-4753-8033-0f276bb0955b" not in storage  # no Blob Data Owner
        assert "4633458b-17de-408a-b874-0445c86b69e6" in keyvault  # Secrets User, not Officer
        assert "b86a8fe4-44ce-4948-aee5-eccb2c155cd7" not in keyvault

    def test_every_readable_subscription_is_inspected_unless_some_are_named(self, main):
        assert "param targetSubscriptionIds string = ''" in main
        assert "'AZBRIEF_SUBSCRIPTION_IDS', value: targetSubscriptionIds" in main
        assert "AZURE_SUBSCRIPTION_ID" not in main

    def test_key_vault_secrets_are_written_only_when_a_value_is_supplied(self):
        keyvault = _text(ROOT / "infra/appservice/keyvault-setup.bicep")

        assert "if (storeSecret && !empty(adminPassword))" in keyvault
        assert "if (!empty(entraClientSecretName) && !empty(entraClientSecret))" in keyvault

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
        assert (
            "var shouldCreateKvPe = hasKeyVault && (createKeyVault || createKeyVaultPrivateEndpoint) && hasPeSubnet"
            in bicep_text
        )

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

    @pytest.mark.skipif(shutil.which("bicep") is None, reason="bicep CLI is not installed")
    @pytest.mark.parametrize("folder", ["infra/appservice", "logicapp/infra"])
    def test_tracked_templates_match_their_bicep_source(self, folder, tmp_path):
        compiled = tmp_path / "azuredeploy.json"
        result = subprocess.run(
            [shutil.which("bicep"), "build", str(ROOT / folder / "main.bicep")]
            + ["--outfile", str(compiled)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr

        def content(path: Path) -> dict:
            # 중첩 모듈에도 컴파일러 버전과 해시가 들어가므로 모든 깊이에서 뺀다.
            return json.loads(
                _text(path),
                object_hook=lambda item: {k: v for k, v in item.items() if k != "_generator"},
            )

        assert content(ROOT / folder / "azuredeploy.json") == content(compiled)


APP_SETTINGS = {
    "LOG_LEVEL": "DEBUG",
    "MAX_CONCURRENT_ANALYSES": 2,
    "OTEL_ENABLED": True,
    "X": ["a"],
}
APP_SETTINGS_AS_TEXT = {
    "LOG_LEVEL": "DEBUG",
    "MAX_CONCURRENT_ANALYSES": "2",
    "OTEL_ENABLED": "true",
    "X": '["a"]',
}

# Two refused exits of a proxy, then five answers in a row, then none, which ends the attempt.
REACHABILITY = ["False", "20.24.150.112,52.163.76.177", "True", "False", "11"]

# What the app and ARM answer after an upload, and what the deployers conclude. "old" and "new" are
# answers with HTTP 200 of the version that ran before and of the uploaded one.
STARTS = [
    (["old", "new"], ["RuntimeStarting"], "the new version answers on /api/health"),
    # ARM keeps reporting a failure when the version before was broken.
    (["503", "new"], ["RuntimeFailed"], "the new version answers on /api/health"),
    (["403"] * 2, ["RuntimeStarting", "RuntimeSuccessful"], "confirmed by the platform"),
    (["000"] * 5, [""] * 5, "unverified"),
    # The old version answers for a minute while the new one fails.
    (
        ["old", "503", "000"],
        ["RuntimeStarting", "RuntimeStarting", "RuntimeFailed"],
        "The app did not start (RuntimeFailed). crashed",
    ),
    (["500"] * 5, ["RuntimeSuccessful"] * 5, "The app started, but"),
]
HEALTH_ANSWERS = {
    "old": '{"status":"healthy","started_at":"2026-12-28T23:59:59.9Z"}200',
    "new": '{"status":"healthy","started_at":"2026-12-29T02:17:50.1Z"}200',
}


def _subnet(name: str, prefix: str, **used) -> dict:
    return {
        "id": f"/vnet/subnets/{name}",
        "name": name,
        "addressPrefix": prefix,
        "delegations": [{"serviceName": "Microsoft.Web/serverFarms"}],
        **used,
    }


USED_SUBNET = _subnet("kt-app-01", "10.0.0.0/27", serviceAssociationLinks=[{"id": "x"}])


class TestCustomerKit:
    @pytest.mark.parametrize(
        ("script", "pattern"),
        [
            ("Deploy-AppService.ps1", r"^      (\w+)\s+= @\{ value = "),
            ("deploy-appservice.sh", r'^        "(\w+)": \{"value": '),
        ],
    )
    def test_the_deployers_pass_only_parameters_the_template_declares(self, script, pattern):
        declared = set(re.findall(r"^param (\w+) ", _text(BICEP), re.M))
        passed = set(re.findall(pattern, _text(KIT / script), re.M))
        assert {"webAppName", "foundryEndpoint", "foundryModelDeployment"} <= passed
        assert passed <= declared, passed - declared

    def test_bash_reads_the_example_configuration(self):
        script = _text(KIT / "deploy-appservice.sh")
        reader = re.search(
            r"""eval "\$\("\$PY_HELPER" - "\$CONFIG_FILE" <<'PY'\n(.*?)^PY$""", script, re.S | re.M
        ).group(1)
        example = KIT / "deploy.config.example.json"
        result = subprocess.run(
            [sys.executable, "-", str(example)],
            input=reader,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert result.returncode == 0, result.stderr
        values = dict(line.split("=", 1) for line in result.stdout.splitlines())
        expected = json.loads(_text(example))
        assert values["NAME"] == expected["webAppName"]
        assert values["ALLOWED_IP_CIDRS"] == "211.47.20.25/32,211.47.20.26/32"
        assert values["FOUNDRY_MODEL_DEPLOYMENT"] == expected["foundryModelDeployment"]
        assert values["ENABLE_MAIL"] == "true"

    def test_bash_options_win_over_the_configuration_file(self, tmp_path):
        head = _text(KIT / "deploy-appservice.sh").split("\nif [ -t 0 ] ")[0]
        names = "NAME USE_KV_SECRET VNET_ROUTE_ALL SCHEDULE_CRON ADMIN_PASSWORD_HASH AUTH_PROVIDER"
        script = f'{head}\nfor name in {names}; do echo "$name=${{!name}}"; done\n'
        options = ["--use-keyvault-secret", "--no-vnet-route-all", "--schedule-cron", "0 5 * * *"]
        options += ["--admin-password-hash", "scrypt:mine"]
        example = str(KIT / "deploy.config.example.json")
        output = _run_bash(script, tmp_path, "--config", example, *options).stdout
        assert output.splitlines()[1:] == [
            "NAME=app-az01-stg-cloudwiz-msp-azbrief-01",
            "USE_KV_SECRET=true",
            "VNET_ROUTE_ALL=false",
            "SCHEDULE_CRON=0 5 * * *",
            "ADMIN_PASSWORD_HASH=scrypt:mine",
            "AUTH_PROVIDER=password",
        ]

    @pytest.mark.parametrize(
        ("site", "file_hash", "app_hash", "vault", "secrets", "expected"),
        [
            (False, "INITIAL", "", False, "", "INITIAL|"),
            # An update must not bring the initial password back.
            (True, "INITIAL", "scrypt:16384:8:1:SALT:DIGEST", False, "", "APP|"),
            (True, "INITIAL", "", False, "", "INITIAL|"),
            (True, "FILE", "scrypt:16384:8:1:SALT:DIGEST", False, "", "FILE|"),
            (True, "INITIAL", "", True, "app-admin-password", "INITIAL|"),
            (True, "INITIAL", "", True, "another-secret", "INITIAL|password"),
        ],
    )
    @pytest.mark.parametrize("script", ["Deploy-AppService.ps1", "deploy-appservice.sh"])
    def test_an_update_keeps_the_admin_password(
        self, script, site, file_hash, app_hash, vault, secrets, expected, tmp_path
    ):
        source = _text(KIT / script)
        initial = re.search(r"pbkdf2_sha256:600000:[0-9a-f]+:[0-9a-f]+", source)[0]
        app_hash = app_hash.replace("SALT", "s" * 22).replace("DIGEST", "d" * 43)
        in_file = initial if file_hash == "INITIAL" else f"pbkdf2_sha256:9:{'a' * 32}:{'b' * 64}"
        if script.endswith(".sh"):
            block = re.search(
                r"^GENERATED_PASSWORD=0\n.*?(?=^DEPLOY_WEBAPP_PE=)", source, re.S | re.M
            )[0]
            output = _run_bash(
                f"""set -euo pipefail
AUTH_PROVIDER=password NAME=app WEBAPP_ARM_ID=/site EXISTING_KV_ID=/kv ROTATE_PASSWORD=0
INITIAL_PASSWORD_HASH='{initial}' ADMIN_PASSWORD_HASH='{in_file}' ADMIN_PASSWORD=
EXISTING_SITE_JSON='{"{}" if site else ""}' USE_KV_SECRET={str(vault).lower()}
az() {{ case "$*" in */appsettings/list*) echo '{app_hash}' ;; */kv/secrets*) echo '{secrets}' ;; esac; }}
{block}
echo "$ADMIN_PASSWORD_HASH|$ADMIN_PASSWORD"
""",
                tmp_path,
            ).stdout
        else:
            helpers = re.search(
                r"^function Test-PasswordHashFormat.*?(?=^function New-Pbkdf2)", source, re.S | re.M
            )[0]
            helpers += re.search(r"^function Get-ConfigProp.*?^\}\n", source, re.S | re.M)[0]
            block = re.search(
                r"^  \$generatedBicepPw = .*?(?=^  \$inboundRulesForRestore)", source, re.S | re.M
            )[0]
            output = _run_pwsh(
                f"""$AuthProvider = 'password'; $Name = 'app'; $webAppId = '/site'; $existingKvId = '/kv'
$initialPasswordHash = '{initial}'; $AdminPasswordHash = '{in_file}'
$existingSite = ${site}; $UseKeyVaultSecret = ${vault}
function Invoke-AzJson {{
  if ("$args" -match '/appsettings/list') {{ return '{{"properties": {{"ADMIN_PASSWORD_HASH": "{app_hash}"}}}}' | ConvertFrom-Json }}
  '{{"value": [{{"name": "{secrets}"}}]}}' | ConvertFrom-Json
}}
{helpers}
{block}
"$AdminPasswordHash|$bicepPw"
""",
                tmp_path,
            ).stdout
        names = {initial: "INITIAL", app_hash: "APP", in_file: file_hash}
        stored, _, password = output.strip().partition("|")
        assert f"{names[stored]}|{password}" == expected

    @pytest.mark.parametrize(
        ("lost", "result"), [(0, "new 1"), (1, "new 2"), (9, "The ZIP deployment did not finish")]
    )
    @pytest.mark.parametrize("script", ["Deploy-AppService.ps1", "deploy-appservice.sh"])
    def test_a_package_lost_in_a_restart_of_kudu_is_sent_again(
        self, script, lost, result, tmp_path
    ):
        source = _text(KIT / script)
        old = {"id": "old", "complete": True, "status": 4}
        stuck = {"id": "temp-1", "complete": False, "status": 0, "status_text": "Receiving"}
        done = {**old, "id": "new", "start_time": "2026-12-29T02:16:29.1Z"}
        before, waiting, finished = (
            json.dumps(x) for x in ([old], [stuck, old], [done, stuck, old])
        )
        if script.endswith(".sh"):
            block = re.search(
                r'^send_package\(\) \{\n.*?^if \[ -z "\$DEPLOYMENT_ID" \][^\n]*\n',
                source,
                re.S | re.M,
            )[0]
            ran = _run_bash(
                f"""set -euo pipefail
cd '{tmp_path}'; : > uploads
NAME=app PACKAGE_PATH=p.zip BEFORE_IDS=old TEMP_SCM_OPENED=0 PY_HELPER='{sys.executable}' RESOLVE_ARGS=()
sleep() {{ :; }}
az() {{ echo token; }}
curl() {{
  case "$*" in *api/publish*) echo x >> uploads; printf 202; return ;; esac
  if [ "$(wc -l < uploads)" -gt {lost} ]; then echo '{finished}'; else echo '{waiting}'; fi
}}
{block}
echo "$DEPLOYMENT_ID $(wc -l < uploads | tr -d ' ')"
""",
                tmp_path,
            )
        else:
            block = re.search(
                r"^    function Get-KuduDeployments \{\n.*?^    if \(-not \$deployed\)[^\n]*\n",
                source,
                re.S | re.M,
            )[0]
            ran = _run_pwsh(
                f"""$ErrorActionPreference = 'Stop'; $Name = 'app'; $PackagePath = 'p.zip'; $uploads = 0
$nullDevice = 'x'; $useCurlResolve = $false; $tempScmOpened = $false; $deployMode = 'x'; $curlCmd = 'Send-Request'
$kudu = 'https://app/api/deployments'
function Start-Sleep {{ }}
function Write-Step {{ }}
function Invoke-Az {{ 'token' }}
function Send-Request {{
  $global:LASTEXITCODE = 0
  if ("$args" -match 'api/publish') {{ $script:uploads++; return '202' }}
  if ($script:uploads -eq 0) {{ '{before}' }} elseif ($script:uploads -gt {lost}) {{ '{finished}' }} else {{ '{waiting}' }}
}}
{block}
"$($latest.id) $uploads"
""",
                tmp_path,
            )
        assert result in ran.stdout + ran.stderr
        assert (ran.returncode == 0) == (lost < 9)

    @pytest.mark.parametrize(
        ("statuses", "asked", "warning"),
        [
            (["AccessToKeyVaultDenied", "AccessToKeyVaultDenied", "Resolved"], 3, ""),
            # Waiting does not create a missing secret.
            (["SecretNotFound"], 1, "The app cannot read ADMIN_PASSWORD: SecretNotFound"),
            (["AccessToKeyVaultDenied"] * 20, 20, "ADMIN_PASSWORD: AccessToKeyVaultDenied"),
        ],
    )
    @pytest.mark.parametrize("script", ["Deploy-AppService.ps1", "deploy-appservice.sh"])
    def test_secrets_are_read_again_until_the_new_role_applies(
        self, script, statuses, asked, warning, tmp_path
    ):
        source = _text(KIT / script)
        (tmp_path / "statuses").write_text("\n".join(statuses) + "\n", encoding="utf-8")
        if script.endswith(".sh"):
            function = re.search(r"^wait_vault_references\(\) \{\n.*?^\}\n", source, re.S | re.M)[0]
            ran = _run_bash(
                f"""set -euo pipefail
cd '{tmp_path}'; : > calls
REFRESH_URL=/refresh
sleep() {{ :; }}
az() {{
  echo x >> calls
  local status; status="$(sed -n "$(wc -l < calls | tr -d ' ')p" statuses)"
  if [ "$status" != Resolved ]; then printf 'ADMIN_PASSWORD\t%s\n' "$status"; fi
}}
{function}
wait_vault_references 2>&1
wc -l < calls | tr -d ' '
""",
                tmp_path,
            )
        else:
            functions = re.search(r"^function Get-ConfigProp.*?^\}\n", source, re.S | re.M)[0]
            functions += re.search(r"^function Wait-VaultReferences.*?^\}\n", source, re.S | re.M)[
                0
            ]
            ran = _run_pwsh(
                f"""$calls = 0; $statuses = Get-Content '{tmp_path / "statuses"}'
function Start-Sleep {{ }}
function Invoke-AzJson {{
  $status = @($script:statuses)[$script:calls++]
  "{{""value"": [{{""name"": ""ADMIN_PASSWORD"", ""properties"": {{""status"": ""$status""}}}}]}}" | ConvertFrom-Json
}}
{functions}
Wait-VaultReferences '/refresh' 3>&1 | ForEach-Object {{ "$_" }}
$calls
""",
                tmp_path,
            )
        assert ran.returncode == 0, ran.stderr
        *messages, calls = ran.stdout.splitlines()
        assert int(calls) == asked
        assert warning in "".join(messages) if warning else not messages

    @pytest.mark.parametrize(
        "script",
        [
            KIT / "Deploy-AppService.ps1",
            KIT / "deploy-appservice.sh",
            ROOT / "logicapp" / "infra" / "Deploy-MailLogicApp.ps1",
            ROOT / "logicapp" / "infra" / "deploy-mail-logicapp.sh",
        ],
        ids=lambda path: path.name,
    )
    def test_cli_queries_use_functions_that_exist(self, script):
        # There is no to_lower(). The scripts hide the error of an optional lookup, so the one of the
        # Foundry account failed on every run and nobody saw that no model was deployed.
        queries = re.findall(r"""--query ["'](.*?)["'] """, _text(script))
        used = set(re.findall(r"\b([a-z_]+)\(", " ".join(queries)))
        assert used <= {"contains", "join", "length", "not_null", "starts_with", "to_string"}

    @pytest.mark.parametrize(
        "script",
        [
            KIT / "deploy-appservice.sh",
            KIT / "build-package.sh",
            ROOT / "logicapp" / "infra" / "deploy-mail-logicapp.sh",
        ],
        ids=lambda path: path.name,
    )
    def test_bash_scripts_run_on_the_bash_of_macos(self, script):
        assert not re.search(r"\$\{\w+(,,|\^\^)\}|declare -A|mapfile|readarray", _text(script))

    def test_python_inside_bash_survives_the_quoting(self):
        # A single quote would end the string of the shell, and the names inside would lose theirs.
        blocks = re.findall(
            r""""\$PY_HELPER" -c '(.*?)'""", _text(KIT / "deploy-appservice.sh"), re.S
        )
        assert len(blocks) > 15
        for block in blocks:
            compile(block, "deploy-appservice.sh", "exec")

    def test_bash_arguments_reach_the_parameter_they_belong_to(self, tmp_path):
        script = _text(KIT / "deploy-appservice.sh")
        call, body = re.search(
            r"""^"\$PY_HELPER" - ("\$PARAM_FILE".*?) <<'PY'\n(import json, sys\na = .*?)^PY$""",
            script,
            re.S | re.M,
        ).groups()
        names = re.findall(r'"(\$\(.*?\)|\$\{[^}]+\}|\$\w+)"', call.replace("\\\n", " "))
        target = tmp_path / "parameters.json"
        values = [re.sub(r"^\$\{?(\w+).*", r"\1", name) for name in names]
        values[:4] = [str(target), "{}", "{}", "[]"]
        values[values.index("APP_SETTINGS_JSON")] = json.dumps(APP_SETTINGS)
        subprocess.run([sys.executable, "-", *values], input=body, text=True, check=True)

        parameters = json.loads(_text(target))["parameters"]
        for name, variable in {
            "webAppName": "NAME",
            "operatorObjectIds": "OPERATOR_OBJECT_IDS",
            "foundryEndpoint": "FOUNDRY_ENDPOINT",
            "foundryModelDeployment": "FOUNDRY_MODEL_DEPLOYMENT",
            "scheduleCronExpression": "SCHEDULE_CRON",
            "mailLogicAppSecretName": "MAIL_LOGIC_SECRET",
            "vaultPrivateDnsZoneId": "VAULT_DNS_ID",
            "managedIdentityName": "MANAGED_IDENTITY_NAME",
            "dedicatedKeyVaultName": "DEDICATED_KV_NAME",
        }.items():
            assert parameters[name]["value"] == variable, name
        assert parameters["tags"]["value"]["Application"] == "APP_SLUG"
        assert parameters["appSettings"]["value"] == APP_SETTINGS_AS_TEXT

    @pytest.mark.skipif(shutil.which("pwsh") is None, reason="PowerShell 7 is not installed")
    def test_powershell_writes_app_settings_as_text(self, tmp_path):
        function = re.search(
            r"^function ConvertTo-AppSettings.*?^\}\n",
            _text(KIT / "Deploy-AppService.ps1"),
            re.S | re.M,
        )[0]
        driver = tmp_path / "driver.ps1"
        driver.write_text(
            f"{function}\nConvertTo-AppSettings ('{json.dumps(APP_SETTINGS)}' | ConvertFrom-Json) "
            "| ConvertTo-Json",
            encoding="utf-8",
        )
        result = subprocess.run(
            ["pwsh", "-NoProfile", "-File", str(driver)], capture_output=True, text=True, check=True
        )
        assert json.loads(result.stdout) == APP_SETTINGS_AS_TEXT

    @pytest.mark.parametrize("assign", [False, True])
    @pytest.mark.parametrize("script", ["Deploy-AppService.ps1", "deploy-appservice.sh"])
    def test_roles_are_assigned_on_request_and_otherwise_printed(self, script, assign, tmp_path):
        source = _text(KIT / script)
        # ARM fails the deployment when an administrator has assigned the role before.
        assert "assignDataPlaneRbac" not in source

        if script.endswith(".sh"):
            if sys.platform == "win32" or shutil.which("bash") is None:
                pytest.skip("needs a native bash")
            pattern = (
                r"^app_roles\(\) \{\n.*?^fi\n",
                r'^if \[ "\$DO_RBAC" = "false" \]; then\n.*?^fi\n',
            )
            command = ["bash"]
            head = f"""set -euo pipefail
PRINCIPAL_ID=ID CURRENT_SUB=S TARGET_SUBSCRIPTION_IDS= FD_ACCOUNT_ID=/ai FD_PROJECT_NAME=azbrief
STORAGE_ID=/st KEY_VAULT_ID=/kv RESOURCE_GROUP=rg NAME=app DO_RBAC={str(assign).lower()} REFRESH_URL=/refresh
deploy_output() {{ echo shop-artifacts; }}
az() {{ echo "called $*"; }}
"""
        else:
            if shutil.which("pwsh") is None:
                pytest.skip("PowerShell 7 is not installed")
            pattern = (
                r"^  \$appRoles = .*?^  if \(\$doRoleAssignments\) \{\n.*?^  \}\n",
                r"^  if \(-not \$doRoleAssignments\) \{\n.*?^  \}\n",
            )
            command = ["pwsh", "-NoProfile", "-File"]
            ids = re.findall(r"^  (\$\w+RoleId = '[0-9a-f-]{36}')$", source, re.M)
            head = f"""{"; ".join(ids)}
$principalId = 'ID'; $subscription = 'S'; $TargetSubscriptionIds = @(); $storageContainerName = 'shop-artifacts'
$foundryAccountResourceId = '/ai'; $fdProjectName = 'azbrief'; $KeyVaultName = 'kv'; $refreshUrl = '/refresh'
$deployOutputs = @{{ storageAccountId = @{{ value = '/st' }}; keyVaultId = @{{ value = '/kv' }} }}
$doRoleAssignments = ${assign}
function Write-Step {{ }}
function Invoke-Az {{ Write-Host "called $args" }}
"""
        blocks = "".join(re.search(part, source, re.S | re.M)[0] for part in pattern)
        driver = tmp_path / f"driver{Path(script).suffix}"
        driver.write_text(head + blocks, encoding="utf-8")
        output = subprocess.run(
            [*command, str(driver)], capture_output=True, text=True, timeout=60, check=True
        ).stdout

        reader = "acdd72a7-3385-48ef-bd42-f606fba81ae7"
        everything = "/providers/Microsoft.Management/managementGroups/<management group>"
        roles = [
            (reader, "/subscriptions/S" if assign else everything),
            # On the account the role would also open the projects of other applications.
            ("53ca6127-db72-4b80-b1b0-d745d6d5456d", "/ai/projects/azbrief"),
            (reader, "/ai"),
            (
                "ba92f5b4-2d11-453d-a403-e96b0029c9fe",
                "/st/blobServices/default/containers/shop-artifacts",
            ),
            ("4633458b-17de-408a-b874-0445c86b69e6", "/kv"),
        ]
        verb, quote, end = ("called", "", " -o none") if assign else ("  az", "'", "")
        assert [line for line in output.splitlines() if "role assignment create" in line] == [
            f"{verb} role assignment create --assignee-object-id ID --assignee-principal-type "
            f"ServicePrincipal --role {role} --scope {quote}{scope}{quote}{end}"
            for role, scope in roles
        ]
        # A restart alone leaves the references to the vault unresolved.
        assert ("  az rest --method post --url '/refresh'" in output.splitlines()) != assign

    @pytest.mark.parametrize("script", ["Deploy-AppService.ps1", "deploy-appservice.sh"])
    def test_an_upgrade_removes_files_that_no_longer_ship(self, script):
        assert "api/publish?type=zip&clean=true&" in _text(KIT / script)

    def test_bash_learns_which_address_app_service_refuses(self, tmp_path):
        """IP services report another address than App Service sees behind some proxies."""
        if sys.platform == "win32" or shutil.which("bash") is None:
            pytest.skip("needs a native bash")
        functions = re.search(
            r"^CALLER_IPS_CSV=.*?^scm_reachable\(\) \{\n.*?^\}\n",
            _text(KIT / "deploy-appservice.sh"),
            re.S | re.M,
        )[0]
        driver = tmp_path / "driver.sh"
        driver.write_text(
            f"""set -euo pipefail
NAME=app
az() {{ echo token; }}
curl() {{
  echo call >> '{tmp_path}/calls'
  case "$(wc -l < '{tmp_path}/calls' | tr -d ' ')" in
    1|4) printf 'HTTP/1.1 403 Ip Forbidden\\r\\nx-ms-forbidden-ip: 20.24.150.112\\r\\n\\r\\nstatus=403' ;;
    2) printf 'HTTP/1.1 403 Ip Forbidden\\r\\nX-Ms-Forbidden-Ip: 52.163.76.177\\r\\n\\r\\nstatus=403' ;;
    11) printf 'status=000'; return 7 ;;
    *) printf 'HTTP/1.1 200 OK\\r\\n\\r\\nstatus=200' ;;
  esac
}}
{functions}
answer() {{ if scm_reachable; then echo True; else echo False; fi; }}
answer; echo "$CALLER_IPS_CSV"; answer; answer
wc -l < '{tmp_path}/calls' | tr -d ' '
""",
            encoding="utf-8",
        )
        result = subprocess.run(
            ["bash", str(driver)], capture_output=True, text=True, timeout=60, check=True
        )
        assert result.stdout.split() == REACHABILITY

    @pytest.mark.skipif(shutil.which("pwsh") is None, reason="PowerShell 7 is not installed")
    def test_powershell_learns_which_address_app_service_refuses(self, tmp_path):
        functions = re.search(
            r"^  \$callerPublicIps = .*?^  function Test-ScmReachable \{\n.*?^  \}\n",
            _text(KIT / "Deploy-AppService.ps1"),
            re.S | re.M,
        )[0]
        driver = tmp_path / "driver.ps1"
        driver.write_text(
            f"""$Name = 'app'; $nullDevice = 'x'; $curlCmd = 'Get-Answer'; $calls = 0
function Invoke-Az {{ 'token' }}
function Get-Answer {{
  $script:calls++
  switch ($script:calls) {{
    {{ $_ -in 1, 4 }} {{ 'HTTP/1.1 403 Ip Forbidden', 'x-ms-forbidden-ip: 20.24.150.112', '', 'status=403' }}
    2 {{ 'HTTP/1.1 403 Ip Forbidden', 'X-Ms-Forbidden-Ip: 52.163.76.177', '', 'status=403' }}
    11 {{ 'status=000' }}
    default {{ 'HTTP/1.1 200 OK', '', 'status=200' }}
  }}
}}
{functions}
Test-ScmReachable; $callerPublicIps -join ','; Test-ScmReachable; Test-ScmReachable; $calls
""",
            encoding="utf-8",
        )
        result = subprocess.run(
            ["pwsh", "-NoProfile", "-File", str(driver)],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        assert result.stdout.split() == REACHABILITY

    @pytest.mark.parametrize(("health", "statuses", "conclusion"), STARTS)
    def test_bash_reports_success_only_when_the_new_version_runs(
        self, health, statuses, conclusion, tmp_path
    ):
        if sys.platform == "win32" or shutil.which("bash") is None:
            pytest.skip("needs a native bash")
        function = re.search(
            r'^START_RESULT="unverified"\nwait_app_start\(\) \{\n.*?^\}\n',
            _text(KIT / "deploy-appservice.sh"),
            re.S | re.M,
        )[0]
        for name, lines in {
            "curl": [HEALTH_ANSWERS.get(item, item) for item in health],
            "az": statuses,
        }.items():
            (tmp_path / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
        driver = tmp_path / "driver.sh"
        driver.write_text(
            f"""set -euo pipefail
cd '{tmp_path}'
NAME=app RESOURCE_GROUP=rg WEBAPP_ARM_ID=/site DEPLOYMENT_ID=1 HEALTH_URL=https://app/api/health
DEPLOYED_AT=2026-12-29T02:16:29.1Z PY_HELPER='{sys.executable}' APP_RESOLVE_ARGS=()
sleep() {{ :; }}
next() {{ echo x >> "$1.calls"; sed -n "$(wc -l < "$1.calls" | tr -d ' ')p" "$1"; }}
az() {{ printf '{{"properties": {{"status": "%s", "errors": [{{"message": "crashed"}}]}}}}' "$(next az)"; }}
curl() {{ next curl | tr -d '\\n'; }}
{function}
wait_app_start
echo "$START_RESULT"
""",
            encoding="utf-8",
        )
        result = subprocess.run(["bash", str(driver)], capture_output=True, text=True, timeout=60)
        assert conclusion in result.stdout + result.stderr
        assert result.returncode == ("The app" in result.stderr)
        assert len(_text(tmp_path / "curl.calls").splitlines()) == len(health)
        assert len(_text(tmp_path / "az.calls").splitlines()) == len(statuses)

    @pytest.mark.skipif(shutil.which("pwsh") is None, reason="PowerShell 7 is not installed")
    def test_powershell_reports_success_only_when_the_new_version_runs(self, tmp_path):
        functions = re.search(
            r"^function Get-ConfigProp.*?^function Wait-AppStart.*?^\}\n",
            _text(KIT / "Deploy-AppService.ps1"),
            re.S | re.M,
        )[0]
        cases = tmp_path / "cases.json"
        cases.write_text(
            json.dumps([[[HEALTH_ANSWERS.get(h, h) for h in c[0]], c[1]] for c in STARTS]),
            encoding="utf-8",
        )
        driver = tmp_path / "driver.ps1"
        driver.write_text(
            f"""$Name = 'app'; $ResourceGroup = 'rg'; $curlCmd = 'Get-Health'
function Start-Sleep {{ }}
function Get-Health {{ $script:health[$script:asked++] }}
function Invoke-AzJson {{
  $status = $script:statuses[$script:polled++]
  if ($status) {{ [pscustomobject]@{{ properties = [pscustomobject]@{{ status = $status; errors = @([pscustomobject]@{{ message = 'crashed' }}) }} }} }}
}}
{functions}
foreach ($case in (Get-Content '{cases}' -Raw | ConvertFrom-Json)) {{
  $asked = 0; $polled = 0; $health = @($case[0]); $statuses = @($case[1])
  $uploaded = ([datetime]'2026-12-29T02:16:29.1Z').ToUniversalTime()
  try {{ $result = Wait-AppStart 'https://arm' 'https://app/api/health' $uploaded @() }}
  catch {{ $result = ($_.Exception.Message -split "`n")[0] }}
  "$asked $polled $result"
}}
""",
            encoding="utf-8",
        )
        result = subprocess.run(
            ["pwsh", "-NoProfile", "-File", str(driver)],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        lines = result.stdout.splitlines()
        assert len(lines) == len(STARTS)
        for line, (health, statuses, conclusion) in zip(lines, STARTS):
            assert line.startswith(f"{len(health)} {len(statuses)} {conclusion}"), line

    @pytest.mark.parametrize(
        ("subnets", "picked", "created"),
        [
            # An empty subnet has none of the properties that say what uses it.
            ([USED_SUBNET, _subnet("kt-app-02", "10.0.0.32/27")], "/vnet/subnets/kt-app-02", ""),
            ([USED_SUBNET], "", "kt-app-02 10.0.0.32/27"),
            # The number after the highest one, even when a lower one is free.
            (
                [
                    USED_SUBNET,
                    {**USED_SUBNET, "name": "kt-app-03", "addressPrefix": "10.0.0.32/27"},
                ],
                "",
                "kt-app-04 10.0.0.64/27",
            ),
        ],
    )
    @pytest.mark.parametrize("script", ["Deploy-AppService.ps1", "deploy-appservice.sh"])
    def test_an_unused_subnet_is_picked_before_a_new_one(
        self, script, subnets, picked, created, tmp_path
    ):
        vnet = {"name": "vnet-kt", "addressSpace": {"addressPrefixes": ["10.0.0.0/24"]}}
        vnet_json = json.dumps({**vnet, "subnets": subnets})
        source = _text(KIT / script)
        if script.endswith(".sh"):
            code = re.search(
                r"""\$VNET_SHOW_JSON" \| "\$PY_HELPER" -c '\n(.*?)^' """, source, re.S | re.M
            )[1]
            output = subprocess.run(
                [sys.executable, "-c", code, "", ""],
                input=vnet_json,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            values = dict(line.split("=", 1) for line in output.replace("''", "").splitlines())
            chosen = values["PICK_SBN_ID"]
            planned = f"{values['CREATE_SBN_NAME']} {values['CREATE_SBN_CIDR']}".strip()
        else:
            if shutil.which("pwsh") is None:
                pytest.skip("PowerShell 7 is not installed")
            helpers = re.search(
                r"^function ConvertTo-Ipv4Int64.*?(?=^function Test-PasswordHashFormat)",
                source,
                re.S | re.M,
            )[0]
            block = re.search(r"^  \$newSubnetName = ''\n.*?^  \}\n", source, re.S | re.M)[0]
            driver = tmp_path / "driver.ps1"
            driver.write_text(
                f"""$needsVnetIntegration = $true; $WhatIfPreview = $true; $PrivateEndpointSubnetId = '/vnet/subnets/pe'
function Invoke-AzJson {{
  if ($args -contains 'create') {{ throw 'A preview must not create anything.' }}
  '{vnet_json}' | ConvertFrom-Json
}}
{helpers}
{block}
"$VnetIntegrationSubnetId|$newSubnetName $newCidr"
""",
                encoding="utf-8",
            )
            output = subprocess.run(
                ["pwsh", "-NoProfile", "-File", str(driver)],
                capture_output=True,
                text=True,
                timeout=60,
                check=True,
            ).stdout
            chosen, _, planned = output.splitlines()[-1].partition("|")
        assert (chosen, planned.strip()) == (picked, created)

    @pytest.mark.parametrize("preview", [True, False])
    @pytest.mark.parametrize("script", ["Deploy-AppService.ps1", "deploy-appservice.sh"])
    def test_a_preview_does_not_delegate_the_chosen_subnet(self, script, preview, tmp_path):
        source = _text(KIT / script)
        subnet = json.dumps({"name": "apps", "addressPrefix": "10.0.0.0/27", "delegations": []})
        if script.endswith(".sh"):
            block = re.search(
                r'^if \[ -n "\$VNET_SUBNET_ID" \]; then\n  SUBNET_STATE=.*?^fi\n',
                source,
                re.S | re.M,
            )[0]
            output = _run_bash(
                f"""set -euo pipefail
VNET_SUBNET_ID=/vnet/subnets/apps WHAT_IF_ONLY={int(preview)} PY_HELPER='{sys.executable}'
az() {{ case "$*" in *" show "*) echo '{subnet}' ;; *) echo "called $*" ;; esac; }}
{block}""",
                tmp_path,
            ).stdout
        else:
            block = re.search(
                r"^  if \(\$VnetIntegrationSubnetId\) \{\n    \$subnetObj = .*?^  \}\n",
                source,
                re.S | re.M,
            )[0]
            block = block.replace(" | Out-Null", "")
            output = _run_pwsh(
                f"""$VnetIntegrationSubnetId = '/vnet/subnets/apps'; $WhatIfPreview = ${preview}
function Invoke-AzJson {{ '{subnet}' | ConvertFrom-Json }}
function Invoke-Az {{ "called $args" }}
{block}""",
                tmp_path,
            ).stdout
        assert ("called network vnet subnet update" in output) != preview
        assert ("[What-If]" in output) == preview

    @pytest.mark.parametrize(
        ("closed", "group", "expected"),
        [("true", "blob", "false"), ("true", "vault", "true"), ("false", "vault", "false")],
    )
    def test_bash_adds_a_private_endpoint_only_where_one_is_needed(
        self, closed, group, expected, tmp_path
    ):
        connection = {"privateLinkServiceId": "/ST", "groupIds": ["blob"]}
        endpoints = [
            {"provisioningState": "Succeeded", "privateLinkServiceConnections": [connection]}
        ]
        source = _text(KIT / "deploy-appservice.sh")
        functions = re.search(r"^lower\(\) \{.*?\}\n", source, re.M)[0]
        functions += re.search(r"^lacks_private_endpoint\(\) \{\n.*?^\}\n", source, re.S | re.M)[0]
        output = _run_bash(
            f"""set -euo pipefail
PE_SUBNET_ID=/pe CREATE_MISSING_SHARED_PES=true PY_HELPER='{sys.executable}'
ALL_PES_JSON='{json.dumps(endpoints)}'
az() {{ echo {closed}; }}
{functions}
lacks_private_endpoint /st 2025-06-01 {group}
""",
            tmp_path,
        ).stdout
        assert output.strip() == expected

    @pytest.mark.parametrize(
        "script",
        [
            *KIT.glob("*.ps1"),
            *(ROOT / "logicapp/infra").glob("*.ps1"),
            *(ROOT / "scripts").glob("*.ps1"),
        ],
        ids=lambda path: path.name,
    )
    def test_powershell_scripts_suit_windows_powershell(self, script):
        text = _text(script)
        # Without a byte order mark 5.1 reads the file in the code page of the PC.
        assert text.isascii()
        # It ends the script when curl writes an error, even with 2>$null.
        assert not re.search(r"-f?sS\b", text)

    @pytest.mark.parametrize(
        "guide", ["NETWORK_REQUIREMENTS.md", "appservice/CUSTOMER_DEPLOY_KO.md"]
    )
    def test_customers_can_open_their_firewall_from_the_guide(self, guide):
        text = _text(ROOT / "infra" / guide)
        hosts = {"management.azure.com", "graph.microsoft.com"}
        for host in hosts | ALLOWED_FETCH_DOMAINS | DOCUMENTATION_REDIRECT_DOMAINS:
            assert f"`{host}`" in text, host

    @pytest.mark.parametrize("builder", ["Build-Package.ps1", "build-package.sh"])
    def test_every_file_of_the_kit_exists(self, builder):
        text = _text(KIT / builder)
        listed = set(re.findall(r"""['"]([\w.-]+\.(?:ps1|sh|json|bicep|md))['"],?$""", text, re.M))
        assert {"Deploy-AppService.ps1", "azuredeploy.json", "CUSTOMER_DEPLOY_KO.md"} <= listed
        for name in listed:
            assert (KIT / name).is_file(), name

    @pytest.mark.skipif(shutil.which("pwsh") is None, reason="PowerShell 7 is not installed")
    def test_powershell_scripts_parse(self):
        scripts = [*KIT.glob("*.ps1"), *(ROOT / "scripts").glob("*.ps1")]
        command = (
            "$failed=$false;foreach($f in $args){$e=$null;"
            "[void][System.Management.Automation.Language.Parser]::ParseFile($f,[ref]$null,[ref]$e);"
            'if($e){$failed=$true;"$f $($e[0].Message)"}};if($failed){exit 1}'
        )
        result = subprocess.run(
            ["pwsh", "-NoProfile", "-CommandWithArgs", command, *map(str, scripts)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr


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
        assert "import src, src.main, src.scheduler" in package_runs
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
