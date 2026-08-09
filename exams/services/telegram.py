"""
Passwordless phone verification via the Telegram bot (@otpWunderkindLC_bot).

Flow: the website makes a TelegramAuth row with a random token and deep-links the
user to the bot with it. The bot receives `/start <token>`, then a one-tap
"Share my number" button hands us the user's Telegram-verified phone. We flip the
row to verified; the website polls the token and logs the person in.

No third-party SDK — the Bot API is plain HTTPS, called with stdlib urllib.
"""

import json
import urllib.request

from django.conf import settings

API = "https://api.telegram.org/bot{token}/{method}"

# A reply keyboard whose single button asks Telegram to share the user's own,
# already-verified phone number — no code to type.
CONTACT_KEYBOARD = {
    "keyboard": [[{"text": "📱 Share my number", "request_contact": True}]],
    "resize_keyboard": True,
    "one_time_keyboard": True,
}
REMOVE_KEYBOARD = {"remove_keyboard": True}


class TelegramError(Exception):
    pass


def _call(method, **params):
    token = getattr(settings, "TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise TelegramError("TELEGRAM_BOT_TOKEN is not set.")
    data = json.dumps(params).encode()
    req = urllib.request.Request(
        API.format(token=token, method=method),
        data=data, headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode())


def send_message(chat_id, text, reply_markup=None):
    params = {"chat_id": chat_id, "text": text}
    if reply_markup is not None:
        params["reply_markup"] = reply_markup
    return _call("sendMessage", **params)


def deep_link(token):
    username = getattr(settings, "TELEGRAM_BOT_USERNAME", "")
    return f"https://t.me/{username}?start={token}"


def notify_async(items):
    """Send (chat_id, text) messages in a background thread — used to tell
    students their results are out without blocking the admin request. Best
    effort; no DB access in the thread (the messages are pre-built)."""
    import threading

    if not items:
        return

    def _target():
        for chat_id, text in items:
            try:
                send_message(chat_id, text)
            except Exception:
                pass

    threading.Thread(target=_target, daemon=True).start()


def process_update(update):
    """Handle one Telegram update: the `/start <token>` that links a chat to a
    pending verification, and the shared contact that completes it. Safe to call
    from either the webhook or the long-polling command."""
    from ..models import TelegramAuth  # lazy: avoid import-order issues

    message = update.get("message") or {}
    frm = message.get("from") or {}
    tg_id = frm.get("id")
    chat_id = (message.get("chat") or {}).get("id")
    if tg_id is None or chat_id is None:
        return

    contact = message.get("contact")
    text = message.get("text") or ""

    if contact:
        # Only a user's OWN contact counts — Telegram sets user_id on it.
        if contact.get("user_id") != tg_id:
            send_message(chat_id, "Please use the button to share your own number.",
                         reply_markup=CONTACT_KEYBOARD)
            return
        auth = (
            TelegramAuth.objects.filter(telegram_id=tg_id, verified=False)
            .order_by("-created_at").first()
        )
        if auth is None:
            send_message(chat_id, "Open the website and tap “Continue with Telegram” first.",
                         reply_markup=REMOVE_KEYBOARD)
            return
        auth.phone = contact.get("phone_number") or ""
        auth.full_name = " ".join(
            p for p in [frm.get("first_name"), frm.get("last_name")] if p
        ) or auth.full_name
        auth.verified = True
        auth.save(update_fields=["phone", "full_name", "verified"])
        send_message(chat_id, "✓ Verified! Head back to the website — you're being logged in.",
                     reply_markup=REMOVE_KEYBOARD)
        return

    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        token = parts[1].strip() if len(parts) > 1 else ""
        auth = TelegramAuth.objects.filter(token=token, verified=False).first() if token else None
        if auth is None:
            send_message(chat_id, "This link has expired — go back to the website and start again.")
            return
        auth.telegram_id = tg_id
        auth.save(update_fields=["telegram_id"])
        send_message(chat_id, "Tap the button below to verify your phone number.",
                     reply_markup=CONTACT_KEYBOARD)
        return

    send_message(chat_id, "Open the website and tap “Continue with Telegram” to verify your number.")
