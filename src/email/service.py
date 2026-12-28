"""Delivery of rendered digests through the configured mail transport."""

from __future__ import annotations

import asyncio
from typing import Any, Optional, Sequence

from structlog import get_logger

from src.config import Settings, get_settings
from src.email.digest import DigestItem, build_digest
from src.email.transport import GraphMailTransport, LogicAppMailTransport, MailTransportError
from src.error_logging import redact_text

logger = get_logger()

RETRY_DELAY_S = 2


class EmailService:
    """Sends digests through the Logic App relay or Microsoft Graph, or prints them."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self._transport: Optional[GraphMailTransport | LogicAppMailTransport] = None
        # Free of secrets and recipients; run diagnostics show it for an undelivered digest.
        self.last_delivery_error: Optional[dict[str, Any]] = None

    @property
    def _configured(self) -> bool:
        return bool(
            self.settings.mail_enabled
            and (
                (self.settings.email_sender_address or "").strip()
                or (self.settings.mail_logic_app_url or "").strip()
            )
        )

    def _mail_transport(self) -> GraphMailTransport | LogicAppMailTransport:
        if self._transport is None:
            relay = (self.settings.mail_logic_app_url or "").strip()
            try:
                self._transport = (
                    LogicAppMailTransport(
                        callback_url=relay,
                        audience=self.settings.mail_logic_app_audience,
                        timeout_s=self.settings.mail_timeout_s,
                    )
                    if relay
                    else GraphMailTransport(
                        self.settings.email_sender_address or "",
                        timeout_s=self.settings.mail_timeout_s,
                    )
                )
            except ValueError as exc:
                raise MailTransportError(str(exc)) from None
        return self._transport

    async def send_digest(
        self,
        items: Sequence[DigestItem],
        *,
        date_range: str = "",
        recipient: str = "",
        language: str = "",
    ) -> bool:
        """Render and deliver one digest.

        Args:
            items: Updates of the period, already adapted to the recipient.
            date_range: Period shown to the reader.
            recipient: Address; the configured default recipient when empty.
            language: Label language; the report language when empty.

        Returns:
            True when the transport accepted the message, or when no mail is configured and the
            digest was printed instead. ``last_delivery_error`` explains a False.
        """
        self.last_delivery_error = None
        if not items:
            self._remember("NoItems", "The digest had no items to send")
            return False
        message = build_digest(
            items, date_range=date_range, language=language or self.settings.report_language
        )
        address = recipient or (self.settings.email_recipient_address or "").strip()
        if not self._configured or not address:
            print(f"\n{'=' * 80}\n{message.subject}\n{'=' * 80}\n{message.text}\n")
            return True

        payload = {
            "senderAddress": self.settings.email_sender_address,
            "recipients": {"to": [{"address": address}]},
            "content": {
                "subject": message.subject,
                "html": message.html,
                "plainText": message.text,
            },
        }
        for attempt in (1, 2):
            try:
                result = await self._mail_transport().send(payload)
            except Exception as exc:
                # 접수되지 않은 것이 확실한 응답만 다시 보낸다. 그 밖의 오류는 중복 발송 위험이 있다.
                refused = getattr(exc, "status_code", None) in (429, 503)
                self._remember(
                    type(exc).__name__,
                    (
                        redact_text(str(exc))[:300]
                        if isinstance(exc, MailTransportError)
                        else f"Unexpected {type(exc).__name__} while sending mail"
                    ),
                    getattr(exc, "status_code", None),
                )
                logger.error(
                    "digest_send_failed",
                    date_range=date_range,
                    attempt=attempt,
                    will_retry=refused and attempt == 1,
                    **(self.last_delivery_error or {}),
                )
                if not refused or attempt == 2:
                    return False
                await asyncio.sleep(RETRY_DELAY_S)
                continue
            self.last_delivery_error = None
            logger.info(
                "digest_sent",
                date_range=date_range,
                updates=len(items),
                html_bytes=len(message.html.encode("utf-8")),
                message_id=result.get("id"),
            )
            return True
        return False

    def _remember(self, error_type: str, message: str, status_code: Optional[int] = None) -> None:
        self.last_delivery_error = {
            "error_type": error_type,
            "message": message,
            "status_code": status_code,
        }
