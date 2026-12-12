"""
Django settings for the IELTS Listening Test Generator.
"""

import sys
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

# True while running the test suite — used to keep expensive/automatic
# side-effects (e.g. auto AI extraction on upload) off during tests.
TESTING = "test" in sys.argv

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
)
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env("DJANGO_DEBUG")
railway_domain = env("RAILWAY_PUBLIC_DOMAIN", default="")
_allowed_defaults = [
    "localhost",
    "127.0.0.1",
    ".railway.app",
    ".up.railway.app",
    "wunderkindlc.uz",
    ".wunderkindlc.uz",
]
if railway_domain:
    _allowed_defaults.append(railway_domain)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=_allowed_defaults)


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "listening",
    "reading",
    "exams",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Serves collected static files in production (harmless in dev).
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "exams.context_processors.exam_mode",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# Database

DATABASES = {
    "default": env.db(
        "DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}"
    )
}
# Reuse Postgres connections across requests so 30+ concurrent students polling
# the lobby don't open/close dozens of fresh DB handshakes per second.
if DATABASES["default"].get("ENGINE") != "django.db.backends.sqlite3":
    DATABASES["default"]["CONN_MAX_AGE"] = env.int("CONN_MAX_AGE", default=60)
    DATABASES["default"]["CONN_HEALTH_CHECKS"] = True


# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Student portal auth: where @login_required sends anonymous visitors, and where
# login lands them by default.
LOGIN_URL = "exams:login"
LOGIN_REDIRECT_URL = "exams:dashboard"
LOGOUT_REDIRECT_URL = "exams:login"

# Pricing (env so it changes without a deploy). Pro unlocks unlimited *practice*;
# each online *mock* is bought on its own (the first mock is free).
PRO_PRICE = env("PRO_PRICE", default="100 000 UZS")
MOCK_PRICE = env("MOCK_PRICE", default="30 000 UZS")          # full mock (L+R+W)
MINI_MOCK_PRICE = env("MINI_MOCK_PRICE", default="15 000 UZS")  # mini mock (L+R)
SPEAKING_PRICE = env("SPEAKING_PRICE", default="15 000 UZS")    # Speaking add-on
# Where the "Upgrade to Pro" button sends a student (e.g. your Telegram admin
# link, https://t.me/yourusername). Blank hides the link and just shows how.
PRO_UPGRADE_URL = env("PRO_UPGRADE_URL", default="")

# CD Offline (supervised exam at the centre): students book a venue + time from
# the portal (see OfflineExam). Optionally notify a Telegram admin chat on each
# booking — set to your admin/group chat id; blank disables the admin ping.
# The admin chat is also where Pro payment receipts land with Approve/Reject.
TELEGRAM_ADMIN_CHAT_ID = env("TELEGRAM_ADMIN_CHAT_ID", default="")

# Card students pay to for the manual, bot-confirmed Pro upgrade (Uzcard/Humo).
# Shown in the bot's payment instructions; blank omits it.
PAYMENT_CARD = env("PAYMENT_CARD", default="")

# Telegram bot used for passwordless phone verification (see exams/services/
# telegram.py). Token is secret — set in .env / the server env, never committed.
TELEGRAM_BOT_TOKEN = env("TELEGRAM_BOT_TOKEN", default="")
TELEGRAM_BOT_USERNAME = env("TELEGRAM_BOT_USERNAME", default="")
# Shared secret Telegram echoes back in the X-Telegram-Bot-Api-Secret-Token
# header, so the webhook can reject forged calls.
TELEGRAM_WEBHOOK_SECRET = env("TELEGRAM_WEBHOOK_SECRET", default="")

# When a Listening/Reading test is uploaded, extract + generate automatically
# (no manual admin action). Off during tests so uploads don't hit the real AI.
AUTO_EXTRACT_ON_UPLOAD = env.bool("AUTO_EXTRACT_ON_UPLOAD", default=not TESTING)


# Internationalization

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Tashkent"
USE_I18N = True
USE_TZ = True


# Static & media files

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# ---------------------------------------------------------------------------
# File storage — local disk in dev, S3 in production, one env flag apart.
#
# USE_S3=False (default): audio/PDF/generated-HTML uploads go to MEDIA_ROOT
# on local disk, served at MEDIA_URL — nothing to configure.
#
# USE_S3=True: the same FileFields write to the S3 bucket named by
# AWS_STORAGE_BUCKET_NAME instead, via django-storages. No code or model
# changes needed to switch — same pattern as AI_PROVIDER above.
# ---------------------------------------------------------------------------
USE_S3 = env.bool("USE_S3", default=False)

# Absolute base URL (e.g. https://wunderkindlc.uz) used to make embedded
# media links (listening audio) absolute in generated test files, so they still
# play when a test is downloaded or distributed rather than opened on this
# server. When a request is available (admin "Generate", the exam flow) the
# request host is used instead. In production, set this to your public domain —
# or enable USE_S3 so audio URLs are already absolute (https://bucket/...).
SITE_URL = env(
    "SITE_URL",
    default=f"https://{railway_domain}" if railway_domain else "",
)

