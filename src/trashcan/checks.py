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
    _check_keep_days(config.get("WARN_ROWS"), "TRASHCAN['WARN_ROWS']", errors)
    if not isinstance(config.get("PURGE_FILES", False), bool):
        errors.append(Error("TRASHCAN['PURGE_FILES'] must be True or False.", id="trashcan.E007"))
    _check_exclude_fields(config.get("EXCLUDE_FIELDS", {}), errors)
    return errors


def _check_exclude_fields(exclude_fields, errors):
    if not isinstance(exclude_fields, dict):
        errors.append(
            Error("TRASHCAN['EXCLUDE_FIELDS'] must be a dict of lists.", id="trashcan.E006")
        )
        return
    for label, names in exclude_fields.items():
        try:
            model = apps.get_model(label)
        except (LookupError, ValueError):
            errors.append(
                Error(
                    f"TRASHCAN['EXCLUDE_FIELDS'] names {label!r}, which is not a model.",
                    id="trashcan.E006",
                )
            )
            continue
        known = {f.name for f in model._meta.local_concrete_fields} | {
            f.attname for f in model._meta.local_concrete_fields
        }
        unknown = sorted(set(names) - known)
        if unknown:
            errors.append(
                Error(
                    f"TRASHCAN['EXCLUDE_FIELDS'][{label!r}] names fields {label} does not have "
                    f"as its own columns: {', '.join(unknown)}.",
                    id="trashcan.E006",
                )
            )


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


@register(Tags.database)
def check_databases(app_configs=None, databases=None, **kwargs):
    """A database that holds listed models but not the trash table deletes them for good."""
    from django.db import router

    from trashcan.conf import get_registry
    from trashcan.models import TrashItem

    registry = get_registry()
    warnings = []
    for alias in settings.DATABASES:
        if router.allow_migrate_model(alias, TrashItem):
            continue
        listed = [
            m._meta.label
            for m in apps.get_models()
            if registry.is_listed(m) and router.allow_migrate_model(alias, m)
        ]
        if listed:
            warnings.append(
                Warning(
                    f"Database {alias!r} holds models kept in the trash ({', '.join(listed[:3])}"
                    f"{'…' if len(listed) > 3 else ''}) but not the trash table, so deletes "
                    f"there are for good.",
                    hint=f"Let your database routers migrate the trashcan app on {alias!r}.",
                    id="trashcan.W002",
                )
            )
    return warnings
