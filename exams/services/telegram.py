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


def send_photo(chat_id, photo, caption=None, reply_markup=None):
    """Re-send a photo by its Telegram file_id (used to forward a receipt to the
    admin chat with Approve/Reject buttons)."""
    params = {"chat_id": chat_id, "photo": photo}
    if caption is not None:
        params["caption"] = caption
    if reply_markup is not None:
        params["reply_markup"] = reply_markup
    return _call("sendPhoto", **params)


def answer_callback_query(callback_query_id, text=""):
    return _call("answerCallbackQuery", callback_query_id=callback_query_id, text=text)


def edit_message_reply_markup(chat_id, message_id, reply_markup=None):
    params = {"chat_id": chat_id, "message_id": message_id}
    if reply_markup is not None:
        params["reply_markup"] = reply_markup
    return _call("editMessageReplyMarkup", **params)


def pro_instructions_text(amount, card):
    lines = ["💛 Upgrade to Pro"]
    if amount:
        lines.append(f"Amount: {amount}")
    if card:
        lines.append(f"Card: {card}")
    lines += ["", "Pay to the card above, then send a photo of your receipt here — we'll approve it and unlock Pro."]
    return "\n".join(lines)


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

    # An admin tapping Approve/Reject on a receipt.
    callback = update.get("callback_query")
    if callback:
        _handle_payment_callback(callback)
        return

    message = update.get("message") or {}
    frm = message.get("from") or {}
    tg_id = frm.get("id")
    chat_id = (message.get("chat") or {}).get("id")
    if tg_id is None or chat_id is None:
        return

    # A photo from a student who has a payment awaiting a receipt = their receipt.
    if message.get("photo"):
        _handle_payment_receipt(tg_id, chat_id, message["photo"])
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


# ---------------------------------------------------------------------------
# Manual, bot-confirmed payments (Pro upgrade). The student pays card-to-card
# and sends a receipt photo here; the admin chat gets it with Approve/Reject
# buttons; Approve grants Pro. No payment gateway. See exams/models.PaymentRequest.
# ---------------------------------------------------------------------------
def _handle_payment_receipt(tg_id, chat_id, photos):
    from django.conf import settings
    from ..models import PaymentRequest, Student

    student = Student.objects.filter(telegram_id=tg_id).first()
    pr = (
        student.payment_requests.filter(status=PaymentRequest.Status.AWAITING).order_by("-created_at").first()
        if student else None
    )
    if pr is None:
        send_message(chat_id, "Thanks! If you're paying for Pro, tap “Upgrade to Pro” on the website first, then send the receipt here.")
        return

    file_id = (photos[-1] or {}).get("file_id", "") if photos else ""  # last = largest size
    pr.receipt_file_id = file_id
    pr.status = PaymentRequest.Status.REVIEW
    pr.save(update_fields=["receipt_file_id", "status"])
    send_message(chat_id, "✅ Got your receipt — we're checking it now. You'll get a message the moment it's approved.")

    admin_chat = getattr(settings, "TELEGRAM_ADMIN_CHAT_ID", "")
    if not admin_chat:
        return
    caption = (
        f"💳 Pro payment — {student.full_name}\n"
        f"{student.contact or ''}\n"
        f"Amount: {pr.amount or '—'}"
    )
    keyboard = {"inline_keyboard": [[
        {"text": "✅ Approve", "callback_data": f"pay:ok:{pr.id}"},
        {"text": "✖️ Reject", "callback_data": f"pay:no:{pr.id}"},
    ]]}
    try:
        if file_id:
            send_photo(admin_chat, file_id, caption=caption, reply_markup=keyboard)
        else:
            send_message(admin_chat, caption, reply_markup=keyboard)
    except Exception:
        pass


def _handle_payment_callback(callback):
    from django.conf import settings
    from django.utils import timezone
    from ..models import PaymentRequest

    cq_id = callback.get("id")
    data = callback.get("data") or ""
    frm = callback.get("from") or {}
    msg = callback.get("message") or {}
    chat = msg.get("chat") or {}

    # Only the configured admin chat may decide.
    admin_chat = str(getattr(settings, "TELEGRAM_ADMIN_CHAT_ID", "") or "")
    if admin_chat and admin_chat not in (str(chat.get("id")), str(frm.get("id"))):
        answer_callback_query(cq_id, "Not allowed.")
        return

    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "pay":
        answer_callback_query(cq_id, "")
        return
    _, verdict, pid = parts
    pr = PaymentRequest.objects.filter(pk=pid).select_related("student").first()
    if pr is None:
        answer_callback_query(cq_id, "Not found.")
        return
    if pr.status in (PaymentRequest.Status.APPROVED, PaymentRequest.Status.REJECTED):
        answer_callback_query(cq_id, f"Already {pr.get_status_display().lower()}.")
        return

    student = pr.student
    if verdict == "ok":
        pr.status = PaymentRequest.Status.APPROVED
        pr.decided_at = timezone.now()
        pr.save(update_fields=["status", "decided_at"])
        if pr.purpose == PaymentRequest.Purpose.PRO and not student.is_pro:
            student.is_pro = True
            student.pro_since = timezone.now()
            student.save(update_fields=["is_pro", "pro_since"])
        answer_callback_query(cq_id, "Approved ✓")
        if student.telegram_id:
            base = (getattr(settings, "SITE_URL", "") or "").rstrip("/")
            link = f"\n{base}/my/" if base else ""
            send_message(student.telegram_id, f"🎉 You're Pro! Unlimited mocks and drills are unlocked.{link}")
    else:
        pr.status = PaymentRequest.Status.REJECTED
        pr.decided_at = timezone.now()
        pr.save(update_fields=["status", "decided_at"])
        answer_callback_query(cq_id, "Rejected")
        if student.telegram_id:
            send_message(student.telegram_id, "We couldn't confirm your payment yet. Please re-check and send the receipt again, or message us.")

    # Strip the buttons so it can't be actioned twice.
    try:
        edit_message_reply_markup(chat.get("id"), msg.get("message_id"), None)
    except Exception:
        pass
