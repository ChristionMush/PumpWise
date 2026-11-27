"""
Outbound messages (daily summary, billing reminders, welcome invites) behind ONE interface.

The product needs SMS and/or WhatsApp, but the vendor is not chosen yet. Two providers ship:
 * ConsoleProvider    - logs the message (development, tests, demo).
 * HttpGatewayProvider - POSTs JSON {"to","channel","message"} to a gateway you configure
                          (MESSAGE_GATEWAY_URL / MESSAGE_GATEWAY_TOKEN). Any SMS/WhatsApp vendor, or a small
                          bridge service, can sit behind that URL.
 * MetaWhatsAppProvider - WhatsApp through Meta's Cloud API, as an approved template. Turned on for WhatsApp only
                          with WHATSAPP_PROVIDER, so SMS keeps using MESSAGE_PROVIDER.
A vendor-specific provider later is one more subclass and a settings change.
"""
import json
import logging
import urllib.error
import urllib.request
from abc import ABC, abstractmethod

from django.conf import settings
from django.utils.module_loading import import_string

from .models import OutboundMessage

log = logging.getLogger(__name__)


class MessageError(Exception):
    pass


class MessageProvider(ABC):
    @abstractmethod
    def send(self, *, to: str, channel: str, body: str) -> str:
        """Send one message; return a provider reference. Raise MessageError on failure."""


class ConsoleProvider(MessageProvider):
    sent: list = []  # inspected by tests

    def send(self, *, to, channel, body):
        log.info("[%s -> %s] %s", channel, to, body)
        ConsoleProvider.sent.append({"to": to, "channel": channel, "body": body})
        return "console"


class HttpGatewayProvider(MessageProvider):
    def send(self, *, to, channel, body):
        if not settings.MESSAGE_GATEWAY_URL:
            raise MessageError("MESSAGE_GATEWAY_URL is not set")
        req = urllib.request.Request(
            settings.MESSAGE_GATEWAY_URL,
            data=json.dumps({"to": to, "channel": channel, "message": body}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {settings.MESSAGE_GATEWAY_TOKEN}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - URL comes from our own settings
                return f"http-{resp.status}"
        except Exception as exc:  # noqa: BLE001
            raise MessageError(str(exc)[:200])


class MetaWhatsAppProvider(MessageProvider):
    """WhatsApp through Meta's Cloud API (WHATSAPP_PHONE_NUMBER_ID / WHATSAPP_ACCESS_TOKEN).

    WhatsApp only lets a business start a conversation with a template Meta has approved, so every message goes out
    as WHATSAPP_TEMPLATE with the text as its one body variable. Meta refuses newlines inside a variable, so lines are
    joined with " · "."""

    MAX_PARAM = 1024  # Meta's limit for one template variable

    def send(self, *, to, channel, body):
        if channel != "whatsapp":
            raise MessageError(f"WhatsApp provider cannot send {channel}")
        text = " · ".join(line.strip() for line in body.splitlines() if line.strip())
        if len(text) > self.MAX_PARAM:
            text = text[: self.MAX_PARAM - 1] + "…"
        return self.send_template(to=to, name=settings.WHATSAPP_TEMPLATE, language=settings.WHATSAPP_TEMPLATE_LANGUAGE, params=[text])

    def send_template(self, *, to, name, language, params=()):
        if not settings.WHATSAPP_PHONE_NUMBER_ID or not settings.WHATSAPP_ACCESS_TOKEN:
            raise MessageError("WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_ACCESS_TOKEN must be set")
        number = whatsapp_number(to)
        template = {"name": name, "language": {"code": language}}
        if params:
            template["components"] = [{"type": "body", "parameters": [{"type": "text", "text": p} for p in params]}]
        url = f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
        req = urllib.request.Request(
            url,
            data=json.dumps({"messaging_product": "whatsapp", "to": number, "type": "template", "template": template}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - fixed Meta host
                data = json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            raise MessageError(meta_error(exc))
        except Exception as exc:  # noqa: BLE001
            raise MessageError(str(exc)[:200])
        messages = data.get("messages") or [{}]
        return messages[0].get("id") or "whatsapp"


def whatsapp_number(to):
    """Meta wants the full international number as digits only: '0771234567' -> '263771234567'."""
    from apps.accounts.utils import normalize_phone

    number = normalize_phone(to)
    if not number:
        raise MessageError(f"Not a phone number: {to}")
    return number.lstrip("+")


def meta_error(exc):
    """Meta's own explanation (e.g. 'Template name does not exist') instead of a bare 'HTTP 400'."""
    try:
        err = json.loads(exc.read()).get("error", {})
        text = err.get("error_data", {}).get("details") or err.get("message") or str(exc)
        return f"{err.get('code', exc.code)}: {text}"[:200]
    except Exception:  # noqa: BLE001
        return f"HTTP {exc.code}"


def get_provider(channel=None) -> MessageProvider:
    """WhatsApp can have its own provider (WHATSAPP_PROVIDER); everything else uses MESSAGE_PROVIDER."""
    if channel == "whatsapp" and settings.WHATSAPP_PROVIDER:
        return import_string(settings.WHATSAPP_PROVIDER)()
    return import_string(settings.MESSAGE_PROVIDER)()


def is_demo_tenant(tenant_id):
    from apps.tenants.models import Tenant

    return bool(tenant_id) and Tenant.objects.filter(pk=tenant_id, is_demo=True).exists()


def send_message(*, tenant_id, channel, to, kind, body):
    """Send and record. Never raises: a failed SMS must not break the job that wanted to send it (rule 10).
    Demo and trial businesses never send real messages: the message is recorded as skipped."""
    if is_demo_tenant(tenant_id):
        return OutboundMessage.objects.create(tenant_id=tenant_id, channel=channel or "none", to=to or "", kind=kind, body=body, status="skipped", detail="demo business: not sent")
    if channel == "none" or not to:
        return OutboundMessage.objects.create(tenant_id=tenant_id, channel=channel or "none", to=to or "", kind=kind, body=body, status="skipped", detail="no channel or phone")
    try:
        ref = get_provider(channel).send(to=to, channel=channel, body=body)
        return OutboundMessage.objects.create(tenant_id=tenant_id, channel=channel, to=to, kind=kind, body=body, status="sent", detail=ref)
    except Exception as exc:  # noqa: BLE001
        log.warning("message to %s failed: %s", to, exc)
        return OutboundMessage.objects.create(tenant_id=tenant_id, channel=channel, to=to, kind=kind, body=body, status="failed", detail=str(exc)[:300])
