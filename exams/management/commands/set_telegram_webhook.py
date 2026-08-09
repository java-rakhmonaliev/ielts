"""
Register (or clear) the Telegram webhook so the bot's updates hit this server.

    python manage.py set_telegram_webhook          # register at SITE_URL
    python manage.py set_telegram_webhook --delete  # clear it (e.g. to poll locally)

Needs SITE_URL and TELEGRAM_WEBHOOK_SECRET set. The secret goes both in the URL
path and the X-Telegram-Bot-Api-Secret-Token header so the endpoint can verify.
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from exams.services import telegram as tg


class Command(BaseCommand):
    help = "Register or delete the Telegram webhook."

    def add_arguments(self, parser):
        parser.add_argument("--delete", action="store_true", help="Remove the webhook.")

    def handle(self, *args, **options):
        if options["delete"]:
            self.stdout.write(str(tg._call("deleteWebhook")))
            return

        base = (getattr(settings, "SITE_URL", "") or "").rstrip("/")
        secret = getattr(settings, "TELEGRAM_WEBHOOK_SECRET", "")
        if not base:
            raise CommandError("SITE_URL is not set — the webhook needs a public HTTPS URL.")
        if not secret:
            raise CommandError("TELEGRAM_WEBHOOK_SECRET is not set.")

        url = f"{base}/account/telegram/webhook/{secret}/"
        resp = tg._call(
            # callback_query is required — without it Telegram never delivers the
            # Approve/Reject button taps and they spin forever.
            "setWebhook", url=url, secret_token=secret,
            allowed_updates=["message", "callback_query"],
        )
        self.stdout.write(self.style.SUCCESS(f"setWebhook -> {resp}"))
