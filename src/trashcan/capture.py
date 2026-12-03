"""Catching deletes: a wrapper around Collector.delete().

Every ORM delete (Model.delete(), QuerySet.delete(), the admin, and the cascades they
start) runs through django.db.models.deletion.Collector.delete(), which holds the whole
set of rows about to go. When that set holds a listed model (conf.Registry), the rows are
snapshotted into TrashItem entries, one per root object, in the same transaction as the
delete; then the real delete runs. A rollback takes the entries away with the rows.

What a Collector knows, and what is done about it:

- collector.origin is the instance or queryset that started the delete: the roots.
- collector.data holds instances, often loaded with only their pk (Django's optimisation),
  so rows are read again, in bulk, with QuerySet.values().
- collector.fast_deletes holds querysets Django deletes without loading: they are read
  before they go.
- Django 6.1 database-level on_delete (DB_CASCADE...) deletes rows the Collector never
  sees: a second collection with force_collection=True finds them.
"""

import inspect
import logging
from collections import defaultdict

from django.core.exceptions import ImproperlyConfigured
from django.db import DEFAULT_DB_ALIAS, models, transaction
from django.db.models import deletion
from django.db.models.deletion import Collector

from trashcan.conf import get_registry
from trashcan.context import current_outer_item, is_bypassed, outer_items
from trashcan.serialization import SNAPSHOT_VERSION, fetch_rows

logger = logging.getLogger("trashcan")

_original_delete = Collector.delete

SUPPORTS_FORCE_COLLECTION = "force_collection" in inspect.signature(Collector.__init__).parameters
_DatabaseOnDelete = getattr(deletion, "DatabaseOnDelete", None)  # Django 6.1+

COLLECTOR_ATTRIBUTES = ("using", "origin", "data", "fast_deletes", "field_updates")


# --- installing -------------------------------------------------------------------------


def check_collector():
    """Fail loudly if Django's Collector no longer looks like the one this wraps."""
    parameters = list(inspect.signature(_original_delete).parameters)
    collector = Collector(using=DEFAULT_DB_ALIAS)
    missing = [name for name in COLLECTOR_ATTRIBUTES if not hasattr(collector, name)]
    if parameters != ["self"] or missing:
        raise ImproperlyConfigured(
            "django-trashcan does not support this version of Django: "
            "django.db.models.deletion.Collector has changed "
            f"(delete{tuple(parameters)}, missing {missing or 'nothing'})."
        )


def install():
    if getattr(Collector.delete, "_trashcan", False):
        return
    check_collector()
    Collector.delete = delete


# --- the wrapper ------------------------------------------------------------------------


def delete(self):
    if is_bypassed() or not _may_apply(self):
        return _original_delete(self)
    with transaction.atomic(using=self.using):
        items = _save_items(self)
        with outer_items(items):
            return _original_delete(self)


delete._trashcan = True


def _collected_models(collector):
    models_ = {model._meta.concrete_model for model in collector.data}
    models_.update(qs.model._meta.concrete_model for qs in collector.fast_deletes)
    return models_


def _may_apply(collector):
    """Cheap test, with no queries: could this delete touch a listed model?"""
    registry = get_registry()
    collected = _collected_models(collector)
    if any(registry.is_listed(model) for model in collected):
        return True
    # A database-level cascade may reach listed rows the Collector cannot see.
    return bool(collected & _db_cascade_targets())


# --- which rows go with which root ------------------------------------------------------


def _keys(collector):
    """{concrete model: {pk}} of every row the collector will delete."""
    keys = defaultdict(set)
    for model, instances in collector.data.items():
        keys[model._meta.concrete_model].update(obj.pk for obj in instances)
    for qs in collector.fast_deletes:
        keys[qs.model._meta.concrete_model].update(qs.values_list("pk", flat=True))
    return keys


def _collect(root, using):
    kwargs = {"force_collection": True} if SUPPORTS_FORCE_COLLECTION else {}
    collector = Collector(using=using, origin=root, **kwargs)
    collector.collect([root])
    return _keys(collector)


