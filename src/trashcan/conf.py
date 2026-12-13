"""The TRASHCAN setting: which models are listed, and with which options.

    TRASHCAN = {
        "MODELS": {                     # or a list of labels, with no options
            "blog.Post": {},            # one model
            "shop.*": {},               # every model of an app
            "*": {},                    # every model of the project
            "links.ShareLink": {"keep_days": 7},
        },
        "EXCLUDE": ["sessions.*"],      # wins over MODELS; replaces DEFAULT_EXCLUDE
        "KEEP_DAYS": 30,                # None: keep until deleted by hand
        "EXCLUDE_FIELDS": {"accounts.User": ["password"]},  # never kept in snapshots
    }

The most specific pattern gives the options: "app.Model", then "app.*", then "*".
The trashcan's own models and auto-created many-to-many tables are never listed (the
rows of the latter are still kept when they are deleted as part of a listed cascade).
"""

from dataclasses import dataclass

from django.conf import settings
from django.core.signals import setting_changed
from django.dispatch import receiver

# Noisy framework tables that "*" should not fill the trash with.
DEFAULT_EXCLUDE = (
    "admin.LogEntry",
    "auth.Permission",
    "contenttypes.*",
    "sessions.*",
)
DEFAULT_KEEP_DAYS = 30
DEFAULT_WARN_ROWS = 10_000
MODEL_OPTIONS = frozenset({"keep_days"})
NEVER_LISTED_APPS = frozenset({"trashcan"})


@dataclass(frozen=True)
class ModelOptions:
    keep_days: int | None = None


def raw_config():
    return getattr(settings, "TRASHCAN", {})


def _normalize_models(models):
    if isinstance(models, list | tuple):
        return {label.lower(): {} for label in models}
    return {label.lower(): dict(options or {}) for label, options in models.items()}


class Registry:
    def __init__(self, config):
        self.patterns = _normalize_models(config.get("MODELS", {}))
        self.exclude = {label.lower() for label in config.get("EXCLUDE", DEFAULT_EXCLUDE)}
        self.keep_days = config.get("KEEP_DAYS", DEFAULT_KEEP_DAYS)
        # A trash item with more rows logs a "trashcan.large_item" warning (None: never).
        self.warn_rows = config.get("WARN_ROWS", DEFAULT_WARN_ROWS)
        # Delete the stored files of items deleted for good (no live row using them).
        self.purge_files = bool(config.get("PURGE_FILES", False))
        self.exclude_fields = {
            label.lower(): set(names) for label, names in config.get("EXCLUDE_FIELDS", {}).items()
        }
        self._cache = {}

    def options_for(self, model):
        """ModelOptions if the model is listed, else None."""
        meta = model._meta.concrete_model._meta
        label = meta.label_lower
        if label not in self._cache:
            self._cache[label] = self._resolve(meta)
        return self._cache[label]

    def is_listed(self, model):
        return self.options_for(model) is not None

    def is_excluded(self, model):
        """True if EXCLUDE names the model: its rows are left out of trash items, not
        only kept from starting one (a model that is merely unlisted is still kept when
        a listed delete cascades to it)."""
        meta = model._meta.concrete_model._meta
        return (
            meta.label_lower in self.exclude or f"{meta.app_label}.*" in self.exclude
        ) and not meta.auto_created

    def excluded_attnames(self, model):
        """Columns of `model` never kept in snapshots (EXCLUDE_FIELDS)."""
        names = self.exclude_fields.get(model._meta.label_lower)
        if not names:
            return frozenset()
        return frozenset(
            f.attname
            for f in model._meta.local_concrete_fields
            if f.name in names or f.attname in names
        )

    def keep_days_for(self, label):
        """Days an item whose root is `label` stays in the trash; None for ever. The
        root's own keep_days when it is listed, otherwise KEEP_DAYS."""
        from django.apps import apps

        try:
            options = self.options_for(apps.get_model(label))
        except LookupError:
            options = None
        if options is not None and options.keep_days is not None:
            return options.keep_days
        return self.keep_days

    def _resolve(self, meta):
        if meta.app_label in NEVER_LISTED_APPS or meta.auto_created:
            return None
        label = meta.label_lower
        if label in self.exclude or f"{meta.app_label}.*" in self.exclude:
            return None
        for pattern in (label, f"{meta.app_label}.*", "*"):
            if pattern in self.patterns:
                return ModelOptions(**self.patterns[pattern])
        return None


_registry = None


def get_registry():
    global _registry
    if _registry is None:
        config = raw_config()
        _registry = Registry(config if isinstance(config, dict) else {})
    return _registry


@receiver(setting_changed)
def _reset(setting, **kwargs):
    global _registry
    if setting == "TRASHCAN":
        _registry = None
