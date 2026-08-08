"""
Long-poll the Telegram bot and process phone-verification updates.

Use this in development (no public URL needed — it only makes outbound calls),
or as a background worker in production instead of a webhook. Don't run it while
a webhook is set: getUpdates and webhooks are mutually exclusive.

    python manage.py run_telegram_bot
"""

import time

from django.core.management.base import BaseCommand

from exams.services import telegram as tg


class Command(BaseCommand):
    help = "Long-poll the Telegram bot and process verification updates."

    def handle(self, *args, **options):
        offset = None
        self.stdout.write(self.style.SUCCESS("Polling Telegram — Ctrl-C to stop."))
        while True:
            try:
                params = {"timeout": 30}
                if offset is not None:
                    params["offset"] = offset
                resp = tg._call("getUpdates", **params)
                for update in resp.get("result", []):
                    offset = update["update_id"] + 1
                    try:
                        tg.process_update(update)
                    except Exception as exc:  # one bad update shouldn't kill the loop
                        self.stderr.write(f"update error: {exc}")
            except KeyboardInterrupt:
                self.stdout.write("\nStopped.")
                break
            except Exception as exc:
                self.stderr.write(f"poll error: {exc}")
                time.sleep(3)
