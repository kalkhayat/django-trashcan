"""Sandbox settings: local use only (DEBUG on, a fixed secret key).

DB=sqlite (default), postgres or mysql picks the default database; postgres and mysql
are the containers of sandbox/compose.yml. The "archive" database is always SQLite and
shows that a trash item lives in the database of its rows.
"""

import os
from pathlib import Path

from trashcan.conf import DEFAULT_EXCLUDE

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = "sandbox-only-not-a-secret"
DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]
USE_TZ = True
TIME_ZONE = "Asia/Kuwait"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "trashcan",
    "shop",
    "django_cleanup.apps.CleanupConfig",  # last, as its docs ask
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "trashcan.middleware.TrashcanMiddleware",
]

ROOT_URLCONF = "project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

STATIC_URL = "static/"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

DB = os.environ.get("DB", "sqlite")
if DB == "postgres":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "sandbox",
            "USER": "sandbox",
            "PASSWORD": "sandbox",
            "HOST": "127.0.0.1",
            "PORT": os.environ.get("POSTGRES_PORT", "5440"),
        }
    }
elif DB == "mysql":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": "sandbox",
            "USER": "root",
            "PASSWORD": "sandbox",
            "HOST": "127.0.0.1",
            "PORT": os.environ.get("MYSQL_PORT", "3320"),
            "OPTIONS": {"charset": "utf8mb4"},
        }
    }
else:
    DATABASES = {
        "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}
    }

DATABASES["archive"] = {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": BASE_DIR / "archive.sqlite3",
}
DATABASE_ROUTERS = ["project.routers.ArchiveRouter"]

TRASHCAN = {
    "MODELS": {
        "shop.*": {},
        "shop.Review": {"keep_days": 7},  # its own expiry
        "auth.User": {},
    },
    # Replaces the default list, so it is extended. PageView is never trashed.
    "EXCLUDE": [*DEFAULT_EXCLUDE, "shop.PageView"],
    "KEEP_DAYS": 30,
    "EXCLUDE_FIELDS": {
        "auth.User": ["password"],
        "shop.Customer": ["national_id"],
        "shop.DigitalProduct": ["licence_key"],
    },
    "PURGE_FILES": os.environ.get("PURGE_FILES") == "1",
    "WARN_ROWS": 500,  # low, so the bulk data in the seed logs trashcan.large_item
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"trashcan": {"handlers": ["console"], "level": "DEBUG"}},
}
