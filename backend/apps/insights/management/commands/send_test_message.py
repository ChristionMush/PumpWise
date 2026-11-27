"""Send one test WhatsApp to check the Meta setup. Nothing is recorded against a business.

  python manage.py send_test_message --platform-admins            # every platform admin's phone
  python manage.py send_test_message --to 0771234567 --to +27...  # given numbers
  python manage.py send_test_message --platform-admins --ours     # our own template with a test line, not hello_world

Meta's `hello_world` template (on every account, en_US) needs no approval, so it proves the number id and token
first. --ours then proves the PumpWise template (WHATSAPP_TEMPLATE) is approved.
"""
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import Role, User
from apps.core.db import db_context
from apps.insights.messaging import MessageError, MetaWhatsAppProvider, whatsapp_number


class Command(BaseCommand):
    help = "Send a test WhatsApp through Meta's Cloud API."

    def add_arguments(self, parser):
        parser.add_argument("--to", action="append", default=[], help="A phone number (repeat for more)")
        parser.add_argument("--platform-admins", action="store_true", help="Send to every platform admin with a phone")
        parser.add_argument("--ours", action="store_true", help="Use WHATSAPP_TEMPLATE instead of Meta's hello_world")

    def handle(self, *args, **opts):
        numbers = list(opts["to"])
        if opts["platform_admins"]:
            with db_context(platform_admin=True):
                admins = list(User.objects.filter(role=Role.PLATFORM_ADMIN, is_active=True).exclude(phone__isnull=True).exclude(phone=""))
            if not admins:
                raise CommandError("No platform admin has a phone number. Use --to.")
            numbers += [u.phone for u in admins]
        if not numbers:
            raise CommandError("Give --to NUMBER or --platform-admins.")
        provider, failed, tried, seen = MetaWhatsAppProvider(), 0, 0, set()
        for number in numbers:
            try:
                digits = whatsapp_number(number)
                if digits in seen:  # 0771234567 and +263771234567 are one phone
                    continue
                seen.add(digits)
            except MessageError:
                pass  # the send below reports it
            tried += 1
            try:
                if opts["ours"]:
                    ref = provider.send(to=number, channel="whatsapp", body="Test message from PumpWise. WhatsApp is set up.")
                else:
                    ref = provider.send_template(to=number, name="hello_world", language="en_US")
                self.stdout.write(self.style.SUCCESS(f"sent to {number}: {ref}"))
            except MessageError as exc:
                failed += 1
                self.stdout.write(self.style.ERROR(f"failed for {number}: {exc}"))
        if failed:
            raise CommandError(f"{failed} of {tried} failed")
