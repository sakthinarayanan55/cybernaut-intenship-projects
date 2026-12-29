"""
Django settings for உழவன் உலகம் (Uzhavan Ulagam).

Environment-driven configuration compatible with:
- Local development (PostgreSQL via DATABASE_URL, or SQLite when DEBUG=True and unset)
- Vercel + Neon PostgreSQL production (strictly PostgreSQL, zero disk uploads)
"""
import os
import sys
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load local .env if present (Vercel injects env vars directly)
load_dotenv(BASE_DIR / ".env")

DEBUG = os.environ.get("DJANGO_DEBUG", "False").lower() in ("1", "true", "yes")
TESTING = "test" in sys.argv

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG or TESTING:
        SECRET_KEY = "dev-only-insecure-key-change-in-env-before-deploy"
    else:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY environment variable is required in production.")

ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost,.vercel.app").split(",")
    if h.strip()
]

CSRF_TRUSTED_ORIGINS = [
    o.strip()
    for o in os.environ.get(
        "DJANGO_CSRF_TRUSTED_ORIGINS",
        "http://127.0.0.1:8000,http://localhost:8000,https://*.vercel.app",
    ).split(",")
    if o.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Local apps
    "core",
    "market",
    "waste",
    "transport",
    "payments",
    "irrigation",
    "farm_ops",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.QueryCountDebugMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.i18n",
                "core.context_processors.site_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Database: PostgreSQL (Neon via Vercel Marketplace) required in production
DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")

if DATABASE_URL:
    is_postgres = DATABASE_URL.startswith(("postgres://", "postgresql://"))
    if not is_postgres and not DEBUG and not TESTING:
        raise ImproperlyConfigured("Production must use PostgreSQL (DATABASE_URL). SQLite is not allowed.")
    db_config = dj_database_url.parse(
        DATABASE_URL,
        conn_max_age=0 if os.environ.get("VERCEL") else 600,
        conn_health_checks=True,
    )
    if is_postgres and "sslmode" not in DATABASE_URL and "127.0.0.1" not in DATABASE_URL and "localhost" not in DATABASE_URL:
        db_config.setdefault("OPTIONS", {})["sslmode"] = "require"
    DATABASES = {"default": db_config}
elif DEBUG or TESTING:
    # Convenient local fallback ONLY for development/unit tests when Neon/Postgres isn't configured yet
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
else:
    raise ImproperlyConfigured("DATABASE_URL (or POSTGRES_URL) is required in production.")

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Internationalization (English + Tamil)
LANGUAGE_CODE = "en"
LANGUAGES = [
    ("en", "English"),
    ("ta", "தமிழ்"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]
LANGUAGE_COOKIE_NAME = "uu_lang"
LANGUAGE_COOKIE_AGE = 60 * 60 * 24 * 365  # 1 year
LANGUAGE_COOKIE_SAMESITE = "Lax"

TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

# Static files (WhiteNoise + Vercel CDN; no user uploads saved to disk)
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

if DEBUG or TESTING:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
else:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Authentication redirects
LOGIN_URL = "core:login"
LOGIN_REDIRECT_URL = "core:dashboard"
LOGOUT_REDIRECT_URL = "core:landing"

# Security hardening
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True

if not DEBUG and not TESTING:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Daily backup cron secret (Vercel sends Authorization: Bearer <CRON_SECRET>)
CRON_SECRET = os.environ.get("CRON_SECRET", "")

# Media storage (used for generated invoice PDFs)
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Caching (60s TTL for heavy dashboard aggregates; override with Redis in production if needed)
CACHES = {
    "default": {
        "BACKEND": os.environ.get(
            "DJANGO_CACHE_BACKEND",
            "django.core.cache.backends.locmem.LocMemCache",
        ),
        "LOCATION": os.environ.get("DJANGO_CACHE_LOCATION", "uzhavan-ulagam-cache"),
        "TIMEOUT": 60,
    }
}

# Payment Gateway Configuration (Razorpay with automatic Sandbox fallback in DEBUG)
RAZORPAY_KEY_ID = os.environ.get("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.environ.get("RAZORPAY_KEY_SECRET", "")
RAZORPAY_WEBHOOK_SECRET = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "sandbox-webhook-secret-dev")
PAYMENT_GATEWAY = os.environ.get(
    "PAYMENT_GATEWAY",
    "razorpay" if (RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET) else "sandbox",
)
PAYMENT_CURRENCY = os.environ.get("PAYMENT_CURRENCY", "INR")

# Invoice & Tax Configuration
INVOICE_COMPANY_NAME = os.environ.get("INVOICE_COMPANY_NAME", "Uzhavan Ulagam (உழவன் உலகம்)")
INVOICE_COMPANY_ADDRESS = os.environ.get(
    "INVOICE_COMPANY_ADDRESS", "No. 42, Agro Market Road, Gandhipuram, Coimbatore - 641012, Tamil Nadu"
)
INVOICE_COMPANY_GSTIN = os.environ.get("INVOICE_COMPANY_GSTIN", "33AAACU1234F1Z5")
INVOICE_COMPANY_EMAIL = os.environ.get("INVOICE_COMPANY_EMAIL", "billing@uzhavanulagam.example")
INVOICE_COMPANY_PHONE = os.environ.get("INVOICE_COMPANY_PHONE", "+91-422-2400100")
TAX_RATE_VEG_PCT = os.environ.get("TAX_RATE_VEG_PCT", "0.00")        # Fresh produce exempt under GST
TAX_RATE_MANURE_PCT = os.environ.get("TAX_RATE_MANURE_PCT", "5.00")  # Organic manure / bio-inputs
TAX_RATE_TRANSPORT_PCT = os.environ.get("TAX_RATE_TRANSPORT_PCT", "5.00")  # GTA agricultural transport
TAX_RATE_WASTE_FEED_PCT = os.environ.get("TAX_RATE_WASTE_FEED_PCT", "0.00")

# Optional query debugging logs in DEBUG
if DEBUG:
    LOGGING = {
        "version": 1,
        "disable_existing_loggers": False,
        "handlers": {
            "console": {"class": "logging.StreamHandler"},
        },
        "loggers": {
            "core.query_debug": {
                "handlers": ["console"],
                "level": os.environ.get("QUERY_DEBUG_LEVEL", "INFO"),
                "propagate": False,
            },
        },
    }
