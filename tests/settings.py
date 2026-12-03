import os

SECRET_KEY = "tests"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "trashcan",
    "tests.testapp",
]

if os.environ.get("DB") == "postgres":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("POSTGRES_DB", "trashcan"),
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "postgres"),
            "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        }
    }
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}

TRASHCAN = {
    "MODELS": {
        "testapp.Post": {},
        "testapp.Payload": {"keep_days": 7},
        "testapp.Restaurant": {},
        "testapp.Category": {},
        "testapp.Folder": {},  # Django 6.1+ only (database-level on_delete)
    },
}

try:
    from django.db.models import DB_CASCADE  # noqa: F401
except ImportError:
    del TRASHCAN["MODELS"]["testapp.Folder"]
