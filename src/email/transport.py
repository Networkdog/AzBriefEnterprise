"""Mail transports: shared Logic App Standard HTTP relay and direct Microsoft Graph ``sendMail``.

Supports two enterprise delivery modes behind the same ``send(message)`` contract:

1. **Shared Logic App Standard Relay** (:class:`LogicAppMailTransport`, ``MAIL_LOGIC_APP_URL``):
   Posts the mail payload to a shared enterprise Logic App Standard ``Request`` trigger
   (for example ``logic-az01-stg-cloudwiz-msp-sendbot-01`` in ``rg-az01-og084902-stg-cloudwiz-msp-common-01``).
   The SAS callback URL is treated as a secret and never logged or echoed in errors.
2. **Direct Microsoft Graph** (:class:`GraphMailTransport`):
   Calls ``POST https://graph.microsoft.com/v1.0/users/{sender}/sendMail`` directly with the
   application's User-Assigned Managed Identity (``Mail.Send``).

A message may have ``attachments`` with ``name``, ``contentType``, ``contentInBase64`` and
``contentId``, the images its HTML shows. ``carries_images`` tells whether they would arrive.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Callable, Optional
from urllib.parse import quote, urlparse

import httpx
from structlog import get_logger

from src.services.shared_result import SharedResult

logger = get_logger()

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
MAX_RECIPIENTS = 50
_TRANSIENT_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
# What a mail backend answers when it did not take a message because of its content or size.
_REFUSED_STATUS_CODES = frozenset({400, 413})
# How long the abilities of a relay are remembered. One digest asks once, and a relay that was
# updated meanwhile is noticed.
RELAY_ANSWER_TTL_S = 300


class MailTransportError(Exception):
    """A mail submission failed (never embeds secret callback URLs).

    ``content_refused`` is set only when it is certain that nothing was sent. ``status_code`` is
    429 also when the backend of a relay was throttled, and ``retry_after`` the seconds it asked
    to wait.
    """

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        *,
        content_refused: bool = False,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.content_refused = content_refused
        self.retry_after = retry_after

    @property
    def transient(self) -> bool:
        """Whether one immediate retry has a realistic chance of succeeding."""
        return self.status_code in _TRANSIENT_STATUS_CODES


async def post_logic_app_request(
    client: httpx.AsyncClient,
    callback_url: str,
    message: dict[str, Any],
    token: Optional[str],
    caller_app: str = "azbrief",
) -> httpx.Response:
    """Use the same relay request contract for production mail and Admin diagnostics."""
    caller = str(message.get("callerApp") or caller_app)
    headers = {
        "Content-Type": "application/json",
        "x-azbrief-message-id": message["messageId"],
        "x-caller-app": caller,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {**message, "callerApp": caller}
    # 발신자를 생략해야 릴레이가 기본 주소를 사용합니다. JSON null은 스키마에서 거부합니다.
    if not (body.get("senderAddress") or "").strip():
        body.pop("senderAddress", None)
    return await client.post(callback_url, json=body, headers=headers)


def capability_request() -> dict[str, Any]:
    """A message without a subject, which every relay rejects; a current one names its abilities."""
    return {
        "messageId": uuid.uuid4().hex,
        "recipients": {"to": [{"address": "capability-check@azbrief.invalid"}]},
        "content": {"subject": "", "plainText": ""},
    }


def passes_on_images(response: httpx.Response) -> bool:
    """Whether the answer to :func:`capability_request` promises inline images."""
    body = _json_body(response)
    supported = body.get("supports")
    return (
        body.get("status") == "rejected"
        and isinstance(supported, list)
        and "inlineImages" in supported
    )


def _relay_error(response: httpx.Response) -> MailTransportError:
    """Read from the answer of a failed workflow what became of the message.

    With Outlook the message is a draft first. Without a draft nothing can have been sent,
    whatever the reason was.
    """
    answer = _json_body(response)

    def status(name: str) -> int:
        value = str(answer.get(name) or "")
        return int(value) if value.isdecimal() else 0

    backend = {status("graphStatusCode"), status("acsStatusCode")}
    throttled = 429 in backend | {status("connectorStatusCode")}
    reason = " because its mail backend is throttled" if throttled else ""
    refused = bool(backend & _REFUSED_STATUS_CODES) or status("draftStatusCode") >= 400
    return MailTransportError(
        f"Mail workflow returned HTTP {response.status_code}{reason}",
        status_code=429 if throttled else response.status_code,
        content_refused=refused and not throttled,
        retry_after=_retry_after(response),
    )


def _retry_after(response: httpx.Response) -> Optional[float]:
    value = response.headers.get("Retry-After", "").strip()
    return float(value) if value.isdecimal() else None


def _json_body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


class LogicAppMailTransport:
    """Submit mail to a shared Logic App Standard HTTP request trigger."""

    def __init__(
        self,
        callback_url: str,
        audience: Optional[str] = None,
        timeout_s: float = 60.0,
        caller_app: str = "azbrief",
        credential_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        raw = (callback_url or "").strip()
        if raw.casefold().startswith("@microsoft.keyvault("):
            raise ValueError(
                "MAIL_LOGIC_APP_URL is an unresolved Key Vault reference; grant Key Vault Secrets "
                "User to the managed identity and refresh the references"
            )
        parsed = urlparse(raw)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("The Logic App mail callback URL must be an HTTPS URL")
        self._callback_url = raw
        self._audience = (audience or "").strip().rstrip("/") or None
        self._timeout_s = timeout_s
        self._caller_app = (caller_app or "azbrief").strip() or "azbrief"
        self._credential_factory = credential_factory
        self._credential: Any = None
        self._images = SharedResult(self._ask_for_images, RELAY_ANSWER_TTL_S)

    async def carries_images(self) -> bool:
        """Whether the deployed workflow passes on inline images.

        A workflow of an older version drops them silently, and the reader would see broken
        pictures. A question that got no answer counts as no and is asked again.
        """
        try:
            return await self._images.get()
        except (httpx.HTTPError, MailTransportError) as exc:
            logger.warning("mail_workflow_not_asked", host=self.host, error_type=type(exc).__name__)
            return False

    async def _ask_for_images(self) -> bool:
        token = await self._bearer_token()
        async with httpx.AsyncClient(timeout=self._timeout_s) as client:
            response = await post_logic_app_request(
                client, self._callback_url, capability_request(), token, self._caller_app
            )
        if response.status_code == 429 or response.status_code >= 500:
            raise MailTransportError(f"Mail workflow returned HTTP {response.status_code}")
        carries = passes_on_images(response)
        if not carries:
            logger.warning(
                "mail_workflow_without_images", host=self.host, status_code=response.status_code
            )
        return carries

    @property
    def host(self) -> str:
        """Host name of the Logic App workflow, safe for structured logs."""
        return urlparse(self._callback_url).hostname or ""

    async def _bearer_token(self) -> Optional[str]:
        if not self._audience:
            return None
        if self._credential is None:
            if self._credential_factory is not None:
                self._credential = self._credential_factory()
            else:
                from src.config import get_azure_credential

                self._credential = get_azure_credential()
        try:
            token = await asyncio.to_thread(
                self._credential.get_token, f"{self._audience}/.default"
            )
        except Exception as exc:
            raise MailTransportError(
                f"Could not acquire a token for the mail workflow ({type(exc).__name__})"
            ) from None
        return str(token.token)

    async def send(self, message: dict[str, Any]) -> dict[str, Any]:
        """Submit one message to the shared Logic App workflow without leaking SAS URLs."""
        raw_to = (message.get("recipients") or {}).get("to") or []
        raw_cc = (message.get("recipients") or {}).get("cc") or []
        total_recipients = sum(
            1
            for entry in [*raw_to, *raw_cc]
            if isinstance(entry, dict) and str(entry.get("address", "")).strip()
        )
        if not (1 <= total_recipients <= MAX_RECIPIENTS):
            raise MailTransportError(
                f"Recipient count must be between 1 and {MAX_RECIPIENTS}",
                400,
            )
        content = message.get("content") or {}
        subject = str(content.get("subject") or "").strip()
        html_body = str(content.get("html") or "")
        plain_body = str(content.get("plainText") or "")
        if not subject or (not html_body.strip() and not plain_body.strip()):
            raise MailTransportError("Mail subject and body must be non-empty", 400)

        message_id = str(message.get("messageId") or uuid.uuid4().hex)
        token = await self._bearer_token()
        try:
            async with httpx.AsyncClient(timeout=self._timeout_s) as client:
                response = await post_logic_app_request(
                    client,
                    self._callback_url,
                    {**message, "messageId": message_id},
                    token,
                    self._caller_app,
                )
        except httpx.HTTPError as exc:
            # httpx exception text can embed the request URL containing the SAS signature.
            raise MailTransportError(
                f"Mail workflow request failed ({type(exc).__name__})"
            ) from None

        if response.status_code not in (200, 201, 202):
            raise _relay_error(response)
        logger.info(
            "mail_workflow_accepted",
            message_id=message_id,
            caller_app=message.get("callerApp") or self._caller_app,
            host=self.host,
            recipient_count=total_recipients,
        )
        return {"id": message_id}


class GraphMailTransport:
    """Send mail directly through Microsoft Graph ``sendMail`` using Managed Identity."""

    def __init__(
        self,
        sender_address: str,
        timeout_s: float = 30.0,
        credential_factory: Optional[Callable[[], Any]] = None,
        graph_base_url: str = GRAPH_BASE_URL,
    ) -> None:
        sender = (sender_address or "").strip()
        if not sender or "@" not in sender or any(ch.isspace() for ch in sender):
            raise ValueError("A valid sender_address is required for Microsoft Graph sendMail")
        self._sender = sender
        self._timeout_s = timeout_s
        self._credential_factory = credential_factory
        self._credential: Any = None
        self._send_url = f"{graph_base_url.rstrip('/')}/users/{quote(sender, safe='')}/sendMail"

    async def carries_images(self) -> bool:
        """Graph takes inline images with the message."""
        return True

    async def _bearer_token(self) -> str:
        if self._credential is None:
            if self._credential_factory is not None:
                self._credential = self._credential_factory()
            else:
                from src.config import get_azure_credential

                self._credential = get_azure_credential()
        try:
            token = await asyncio.to_thread(self._credential.get_token, GRAPH_SCOPE)
        except Exception as exc:
            raise MailTransportError(
                f"Could not acquire a Microsoft Graph token ({type(exc).__name__})"
            ) from None
        return str(token.token)

    def _build_graph_payload(self, message: dict[str, Any]) -> dict[str, Any]:
        sender = str(message.get("senderAddress") or self._sender).strip()
        if sender.casefold() != self._sender.casefold():
            raise MailTransportError("Sender address does not match configured sender", 400)

        raw_to = (message.get("recipients") or {}).get("to") or []
        raw_cc = (message.get("recipients") or {}).get("cc") or []
        to_recipients = [
            {"emailAddress": {"address": str(entry.get("address", "")).strip()}}
            for entry in raw_to
            if isinstance(entry, dict) and str(entry.get("address", "")).strip()
        ]
        cc_recipients = [
            {"emailAddress": {"address": str(entry.get("address", "")).strip()}}
            for entry in raw_cc
            if isinstance(entry, dict) and str(entry.get("address", "")).strip()
        ]
        total_recipients = len(to_recipients) + len(cc_recipients)
        if not to_recipients or total_recipients > MAX_RECIPIENTS:
            raise MailTransportError(
                f"Recipient count must be between 1 and {MAX_RECIPIENTS}",
                400,
            )

        content = message.get("content") or {}
        subject = str(content.get("subject") or "").strip()
        html_body = str(content.get("html") or "")
        plain_body = str(content.get("plainText") or "")
        if not subject or (not html_body.strip() and not plain_body.strip()):
            raise MailTransportError("Mail subject and body must be non-empty", 400)

        msg_obj: dict[str, Any] = {
            "subject": subject,
            "body": {
                "contentType": "HTML" if html_body.strip() else "Text",
                "content": html_body if html_body.strip() else plain_body,
            },
            "toRecipients": to_recipients,
        }
        if cc_recipients:
            msg_obj["ccRecipients"] = cc_recipients
        if message.get("attachments"):
            msg_obj["attachments"] = [
                {
                    "@odata.type": "#microsoft.graph.fileAttachment",
                    "name": item["name"],
                    "contentType": item["contentType"],
                    "contentBytes": item["contentInBase64"],
                    "contentId": item["contentId"],
                    "isInline": True,
                }
                for item in message["attachments"]
            ]

        return {
            "message": msg_obj,
            "saveToSentItems": False,
        }

    async def send(self, message: dict[str, Any]) -> dict[str, Any]:
        """Submit one message to Microsoft Graph ``sendMail``."""
        payload = self._build_graph_payload(message)
        message_id = uuid.uuid4().hex
        token = await self._bearer_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "client-request-id": message_id,
        }

        try:
            async with httpx.AsyncClient(timeout=self._timeout_s) as client:
                response = await client.post(self._send_url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise MailTransportError(
                f"Microsoft Graph sendMail request failed ({type(exc).__name__})"
            ) from None

        if response.status_code not in (200, 202):
            raise MailTransportError(
                f"Microsoft Graph sendMail returned HTTP {response.status_code}",
                status_code=response.status_code,
                content_refused=response.status_code in _REFUSED_STATUS_CODES,
                retry_after=_retry_after(response),
            )
        logger.info(
            "graph_mail_accepted",
            message_id=message_id,
            recipient_count=len(payload["message"]["toRecipients"]),
        )
        return {"id": message_id}
