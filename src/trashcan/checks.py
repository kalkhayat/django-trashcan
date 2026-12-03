"""System checks for the TRASHCAN setting (run by `manage.py check` and at startup)."""

from django.apps import apps
from django.conf import settings
from django.core.checks import Error, Tags, Warning, register

from trashcan.conf import MODEL_OPTIONS, raw_config


def _check_label(label, setting, errors):
    if label == "*":
        return
    app_label, _, model_name = label.partition(".")
    if not model_name:
        errors.append(
            Error(
                f"{setting} entry {label!r} is not 'app_label.Model', 'app_label.*' or '*'.",
                id="trashcan.E002",
            )
        )
        return
    try:
        app = apps.get_app_config(app_label)
    except LookupError:
        errors.append(
            Error(
                f"{setting} names {label!r}, but there is no app {app_label!r}.", id="trashcan.E003"
            )
        )
        return
    if model_name != "*":
        try:
            app.get_model(model_name)
        except LookupError:
            errors.append(
                Error(f"{setting} names {label!r}, but there is no such model.", id="trashcan.E003")
            )


def _check_keep_days(value, where, errors):
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
        errors.append(
            Error(f"{where} must be a whole number of days, 1 or more.", id="trashcan.E005")
        )


@register(Tags.models)
def check_settings(app_configs=None, **kwargs):
    errors = []
    config = raw_config()
    if not isinstance(config, dict):
        return [Error("TRASHCAN must be a dict.", id="trashcan.E001")]

    models = config.get("MODELS", {})
    if isinstance(models, list | tuple):
        models = {label: {} for label in models}
    if not isinstance(models, dict):
        return [Error("TRASHCAN['MODELS'] must be a dict or a list.", id="trashcan.E001")]

    for label, options in models.items():
        _check_label(label, "TRASHCAN['MODELS']", errors)
        options = options or {}
        unknown = ", ".join(sorted(set(options) - MODEL_OPTIONS))
        if unknown:
            errors.append(
                Error(
                    f"TRASHCAN['MODELS'][{label!r}] has unknown options: {unknown}.",
                    hint=f"Known options: {', '.join(sorted(MODEL_OPTIONS))}.",
                    id="trashcan.E004",
                )
            )
        _check_keep_days(
            options.get("keep_days"), f"TRASHCAN['MODELS'][{label!r}]['keep_days']", errors
        )

    for label in config.get("EXCLUDE", ()):
        _check_label(label, "TRASHCAN['EXCLUDE']", errors)
    _check_keep_days(config.get("KEEP_DAYS"), "TRASHCAN['KEEP_DAYS']", errors)
    return errors


MIDDLEWARE = "trashcan.middleware.TrashcanMiddleware"


@register()
def check_middleware(app_configs=None, **kwargs):
    if MIDDLEWARE in getattr(settings, "MIDDLEWARE", ()):
        return []
    return [
        Warning(
            f"{MIDDLEWARE} is not in MIDDLEWARE, so trash items will not record who deleted them.",
            hint="Add it after django.contrib.auth.middleware.AuthenticationMiddleware.",
            id="trashcan.W001",
        )
    ]