def _roots(collector):
    origin = collector.origin
    if isinstance(origin, models.Model):
        return [origin]
    if isinstance(origin, models.QuerySet):
        pks = list(origin.values_list("pk", flat=True))
        manager = origin.model._base_manager.db_manager(collector.using)
        return list(manager.filter(pk__in=pks).order_by("pk"))
    return []  # a Collector used directly: one entry for everything


def _key(obj):
    return (obj._meta.concrete_model, obj.pk)


def _flatten(keys):
    return {(model, pk) for model, pks in keys.items() for pk in pks}


def _group(collector):
    """[(root or None, {(model, pk)})]: each deleted row in exactly one group."""
    deleted = _flatten(_keys(collector))
    roots = _roots(collector)
    db_sources = _db_cascade_sources()

    if len(roots) == 1 and not db_sources:
        return [(roots[0], deleted)]
    if not roots:
        return [(None, deleted)]

    reach = {}
    for root in roots:
        found = _flatten(_collect(root, collector.using))
        # A fresh collection ignores keep_parents; keep only rows that really go: those
        # the delete collected, and those a database-level cascade removes.
        reach[_key(root)] = {row for row in found if row in deleted or row[0] in db_sources} | {
            _key(root)
        }

    # A root reached from another root (a child category deleted with its parent)
    # belongs to that one's entry.
    top = [
        root
        for root in roots
        if not any(_key(root) in rows for key, rows in reach.items() if key != _key(root))
    ] or roots[:1]

    groups, assigned = [], set()
    for root in top:
        rows = reach[_key(root)] - assigned
        assigned |= rows
        groups.append((root, rows))
    leftovers = (deleted | set().union(*reach.values())) - assigned
    if leftovers:
        groups[0] = (groups[0][0], groups[0][1] | leftovers)
    return groups


# --- database-level on_delete (Django 6.1+) ---------------------------------------------

_db_cascade_cache = None


def _db_cascade_relations():
    global _db_cascade_cache
    if _db_cascade_cache is None:
        from django.apps import apps

        sources, targets = set(), set()
        if _DatabaseOnDelete is not None:
            for model in apps.get_models(include_auto_created=True):
                for field in model._meta.concrete_fields:
                    remote = field.remote_field
                    if remote and isinstance(getattr(remote, "on_delete", None), _DatabaseOnDelete):
                        sources.add(model._meta.concrete_model)
                        targets.add(remote.model._meta.concrete_model)
        _db_cascade_cache = (frozenset(sources), frozenset(targets))
    return _db_cascade_cache


def _db_cascade_sources():
    return _db_cascade_relations()[0]


def _db_cascade_targets():
    return _db_cascade_relations()[1]


# --- saving the entries -----------------------------------------------------------------


def _describe(root, model):
    if root is None:
        return model._meta.verbose_name
    try:
        text = str(root)
    except Exception:  # a __str__ that fails must not stop the delete
        text = ""
    return (text or f"{model._meta.verbose_name} {root.pk}")[:255]


def _save_items(collector):
    from trashcan.models import TrashItem

    registry = get_registry()
    using = collector.using
    parent = current_outer_item()
    items = []
    for root, rows in _group(collector):
        if not any(registry.is_listed(model) for model, _pk in rows):
            continue  # nothing listed in this root's cascade: deleted for good
        by_model = defaultdict(set)
        for model, pk in rows:
            by_model[model].add(pk)
        snapshot_rows = []
        for model in sorted(by_model, key=lambda m: m._meta.label_lower):
            snapshot_rows.extend(fetch_rows(model, by_model[model], using))

        if root is not None:
            model, object_id = root._meta.concrete_model, root.pk
        else:
            first = snapshot_rows[0] if snapshot_rows else {"pk": ""}
            model = next((m for m in by_model if registry.is_listed(m)), next(iter(by_model)))
            object_id = first["pk"]
        item = TrashItem(
            model_label=model._meta.label_lower,
            object_id=str(object_id),
            label=_describe(root, model),
            snapshot={"version": SNAPSHOT_VERSION, "rows": snapshot_rows},
            row_count=len(snapshot_rows),
            database=using,
            parent=parent,
        )
        item.save(using=using)
        logger.info(
            "trashcan.trashed",
            extra={"item": item.pk, "model": item.model_label, "rows": item.row_count},
        )
        items.append(item)
    return items
