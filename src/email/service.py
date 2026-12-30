"""Delivery of rendered digests through the configured mail transport."""

from __future__ import annotations

import asyncio
import base64
import time
from functools import partial
from typing import Any, Optional, Sequence

from structlog import get_logger

from src.config import Settings, get_settings
from src.email.digest import DigestItem, DigestMessage, build_digest
from src.email.transport import GraphMailTransport, LogicAppMailTransport, MailTransportError
from src.error_logging import redact_text

logger = get_logger()

# Microsoft Graph takes four requests at a time for one mailbox and 150 MB within five minutes.
# Digests with many pictures reach that after some fifty recipients, and the others have to wait.
PARALLEL_MAILS = 4
# Delays before the next attempts. Only these answers prove that nothing was sent; after any other
# error the message may have left, and the reader would get it twice.
RETRY_DELAYS_S: dict[int, tuple[float, ...]] = {429: (30, 60, 120, 240), 503: (2,)}
LONGEST_DELAY_S = 600.0
PATIENCE_S = 3600.0


class EmailService:
    """Sends digests through the Logic App relay or Microsoft Graph, or prints them."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self._transport: Optional[GraphMailTransport | LogicAppMailTransport] = None
        self._slots = asyncio.Semaphore(PARALLEL_MAILS)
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
        render = partial(
            build_digest,
            items,
            date_range=date_range,
            language=language or self.settings.report_language,
        )
        address = recipient or (self.settings.email_recipient_address or "").strip()
        if not self._configured or not address:
            message = render(with_pictures=False)
            print(f"\n{'=' * 80}\n{message.subject}\n{'=' * 80}\n{message.text}\n")
            return True

        started = time.monotonic()
        async with self._slots:
            # Drawing takes a moment, and the server answers requests meanwhile.
            message = await asyncio.to_thread(
                render, with_pictures=_has_scenes(items) and await self._carries_images()
            )
            attempt = 1
            while True:
                try:
                    result = await self._mail_transport().send(self._payload(message, address))
                    break
                except Exception as exc:
                    if message.images and getattr(exc, "content_refused", False):
                        logger.warning(
                            "digest_pictures_refused",
                            images=len(message.images),
                            status_code=getattr(exc, "status_code", None),
                        )
                        message = render(with_pictures=False)
                        continue
                    delay = _delay_before_retry(exc, attempt)
                    if delay is not None and time.monotonic() - started + delay > PATIENCE_S:
                        delay = None
                    self._remember(
                        type(exc).__name__,
                        (
                            redact_text(str(exc))[:300]
                            if isinstance(exc, MailTransportError)
                            else f"Unexpected {type(exc).__name__} while sending mail"
                        ),
                        getattr(exc, "status_code", None),
                    )
                    log = logger.error if delay is None else logger.warning
                    log(
                        "digest_send_failed",
                        date_range=date_range,
                        attempt=attempt,
                        retry_in_s=delay,
                        **(self.last_delivery_error or {}),
                    )
                    if delay is None:
                        return False
                    # The slot stays taken: the mailbox would refuse the other messages as well.
                    await asyncio.sleep(delay)
                    attempt += 1
        self.last_delivery_error = None
        logger.info(
            "digest_sent",
            date_range=date_range,
            updates=len(items),
            html_bytes=len(message.html.encode("utf-8")),
            images=len(message.images),
            image_bytes=sum(len(image.content) for image in message.images),
            message_id=result.get("id"),
        )
        return True

    async def _carries_images(self) -> bool:
        try:
            return await self._mail_transport().carries_images()
        except MailTransportError:
            return False  # the cause is reported when the message is sent

    def _payload(self, message: DigestMessage, address: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "senderAddress": self.settings.email_sender_address,
            "recipients": {"to": [{"address": address}]},
            "content": {
                "subject": message.subject,
                "html": message.html,
                "plainText": message.text,
            },
        }
        if message.images:
            payload["attachments"] = [
                {
                    "name": image.name,
                    "contentType": "image/png",
                    "contentInBase64": base64.b64encode(image.content).decode("ascii"),
                    "contentId": image.content_id,
                }
                for image in message.images
            ]
        return payload

    def _remember(self, error_type: str, message: str, status_code: Optional[int] = None) -> None:
        self.last_delivery_error = {
            "error_type": error_type,
            "message": message,
            "status_code": status_code,
        }


def _has_scenes(items: Sequence[DigestItem]) -> bool:
    return any(figure.scene for item in items if item.report for figure in item.report.figures)


def _delay_before_retry(error: Exception, attempt: int) -> Optional[float]:
    """Seconds until the message may be sent again, or None when it must not be."""
    delays = RETRY_DELAYS_S.get(getattr(error, "status_code", None) or 0, ())
    if attempt > len(delays):
        return None
    return min(getattr(error, "retry_after", None) or delays[attempt - 1], LONGEST_DELAY_S)