if USE_S3:
    INSTALLED_APPS.append("storages")
    _s3_bucket = env("AWS_STORAGE_BUCKET_NAME")
    _s3_endpoint = (env("AWS_S3_ENDPOINT_URL", default="") or "").strip().rstrip("/")
    # Guard against pasting the bucket path at the end of the R2 endpoint URL.
    if _s3_endpoint and _s3_endpoint.endswith(f"/{_s3_bucket}"):
        _s3_endpoint = _s3_endpoint[: -(len(_s3_bucket) + 1)]
    _s3_endpoint = _s3_endpoint or None
    # Guard against pasting https:// or trailing slashes into custom_domain.
    _s3_custom_domain = (env("AWS_S3_CUSTOM_DOMAIN", default="") or "").strip()
    for _prefix in ("https://", "http://"):
        if _s3_custom_domain.lower().startswith(_prefix):
            _s3_custom_domain = _s3_custom_domain[len(_prefix):]
    _s3_custom_domain = _s3_custom_domain.strip("/") or None
    _s3_options = {
        "bucket_name": _s3_bucket,
        "region_name": env("AWS_S3_REGION_NAME", default="auto" if _s3_endpoint else "") or None,
        # Empty -> None so boto3 falls back to the EC2 instance role
        # (no static AWS keys needed on the box).
        "access_key": env("AWS_ACCESS_KEY_ID", default="") or None,
        "secret_key": env("AWS_SECRET_ACCESS_KEY", default="") or None,
        "endpoint_url": _s3_endpoint,
        "custom_domain": _s3_custom_domain,
        "default_acl": env("AWS_DEFAULT_ACL", default="") or None,
        "file_overwrite": False,
        "querystring_auth": False,
        "signature_version": "s3v4",
        "object_parameters": {
            "CacheControl": "public, max-age=86400",
        },
    }
    if _s3_endpoint:
        # Cloudflare R2 compatibility with boto3 >= 1.36: disable default
        # CRC32 checksum headers that R2 rejects on PutObject.
        from botocore.config import Config as BotoConfig

        _s3_options["client_config"] = BotoConfig(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        )
    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": _s3_options,
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
else:
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }

# Static file storage backend. Dev/tests use Django's default (plain, no
# manifest — keeps {% static %} working without a collectstatic run). Production
# sets STATICFILES_STORAGE=whitenoise.storage.CompressedManifestStaticFilesStorage.
STORAGES["staticfiles"]["BACKEND"] = env(
    "STATICFILES_STORAGE", default="django.contrib.staticfiles.storage.StaticFilesStorage"
)

# ---------------------------------------------------------------------------
# Production hardening. Every flag defaults to the safe/dev value, so the test
# suite (which runs with DEBUG=False) and local dev are unaffected; the server's
# .env turns them on. Behind a reverse proxy (Caddy) that terminates TLS.
# ---------------------------------------------------------------------------
_csrf_defaults = [
    "https://*.railway.app",
    "https://*.up.railway.app",
    "https://wunderkindlc.uz",
    "https://*.wunderkindlc.uz",
]
if railway_domain:
    _csrf_defaults.append(f"https://{railway_domain}")
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=_csrf_defaults)
SESSION_COOKIE_SECURE = env.bool("DJANGO_SECURE_COOKIES", default=False)
CSRF_COOKIE_SECURE = env.bool("DJANGO_SECURE_COOKIES", default=False)
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=False)
# HSTS stays off with a self-signed cert; enable only behind a real domain cert.
SECURE_HSTS_SECONDS = env.int("DJANGO_HSTS_SECONDS", default=0)
if not DEBUG:
    # Trust the proxy's X-Forwarded-Proto so request.is_secure() is correct.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# ---------------------------------------------------------------------------
# AI extraction provider
#
# AI_PROVIDER picks which backend `listening.services.extraction` uses to turn
# an uploaded PDF into the test JSON. Both are implemented; only one needs a
# real API key at a time. Switch providers by changing AI_PROVIDER in .env —
# no code changes needed.
# ---------------------------------------------------------------------------
AI_PROVIDER = env("AI_PROVIDER", default="gemini")

GEMINI_API_KEY = env("GEMINI_API_KEY", default="")
GEMINI_MODEL = env("GEMINI_MODEL", default="gemini-3.5-flash")
# Fallback chain for the structured writing examiner — tries each in order (a
# retired model 404s, a spent free-tier quota 429s; falling through rides both).
GEMINI_MODELS = env.list("GEMINI_MODELS", default=[GEMINI_MODEL])

ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", default="")
CLAUDE_MODEL = env("CLAUDE_MODEL", default="claude-sonnet-5")

# Cap on in-flight writing-examiner calls across the whole process. A burst of
# submissions (e.g. a class of 40 finishing together) marks in the background;
# this bounds how many hit the model API at once so we drain smoothly under the
# provider's rate limit instead of firing 80 calls and eating 429s.
WRITING_MAX_CONCURRENCY = env.int("WRITING_MAX_CONCURRENCY", default=6)

# Every IELTS Listening test has 40 questions. Kept as a setting rather than
# a hardcoded literal since validation and the band-score table both need it.
LISTENING_TOTAL_QUESTIONS = 40

# Every IELTS Reading test has 40 questions across 3 sections, 60 minutes.
READING_TOTAL_QUESTIONS = 40
READING_TOTAL_SECTIONS = 3
READING_DURATION_MINUTES = 60

# Keep extraction/generation errors visible in the console during development
# instead of failing silently.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
    },
    "loggers": {
        "listening": {"handlers": ["console"], "level": "INFO"},
    },
}
