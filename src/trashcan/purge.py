"""Deleting for good: emptying expired items, and erasing an object completely."""

import datetime
import logging

from django.conf import settings
from django.db import DEFAULT_DB_ALIAS, connections, router
from django.utils import timezone

from trashcan.conf import get_registry
from trashcan.context import bypass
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


def _holds(item, labels, pk, links):
    for row in item.snapshot.get("rows", []):
        if row["model"] in labels and str(row["pk"]) == pk:
            return True
        for attname in links.get(row["model"], ()):
            if str(row["fields"].get(attname)) == pk:
                return True
    return False


def forget(model, pk, *, using=None):
    """Delete for good every trash item that holds this object's row, or a row deleted
    because of it (a foreign key that cascades from it). Returns how many items went."""
    from django.apps import apps

    from trashcan.capture import _links

    model = model._meta.concrete_model
    using = using or router.db_for_write(model) or DEFAULT_DB_ALIAS
    labels = {model._meta.label_lower} | {p._meta.label_lower for p in model._meta.all_parents}
    targets = {model, *model._meta.all_parents}
    links = {}  # model label: attnames of foreign keys that cascade from this object
    for other in apps.get_models(include_auto_created=True):
        for field, target, attname, _parent_link in _links(other):
            if target in targets and attname == "pk":
                links.setdefault(other._meta.label_lower, []).append(field.attname)
    pk = str(pk)
    items = TrashItem.objects.using(using)
    pks = [item.pk for item in items.iterator() if _holds(item, labels, pk, links)]
    items.filter(pk__in=pks).delete()
    return len(pks)


def hard_delete(obj):
    """Delete `obj` for good, skipping the trash, and forget() it: for requests to erase
    someone's data. Returns how many trash items went with it."""
    model, pk = obj._meta.concrete_model, obj.pk
    using = obj._state.db or router.db_for_write(model) or DEFAULT_DB_ALIAS
    with bypass():
        obj.delete()
    return forget(model, pk, using=using)
