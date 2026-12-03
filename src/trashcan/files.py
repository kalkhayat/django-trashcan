"""Stored files of trashed rows.

Django never deletes files on its own, but file cleanup handlers do (django-cleanup,
or your own post_delete receivers). A trashed row must keep its files until its trash
item is deleted for good, or a restore would bring back a row without them:

- django-cleanup is handled here: a file it is about to delete for a trashed row is
  kept (its cleanup_pre_delete signal);
- your own handlers can call trashcan.was_trashed(instance) and skip those rows.

When an item is deleted for good, `trashcan.signals.purged` lists its files, and with
TRASHCAN["PURGE_FILES"] = True the ones no live row still uses are deleted.
"""

import logging

from django.apps import apps
from django.db import models, transaction
from django.db.models.signals import post_delete

from trashcan.conf import get_registry
from trashcan.context import is_restoring, was_trashed
from trashcan.models import TrashItem
from trashcan.signals import purged

logger = logging.getLogger("trashcan")


def item_files(item):
    """[(field, name)] of the files stored in an item's rows."""
    files = []
    for row in item.snapshot.get("rows", []):
        try:
            model = apps.get_model(row["model"])
        except LookupError:
            continue
        for field in model._meta.local_concrete_fields:
            if not isinstance(field, models.FileField):
                continue
            name = row["fields"].get(field.attname)
            default = field.default if not callable(field.default) else None
            if name and name != default:
                files.append((field, name))
    return files


def _purge(item, files, using):
    purged.send(sender=TrashItem, item=item, using=using, files=files)
    if not get_registry().purge_files:
        return
    for field, name in files:
        if field.model._base_manager.db_manager(using).filter(**{field.attname: name}).exists():
            continue  # a live row still uses it (restored, or shared)
        try:
            field.storage.delete(name)
        except Exception:
            logger.exception("trashcan.file_not_deleted", extra={"file": name})


def item_deleted(sender, instance, using, **kwargs):
    if is_restoring():
        return
    files = item_files(instance)
    transaction.on_commit(lambda: _purge(instance, files, using), using=using)


def _keep_trashed_file(sender, instance, file, deleted=False, **kwargs):
    if deleted and was_trashed(instance):
        file.delete = _keep  # django-cleanup calls file.delete() right after this signal


def _keep(*args, **kwargs):
    pass


def connect():
    post_delete.connect(item_deleted, sender=TrashItem, dispatch_uid="trashcan.item_deleted")
    if apps.is_installed("django_cleanup"):
        from django_cleanup.signals import cleanup_pre_delete

        cleanup_pre_delete.connect(_keep_trashed_file, dispatch_uid="trashcan.keep_trashed_file")
