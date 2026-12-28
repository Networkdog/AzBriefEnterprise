"""Tests for the Microsoft Graph sendMail transport and its EmailService wiring."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.config import get_settings
from src.email import transport as transport_module
from src.email.digest import DigestItem
from src.email.service import EmailService
from src.email.transport import (
    GRAPH_SCOPE,
    GraphMailTransport,
    LogicAppMailTransport,
    MailTransportError,
)

SENDER = "azbrief@contoso.com"
MESSAGE = {
    "senderAddress": SENDER,
    "recipients": {"to": [{"address": "admin@contoso.com"}]},
    "content": {"subject": "subject", "html": "<p>x</p>", "plainText": "x"},
}


def _credential(token: str = "graph-token"):
    cred = MagicMock()
    cred.get_token.return_value = MagicMock(token=token)
    return cred


def _patch_client(monkeypatch, handler):
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(transport_module.httpx, "AsyncClient", factory)


class TestGraphMailTransport:
    @pytest.mark.parametrize("sender", ["", "invalid-email", "bad space@contoso.com"])
    def test_requires_valid_sender_address(self, sender):
        with pytest.raises(ValueError):
            GraphMailTransport(sender)

    @pytest.mark.asyncio
    async def test_posts_graph_sendmail_with_managed_identity_bearer_token(self, monkeypatch):
        seen = {}
        cred = _credential("token-value")

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["headers"] = dict(request.headers)
            seen["body"] = json.loads(request.content)
            return httpx.Response(202)

        _patch_client(monkeypatch, handler)

        result = await GraphMailTransport(SENDER, credential_factory=lambda: cred).send(MESSAGE)

        cred.get_token.assert_called_once_with(GRAPH_SCOPE)
        assert (
            seen["url"] == "https://graph.microsoft.com/v1.0/users/azbrief%40contoso.com/sendMail"
        )
        assert seen["headers"]["authorization"] == "Bearer token-value"
        assert seen["headers"]["client-request-id"] == result["id"]
        assert seen["body"] == {
            "message": {
                "subject": "subject",
                "body": {"contentType": "HTML", "content": "<p>x</p>"},
                "toRecipients": [{"emailAddress": {"address": "admin@contoso.com"}}],
            },
            "saveToSentItems": False,
        }

    @pytest.mark.asyncio
    async def test_posts_graph_sendmail_with_cc_recipients_and_enforces_combined_limit(
        self, monkeypatch
    ):
        seen = {}
        cred = _credential("token-cc")

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = json.loads(request.content)
            return httpx.Response(202)

        _patch_client(monkeypatch, handler)
        transport = GraphMailTransport(SENDER, credential_factory=lambda: cred)

        msg_with_cc = {
            **MESSAGE,
            "recipients": {
                "to": [{"address": "admin@contoso.com"}],
                "cc": [{"address": "lead@contoso.com"}],
            },
        }
        await transport.send(msg_with_cc)
        assert seen["body"]["message"]["ccRecipients"] == [
            {"emailAddress": {"address": "lead@contoso.com"}}
        ]

        too_many = {
            **MESSAGE,
            "recipients": {
                "to": [{"address": f"u{i}@contoso.com"} for i in range(30)],
                "cc": [{"address": f"c{i}@contoso.com"} for i in range(21)],
            },
        }
        with pytest.raises(MailTransportError) as err:
            await transport.send(too_many)
        assert err.value.status_code == 400

    @pytest.mark.asyncio
    async def test_rejects_mismatched_sender_or_invalid_recipient_bounds(self):
        cred = _credential()
        transport = GraphMailTransport(SENDER, credential_factory=lambda: cred)

        with pytest.raises(MailTransportError) as err:
            await transport.send({**MESSAGE, "senderAddress": "other@contoso.com"})
        assert err.value.status_code == 400
        assert err.value.transient is False

        with pytest.raises(MailTransportError) as err2:
            await transport.send({**MESSAGE, "recipients": {"to": []}})
        assert err2.value.status_code == 400

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
    async def test_transient_statuses_are_flagged_for_one_retry(self, monkeypatch, status):
        _patch_client(monkeypatch, lambda request: httpx.Response(status))

        with pytest.raises(MailTransportError) as error:
            await GraphMailTransport(SENDER, credential_factory=_credential).send(MESSAGE)

        assert error.value.status_code == status
        assert error.value.transient is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [400, 401, 403, 404])
    async def test_rejections_are_not_retried(self, monkeypatch, status):
        _patch_client(monkeypatch, lambda request: httpx.Response(status))

        with pytest.raises(MailTransportError) as error:
            await GraphMailTransport(SENDER, credential_factory=_credential).send(MESSAGE)

        assert error.value.transient is False


class TestEmailServiceDelivery:
    @pytest.fixture
    def configure(self, monkeypatch):
        """Set the mail settings of an :class:`EmailService`."""

        def _configure(**values: str) -> EmailService:
            defaults = {
                "AZURE_TENANT_ID": "00000000-0000-0000-0000-000000000000",
                "MAIL_ENABLED": "true",
                "MAIL_LOGIC_APP_URL": "",
                "MAIL_LOGIC_APP_AUDIENCE": "",
                "EMAIL_SENDER_ADDRESS": SENDER,
                "EMAIL_RECIPIENT_ADDRESS": "admin@contoso.com",
            }
            for name, value in {**defaults, **values}.items():
                monkeypatch.setenv(name, value)
            get_settings.cache_clear()
            monkeypatch.setattr("src.config.get_azure_credential", lambda: _credential("token"))
            return EmailService()

        return _configure

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("relay", "expected"),
        [
            ("", "https://graph.microsoft.com/v1.0/users/azbrief%40contoso.com/sendMail"),
            (
                "https://mail.azurewebsites.net/api/send-mail/triggers/manual/invoke?sig=s",
                "https://mail.azurewebsites.net/api/send-mail/triggers/manual/invoke?sig=s",
            ),
        ],
    )
    async def test_the_relay_is_used_only_when_it_is_configured(
        self, monkeypatch, configure, factory, relay, expected
    ):
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((str(request.url), json.loads(request.content)))
            return httpx.Response(202, json={"status": "accepted"})

        _patch_client(monkeypatch, handler)
        service = configure(MAIL_LOGIC_APP_URL=relay)
        items = [DigestItem(factory.update(), factory.report())]

        assert await service.send_digest(items, date_range="2026-12-07 ~ 2026-12-13")
        [(url, body)] = seen
        assert url == expected
        subject = body["content"]["subject"] if relay else body["message"]["subject"]
        assert subject == "[AzBrief] 조치 필요 1건 | 2026-12-07 ~ 2026-12-13"

    @pytest.mark.asyncio
    async def test_unexpected_errors_do_not_reveal_addresses(self, configure, factory):
        service = configure()
        service._transport = MagicMock(
            send=AsyncMock(side_effect=ValueError("admin@contoso.com rejected"))
        )
        assert not await service.send_digest([DigestItem(factory.update(), factory.report())])
        assert service.last_delivery_error == {
            "error_type": "ValueError",
            "message": "Unexpected ValueError while sending mail",
            "status_code": None,
        }


class TestLogicAppMailTransport:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("sender", [None, ""])
    async def test_relay_uses_its_default_sender_when_unset(self, monkeypatch, sender):
        def accept(request: httpx.Request) -> httpx.Response:
            assert "senderAddress" not in json.loads(request.content)
            return httpx.Response(202)

        _patch_client(monkeypatch, accept)
        relay = LogicAppMailTransport("https://logic.azurewebsites.net/api/send-mail")
        await relay.send({**MESSAGE, "senderAddress": sender})

    def test_rejects_non_https_or_unresolved_keyvault_reference(self):
        with pytest.raises(ValueError):
            LogicAppMailTransport("http://logic.azurewebsites.net/api/send-mail")
        with pytest.raises(ValueError, match="unresolved Key Vault"):
            LogicAppMailTransport(
                "@Microsoft.KeyVault(SecretUri=https://kv.vault.azure.net/secrets/mail)"
            )

    @pytest.mark.asyncio
    async def test_network_error_never_leaks_sas_callback_url(self, monkeypatch):
        secret_url = "https://logic-mail.azurewebsites.net/api/send-mail?sig=SUPER_SECRET_SAS_123"

        def broken_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"Failed connecting to {request.url}", request=request)

        _patch_client(monkeypatch, broken_handler)

        with pytest.raises(MailTransportError) as err:
            await LogicAppMailTransport(secret_url).send(MESSAGE)

        assert "SUPER_SECRET_SAS_123" not in str(err.value)
        assert err.value.__cause__ is None


class TestSharedMailWorkflowContract:
    def test_workflow_enforces_sender_allowlist_and_managed_identity_without_stored_secrets(self):
        repo_root = Path(__file__).resolve().parent.parent
        connections = json.loads((repo_root / "logicapp" / "connections.json").read_text("utf-8"))
        workflow = json.loads(
            (repo_root / "logicapp" / "send-mail" / "workflow.json").read_text("utf-8")
        )

        assert connections == {}
        assert workflow["kind"] == "Stateful"
        trigger_props = workflow["definition"]["triggers"]["manual"]["inputs"]["schema"][
            "properties"
        ]
        assert {"callerApp", "messageId", "senderAddress", "recipients", "content"} <= set(
            trigger_props
        )
        validate = workflow["definition"]["actions"]["Validate_request"]
        route = validate["actions"]["Route_delivery_backend"]
        send_mail = route["actions"]["Send_mail"]["inputs"]
        assert send_mail["body"]["saveToSentItems"] is False
        assert send_mail["authentication"] == {
            "type": "ManagedServiceIdentity",
            "identity": "@appsetting('MAIL_MANAGED_IDENTITY_RESOURCE_ID')",
            "audience": "https://graph.microsoft.com",
        }
        send_mail_acs = route["else"]["actions"]["Send_mail_acs"]["inputs"]
        assert send_mail_acs["authentication"] == {
            "type": "ManagedServiceIdentity",
            "identity": "@appsetting('MAIL_MANAGED_IDENTITY_RESOURCE_ID')",
            "audience": "https://communication.azure.com",
        }
        assert (
            route["else"]["actions"]["Send_mail_acs"]["operationOptions"] == "DisableAsyncPattern"
        )

    def test_workflow_avoids_wdl_ast_string_empty_and_zero_arg_create_array(self):
        repo_root = Path(__file__).resolve().parent.parent
        raw_wf = (repo_root / "logicapp" / "send-mail" / "workflow.json").read_text("utf-8")
        workflow = json.loads(raw_wf)

        assert "createArray()" not in raw_wf
        expr_json = json.dumps(workflow["definition"]["actions"]["Validate_request"]["expression"])
        assert '"empty"' not in expr_json

    def test_logicapp_bicep_uses_identity_storage_with_files_secret_repo(self):
        repo_root = Path(__file__).resolve().parent.parent
        arm = json.loads((repo_root / "logicapp" / "infra" / "azuredeploy.json").read_text("utf-8"))
        resources = arm["resources"]
        if isinstance(resources, dict):
            resources = list(resources.values())
        site = next(res for res in resources if res.get("type") == "Microsoft.Web/sites")
        app_settings = site["properties"]["siteConfig"]["appSettings"]
        by_name = {entry["name"]: entry["value"] for entry in app_settings}

        assert by_name["AzureWebJobsSecretStorageType"] == "Files"
        assert by_name["AzureWebJobsStorage__credential"] == "managedIdentity"
        assert "AzureWebJobsStorage__managedIdentityResourceId" in by_name
        assert "AzureWebJobsStorage__clientId" not in by_name


class TestOffice365SharedMailWorkflowContract:
    @staticmethod
    def _workflow() -> dict:
        repo_root = Path(__file__).resolve().parent.parent
        return json.loads(
            (repo_root / "logicapp" / "send-mail-office365" / "workflow.json").read_text("utf-8")
        )

    def test_maps_to_and_cc_to_one_outlook_submission_with_escaped_text_fallback(self):
        workflow = self._workflow()
        validate = workflow["definition"]["actions"]["Validate_configuration"]["actions"][
            "Validate_request"
        ]
        actions = validate["actions"]
        send = actions["Send_mail"]

        assert actions["Select_to_addresses"]["inputs"] == {
            "from": "@triggerBody()?['recipients']?['to']",
            "select": "@item()?['address']",
        }
        assert actions["Select_cc_addresses"]["inputs"] == {
            "from": "@coalesce(triggerBody()?['recipients']?['cc'], json('[]'))",
            "select": "@item()?['address']",
        }
        assert send["inputs"]["host"]["connection"] == {"referenceName": "office365"}
        assert send["inputs"]["path"] == "/v2/Mail"
        assert send["inputs"]["body"]["To"] == "@join(body('Select_to_addresses'), ';')"
        assert send["inputs"]["body"]["Cc"] == "@join(body('Select_cc_addresses'), ';')"
        assert send["runAfter"] == {
            "Select_to_addresses": ["Succeeded"],
            "Select_cc_addresses": ["Succeeded"],
        }
        body = send["inputs"]["body"]["Body"]
        assert "replace(replace(replace(" in body
        assert body.index("'&', '&amp;'") < body.index("'<'") < body.index("'>'")
        assert "triggerBody()?['content']?['html']" in body

    def test_rejects_recipient_list_injection_and_sender_overrides_without_pinning_callers(self):
        import re

        workflow = self._workflow()
        schema = workflow["definition"]["triggers"]["manual"]["inputs"]["schema"]
        recipients = schema["properties"]["recipients"]["properties"]
        for key in ("to", "cc"):
            pattern = recipients[key]["items"]["properties"]["address"]["pattern"]
            assert re.search(pattern, "operator@example.com")
            for invalid in (
                "",
                "operator@example.com;other@example.com",
                "a@b,c@d",
                " a@b",
                "a@b\n",
                "a@b\r\n",
            ):
                assert re.search(pattern, invalid) is None
        assert recipients["to"]["minItems"] == 1

        validate = workflow["definition"]["actions"]["Validate_configuration"]["actions"][
            "Validate_request"
        ]
        conditions = validate["expression"]["and"]
        assert conditions[0]["lessOrEquals"] == [
            "@add(length(triggerBody()?['recipients']?['to']), "
            "length(coalesce(triggerBody()?['recipients']?['cc'], json('[]'))))",
            50,
        ]
        sender_rule = conditions[3]["or"]
        assert sender_rule[1]["equals"] == [
            "@toLower(trim(coalesce(triggerBody()?['senderAddress'], '')))",
            "@toLower(trim(appsetting('MAIL_DEFAULT_SENDER')))",
        ]
        assert validate["actions"]["Send_mail"]["inputs"]["body"]["From"] == (
            "@trim(appsetting('MAIL_DEFAULT_SENDER'))"
        )
        caller_rules = conditions[4]["or"]
        assert caller_rules[0]["equals"][1] == ""
        assert caller_rules[1]["equals"][1] == "*"
        assert "MAIL_ALLOWED_CALLERS" in caller_rules[2]["contains"][0]

    def test_failure_paths_never_report_acceptance_or_expose_message_content(self):
        workflow = self._workflow()
        definition = workflow["definition"]
        config = definition["actions"]["Validate_configuration"]
        validate = config["actions"]["Validate_request"]
        actions = validate["actions"]
        assert actions["Send_mail"]["inputs"]["retryPolicy"] == {"type": "none"}
        assert actions["Accepted_response"]["runAfter"] == {"Send_mail": ["Succeeded"]}
        assert actions["Failed_response"]["runAfter"] == {
            "Send_mail": ["Failed", "TimedOut", "Skipped"]
        }
        responses = [
            (actions["Accepted_response"], 202),
            (actions["Failed_response"], 502),
            (validate["else"]["actions"]["Rejected_response"], 400),
            (config["else"]["actions"]["Configuration_error_response"], 503),
        ]
        for response, status_code in responses:
            assert response["inputs"]["statusCode"] == status_code
            assert response["inputs"]["body"]["messageId"] == (
                "@outputs('Request_context')?['messageId']"
            )
            assert not {"recipients", "content", "senderAddress"} & set(response["inputs"]["body"])
        for operation in (
            definition["triggers"]["manual"],
            actions["Select_to_addresses"],
            actions["Select_cc_addresses"],
            actions["Send_mail"],
        ):
            assert operation["runtimeConfiguration"]["secureData"]["properties"] == [
                "inputs",
                "outputs",
            ]
