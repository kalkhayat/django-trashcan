"""Deleting for good: emptying expired items."""

import datetime
import logging

from django.conf import settings
from django.db import connections
from django.utils import timezone

from trashcan.conf import get_registry
from trashcan.models import TrashItem

logger = logging.getLogger("trashcan")


def _databases(using):
    if using is not None:
        return [using]
    table = TrashItem._meta.db_table
    return [
        alias
        for alias in settings.DATABASES
        if table in connections[alias].introspection.table_names()
    ]


def expired(using, now=None):
    """The items of database `using` that have stayed longer than they may."""
    now = now or timezone.now()
    registry = get_registry()
    items = TrashItem.objects.using(using)
    pks = []
    for label in items.order_by().values_list("model_label", flat=True).distinct():
        days = registry.keep_days_for(label)
        if days is not None:
            cutoff = now - datetime.timedelta(days=days)
            pks.extend(
                items.filter(model_label=label, deleted_at__lt=cutoff).values_list("pk", flat=True)
            )
    return items.filter(pk__in=pks)


def empty_trash(*, using=None, now=None, dry_run=False):
    """Delete for good every item that has stayed longer than KEEP_DAYS (or its model's
    keep_days). Returns how many items went (or would go, with dry_run)."""
    total = 0
    for alias in _databases(using):
        queryset = expired(alias, now)
        count = queryset.count()
        if count and not dry_run:
            queryset.delete()
            logger.info("trashcan.emptied", extra={"database": alias, "items": count})
        total += count
    return total
