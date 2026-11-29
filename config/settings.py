"""Django settings for the health_metrics dashboard.

Public, read-only dashboards: there is no authentication. Configuration comes
from environment variables with safe local defaults.
"""

import os
from pathlib import Path

import plotly

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).lower() in {"1", "true", "yes"}


# Fail closed: DEBUG is off unless explicitly turned on. A deploy that forgets
# the variable must not expose tracebacks and settings. For local work set
# DJANGO_DEBUG=1 (see the README).
DEBUG = _env_bool("DJANGO_DEBUG", False)

# A fixed key is only acceptable while DEBUG is on; production must set one.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or (
    "dev-only-insecure-key-do-not-use-in-production" if DEBUG else None
)
if SECRET_KEY is None:
    raise RuntimeError(
        "Set DJANGO_SECRET_KEY, or DJANGO_DEBUG=1 for local development."
    )

ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",")
    if h.strip()
] or (["localhost", "127.0.0.1", "testserver"] if DEBUG else [])

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "metrics",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "data" / "db.sqlite3",
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Plotly.js ships inside the plotly wheel; serving it from there keeps the
# JavaScript version identical to the Python package and needs no CDN or build.
STATICFILES_DIRS = [Path(plotly.__file__).parent / "package_data"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"
    },
}

# Raw downloads cached by the fetch_* management commands (gitignored).
RAW_DATA_DIR = Path(
    os.environ.get("HM_RAW_DATA_DIR", BASE_DIR / "data" / "raw")
)
REFERENCE_DATA_DIR = BASE_DIR / "data" / "reference"

# A descriptive User-Agent for the public data endpoints we call.
HTTP_USER_AGENT = "health-metrics-dashboard/0.1 (public-data research tool)"
