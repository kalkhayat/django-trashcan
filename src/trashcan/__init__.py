"""django-trashcan: one recycle bin for your whole Django project."""

from trashcan.context import actor, bypass, was_trashed

__all__ = [
    "Problem",
    "RestoreError",
    "RestoreReport",
    "RestoreResult",
    "actor",
    "bypass",
    "check_restore",
    "empty_trash",
    "forget",
    "hard_delete",
    "restore",
    "was_trashed",
]
__version__ = "0.1.0.dev0"

_RESTORING = {
    "Problem",
    "RestoreError",
    "RestoreReport",
    "RestoreResult",
    "check_restore",
    "restore",
}


_PURGE = {"empty_trash", "forget", "hard_delete"}


def __getattr__(name):
    if name in _PURGE:
        from trashcan import purge

        return getattr(purge, name)
    # Loaded on first use: the restore code needs the app registry to be ready.
    if name in _RESTORING:
        from trashcan import restoring

        return getattr(restoring, name)
    raise AttributeError(f"module 'trashcan' has no attribute {name!r}")
