"""WhatsApp through Meta's Cloud API: the request sent to Meta, errors explained, routing by channel, the test command."""
import io
import json
import urllib.error

import pytest
from django.core.management import CommandError, call_command

from apps.core.db import db_context
from apps.insights import messaging
from apps.insights.messaging import ConsoleProvider, MessageError, MetaWhatsAppProvider, send_message
from apps.insights.models import OutboundMessage

from .helpers import make_platform_admin, make_tenant

META = "apps.insights.messaging.MetaWhatsAppProvider"


class FakeMeta:
    """Stands in for urllib.request.urlopen and keeps every request Meta would have received."""

    def __init__(self, error=None):
        self.requests, self.error = [], error

    def __call__(self, req, timeout=None):
        self.requests.append({"url": req.full_url, "auth": req.headers["Authorization"], "body": json.loads(req.data)})
        if self.error:
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(json.dumps(self.error).encode()))
        n = len(self.requests)
        return io.BytesIO(json.dumps({"messages": [{"id": f"wamid.{n}"}]}).encode())


@pytest.fixture
def meta(settings, monkeypatch):
    settings.WHATSAPP_PHONE_NUMBER_ID = "1234567890"
    settings.WHATSAPP_ACCESS_TOKEN = "token-abc"
    settings.WHATSAPP_API_VERSION = "v23.0"
    settings.WHATSAPP_TEMPLATE = "pumpwise_update"
    settings.WHATSAPP_TEMPLATE_LANGUAGE = "en"
    fake = FakeMeta()
    monkeypatch.setattr(messaging.urllib.request, "urlopen", fake)
    return fake


def test_a_message_goes_to_meta_as_the_approved_template_with_one_line_of_text(meta):
    ref = MetaWhatsAppProvider().send(to="077 123 4567", channel="whatsapp", body="Acme: 27 Nov\nMain: 1,200 L USD 1,800.00\n\nTown: 800 L")
    assert ref == "wamid.1"
    req = meta.requests[0]
    assert req["url"] == "https://graph.facebook.com/v23.0/1234567890/messages"
    assert req["auth"] == "Bearer token-abc"
    assert req["body"]["to"] == "263771234567"  # local number made international, digits only
    assert req["body"]["template"]["name"] == "pumpwise_update"
    assert req["body"]["template"]["language"] == {"code": "en"}
    text = req["body"]["template"]["components"][0]["parameters"][0]["text"]
    assert text == "Acme: 27 Nov · Main: 1,200 L USD 1,800.00 · Town: 800 L"  # Meta refuses newlines in a variable


def test_a_long_message_is_cut_to_metas_limit(meta):
    MetaWhatsAppProvider().send(to="+263771234567", channel="whatsapp", body="x" * 3000)
    text = meta.requests[0]["body"]["template"]["components"][0]["parameters"][0]["text"]
    assert len(text) == 1024 and text.endswith("…")


def test_metas_own_reason_is_kept_when_it_refuses(settings, monkeypatch, meta):
    monkeypatch.setattr(messaging.urllib.request, "urlopen", FakeMeta(error={"error": {"code": 132001, "message": "Template name does not exist in the translation"}}))
    with pytest.raises(MessageError, match="132001: Template name does not exist"):
        MetaWhatsAppProvider().send(to="+263771234567", channel="whatsapp", body="hi")


def test_missing_settings_and_bad_numbers_are_refused_before_calling_meta(settings, meta):
    with pytest.raises(MessageError, match="Not a phone number"):
        MetaWhatsAppProvider().send(to="call me", channel="whatsapp", body="hi")
    with pytest.raises(MessageError, match="cannot send sms"):
        MetaWhatsAppProvider().send(to="+263771234567", channel="sms", body="hi")
    settings.WHATSAPP_ACCESS_TOKEN = ""
    with pytest.raises(MessageError, match="must be set"):
        MetaWhatsAppProvider().send(to="+263771234567", channel="whatsapp", body="hi")
    assert meta.requests == []


def test_only_whatsapp_uses_meta_and_sms_stays_where_it_was(settings, meta):
    settings.MESSAGE_PROVIDER = "apps.insights.messaging.ConsoleProvider"
    settings.WHATSAPP_PROVIDER = META
    tenant = make_tenant("Wa Fuel")
    ConsoleProvider.sent.clear()
    with db_context(tenant_id=tenant.id):
        wa = send_message(tenant_id=tenant.id, channel="whatsapp", to="0771234567", kind="daily_summary", body="hi")
        sms = send_message(tenant_id=tenant.id, channel="sms", to="0771234568", kind="daily_summary", body="hi")
        assert (wa.status, wa.detail) == ("sent", "wamid.1")
        assert sms.status == "sent" and sms.detail == "console"
        assert OutboundMessage.objects.count() == 2
    assert len(meta.requests) == 1 and len(ConsoleProvider.sent) == 1


def test_without_whatsapp_provider_whatsapp_keeps_using_the_old_provider(settings, meta):
    settings.MESSAGE_PROVIDER = "apps.insights.messaging.ConsoleProvider"
    settings.WHATSAPP_PROVIDER = ""
    tenant = make_tenant("Old Fuel")
    with db_context(tenant_id=tenant.id):
        assert send_message(tenant_id=tenant.id, channel="whatsapp", to="0771234567", kind="daily_summary", body="hi").detail == "console"
    assert meta.requests == []


def test_a_failed_whatsapp_is_recorded_not_raised(settings, monkeypatch, meta):
    settings.WHATSAPP_PROVIDER = META
    monkeypatch.setattr(messaging.urllib.request, "urlopen", FakeMeta(error={"error": {"code": 131030, "message": "Recipient not in allowed list"}}))
    tenant = make_tenant("Fail Fuel")
    with db_context(tenant_id=tenant.id):
        msg = send_message(tenant_id=tenant.id, channel="whatsapp", to="0771234567", kind="daily_summary", body="hi")
    assert msg.status == "failed" and "131030" in msg.detail


def test_the_test_command_sends_hello_world_to_each_platform_admin_once(meta):
    make_platform_admin(phone="+263771111111")
    make_platform_admin(phone="+263772222222")
    make_platform_admin(email="no-phone@example.com")
    out = io.StringIO()
    call_command("send_test_message", "--platform-admins", "--to", "0771111111", stdout=out)
    assert sorted(r["body"]["to"] for r in meta.requests) == ["263771111111", "263772222222"]
    assert all(r["body"]["template"] == {"name": "hello_world", "language": {"code": "en_US"}} for r in meta.requests)
    assert out.getvalue().count("sent to") == 2


def test_the_test_command_can_try_our_template_and_reports_failures(monkeypatch, meta):
    out = io.StringIO()
    call_command("send_test_message", "--to", "+263771234567", "--ours", stdout=out)
    assert meta.requests[0]["body"]["template"]["name"] == "pumpwise_update"
    monkeypatch.setattr(messaging.urllib.request, "urlopen", FakeMeta(error={"error": {"code": 131030, "message": "Recipient not in allowed list"}}))
    with pytest.raises(CommandError, match="1 of 1 failed"):
        call_command("send_test_message", "--to", "+263771234567", stdout=io.StringIO())
    with pytest.raises(CommandError, match="Give --to"):
        call_command("send_test_message", stdout=io.StringIO())
