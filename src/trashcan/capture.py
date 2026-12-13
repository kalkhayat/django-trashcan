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
- collector.field_updates holds the rows SET_NULL / SET_DEFAULT / SET() unlink instead
  of deleting: they are recorded with the value they had ("was") and, read back after the
  delete, the value they were given ("set_to"), so a restore can link them again.
- Django 6.1 database-level on_delete (DB_CASCADE...) deletes rows the Collector never
  sees: a second collection with force_collection=True finds them. DB_SET_NULL and
  DB_SET_DEFAULT rows are found by querying the relations that point to deleted rows.
"""

import inspect
import logging
from collections import defaultdict

from django.core.exceptions import ImproperlyConfigured
from django.db import DEFAULT_DB_ALIAS, models, router, transaction
from django.db.models import deletion
from django.db.models.deletion import Collector

from trashcan.conf import NEVER_LISTED_APPS, get_registry
from trashcan.context import current_actor, current_outer_item, is_bypassed, outer_items
from trashcan.serialization import CHUNK_SIZE, SNAPSHOT_VERSION, fetch_rows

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
        items, unlinked, kept = _save_items(self)
        for model, instances in self.data.items():
            for obj in instances:
                if (model._meta.concrete_model, obj.pk) in kept:
                    obj._trashcan_trashed = True  # see context.was_trashed()
        with outer_items(items):
            result = _original_delete(self)
        _record_unlinked(unlinked, self.using)
        return result


delete._trashcan = True


def _collected_models(collector):
    models_ = {model._meta.concrete_model for model in collector.data}
    models_.update(qs.model._meta.concrete_model for qs in collector.fast_deletes)
    return models_


def _may_apply(collector):
    """Cheap test, with no queries: could this delete touch a listed model?"""
    registry = get_registry()
    collected = _collected_models(collector)
    applies = any(registry.is_listed(model) for model in collected) or bool(
        # A database-level cascade may reach listed rows the Collector cannot see.
        collected & _db_cascade_targets()
    )
    return applies and _has_trash(collector.using)


def _has_trash(using):
    """An item lives in the database of its rows, in the same transaction. Where the
    routers keep the trash table out, deletes go ahead for good (and check W002 says so)."""
    from trashcan.models import TrashItem

    if router.allow_migrate_model(using, TrashItem):
        return True
    logger.warning("trashcan.no_trash_in_database", extra={"database": using})
    return False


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


def _deleted_rows(collector, roots):
    """{(model, pk): snapshot row} of every row the delete removes, read in bulk."""
    using = collector.using
    keys = _keys(collector)
    db_sources = _db_cascade_sources()
    if db_sources and roots:
        # One forced collection finds what database-level cascades remove. It ignores
        # keep_parents, so only rows of models a database cascade reaches are taken.
        kwargs = {"force_collection": True} if SUPPORTS_FORCE_COLLECTION else {}
        forced = Collector(using=using, origin=collector.origin, **kwargs)
        forced.collect(roots)
        for model, pks in _keys(forced).items():
            if model in db_sources:
                keys[model] |= pks
    registry = get_registry()
    rows = {}
    for model, pks in keys.items():
        for row in fetch_rows(model, pks, using, registry.excluded_attnames(model)):
            rows[(model, row["pk"])] = row
    return rows


_links_cache = {}


def _links(model):
    """[(field, target model, target attname or "pk", parent link)]: the relations a
    delete spreads along (CASCADE, DB_CASCADE, multi-table parent links)."""
    if model not in _links_cache:
        links = []
        for field in model._meta.local_concrete_fields:
            remote = field.remote_field
            if not field.is_relation or remote is None:
                continue
            on_delete = getattr(remote, "on_delete", None)
            spreads = (
                on_delete is models.CASCADE
                or getattr(remote, "parent_link", False)
                or (
                    _DatabaseOnDelete is not None
                    and isinstance(on_delete, _DatabaseOnDelete)
                    and on_delete.forced_collector is not None
                )
            )
            if spreads:
                target = field.target_field
                links.append(
                    (
                        field,
                        target.model._meta.concrete_model,
                        "pk" if target.primary_key else target.attname,
                        bool(getattr(remote, "parent_link", False)),
                    )
                )
        _links_cache[model] = links
    return _links_cache[model]


def _partition(roots, rows):
    """[(root, {(model, pk)})]: rows grouped by the cascading relations between them, one
    group per root. None when some rows hang on no root (say, through a generic
    relation): the caller then collects each root again."""
    up = {key: key for key in rows}

    def find(key):
        while up[key] != key:
            up[key] = up[up[key]]
            key = up[key]
        return key

    lookups = {}  # (model, attname): {value: key}, for relations by to_field
    below = set()  # rows deleted because a row they point to is
    for key, row in rows.items():
        model = key[0]
        pk_attname = model._meta.pk.attname
        for field, target, attname, parent_link in _links(model):
            value = row["pk"] if field.attname == pk_attname else row["fields"].get(field.attname)
            if value is None:
                continue
            if attname == "pk":
                other = (target, value)
            else:
                if (target, attname) not in lookups:
                    lookups[(target, attname)] = {
                        r["fields"].get(attname): k for k, r in rows.items() if k[0] is target
                    }
                other = lookups[(target, attname)].get(value)
            if other is None or other == key or other not in rows:
                continue
            a, b = find(key), find(other)
            if a != b:
                up[b] = a
            if not parent_link:  # a parent link goes both ways: it says nothing of rank
                below.add(key)

    members = defaultdict(set)
    for key in rows:
        members[find(key)].add(key)
    roots_of = defaultdict(list)
    for root in roots:
        if _key(root) in rows:
            roots_of[find(_key(root))].append(root)

    groups = []
    for group, group_roots in roots_of.items():
        # A root deleted along with another root (a child category with its parent)
        # belongs to that one's entry.
        top = next((r for r in group_roots if _key(r) not in below), group_roots[0])
        groups.append((top, members[group]))
    groups.sort(key=lambda g: roots.index(g[0]))
    stray = [members[g] for g in members if g not in roots_of]
    if stray:
        if len(groups) != 1:
            return None
        groups[0] = (groups[0][0], groups[0][1].union(*stray))
    return groups


def _group_by_collecting(collector, roots, deleted):
    """The slow way: collect each root again to see which rows go with it."""
    reach = {}
    for root in roots:
        found = _flatten(_collect(root, collector.using))
        reach[_key(root)] = {row for row in found if row in deleted} | {_key(root)}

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
    leftovers = deleted - assigned
    if leftovers:
        groups[0] = (groups[0][0], groups[0][1] | leftovers)
    return groups


def _left_out(rows, registry):
    """The rows not to keep: those of an EXCLUDE'd model, and the rows deleted only
    because of them. An excluded row is kept after all when a listed row below it needs
    it to be restored (as an unlisted root is). Rows joined by a multi-table parent link
    are one unit, judged by its most derived model: a restaurant's place row goes with
    the restaurant."""
    if not registry.exclude:
        return set()
    unit = {key: key for key in rows}

    def find(key):
        while unit[key] != key:
            unit[key] = unit[unit[key]]
            key = unit[key]
        return key

    parents_of = defaultdict(set)  # row: the rows it is deleted because of
    has_child_link = set()  # rows another row of their unit is a child of
    lookups = {}
    for key, row in rows.items():
        model = key[0]
        pk_attname = model._meta.pk.attname
        for field, target, attname, parent_link in _links(model):
            value = row["pk"] if field.attname == pk_attname else row["fields"].get(field.attname)
            if value is None:
                continue
            if attname == "pk":
                other = (target, value)
            else:
                if (target, attname) not in lookups:
                    lookups[(target, attname)] = {
                        r["fields"].get(attname): k for k, r in rows.items() if k[0] is target
                    }
                other = lookups[(target, attname)].get(value)
            if other is None or other == key or other not in rows:
                continue
            if parent_link:
                unit[find(other)] = find(key)
                has_child_link.add(other)
            else:
                parents_of[key].add(other)

    members = defaultdict(set)
    for key in rows:
        members[find(key)].add(key)
    excluded, listed = set(), set()
    for top, keys in members.items():
        derived = next((k for k in keys if k not in has_child_link), top)
        if registry.is_excluded(derived[0]):
            excluded.add(top)
        elif any(registry.is_listed(k[0]) for k in keys):
            listed.add(top)

    children = defaultdict(set)  # unit: units deleted because of it
    for key, parents in parents_of.items():
        for parent in parents:
            if find(parent) != find(key):
                children[find(parent)].add(find(key))

    def below(start):
        seen, stack = set(), [start]
        while stack:
            for child in children[stack.pop()]:
                if child not in seen:
                    seen.add(child)
                    stack.append(child)
        return seen

    dropped = set()
    for top in excluded:
        under = below(top)
        if not (under & listed):
            dropped |= {top} | under
    return {key for top in dropped for key in members[top]}


def _group(collector):
    """(rows, [(root or None, {(model, pk)})]): each deleted row in exactly one group."""
    roots = _roots(collector)
    rows = _deleted_rows(collector, roots)
    if not roots:
        return rows, [(None, set(rows))]
    groups = _partition(roots, rows)
    if groups is None:
        groups = _group_by_collecting(collector, roots, set(rows))
    return rows, groups


# --- database-level on_delete (Django 6.1+) ---------------------------------------------

_db_relations_cache = None


def _db_relations():
    """(cascade sources, cascade targets, {target: [unlinking fields]}) of the project's
    database-level on_delete relations."""
    global _db_relations_cache
    if _db_relations_cache is None:
        from django.apps import apps

        sources, targets, unlinking = set(), set(), defaultdict(list)
        if _DatabaseOnDelete is not None:
            for model in apps.get_models(include_auto_created=True):
                for field in model._meta.local_concrete_fields:
                    on_delete = getattr(field.remote_field, "on_delete", None)
                    if not isinstance(on_delete, _DatabaseOnDelete):
                        continue
                    target = field.remote_field.model._meta.concrete_model
                    if on_delete.forced_collector is not None:  # DB_CASCADE
                        sources.add(model._meta.concrete_model)
                        targets.add(target)
                    else:  # DB_SET_NULL, DB_SET_DEFAULT
                        unlinking[target].append(field)
        _db_relations_cache = (frozenset(sources), frozenset(targets), dict(unlinking))
    return _db_relations_cache


def _db_cascade_sources():
    return _db_relations()[0]


def _db_cascade_targets():
    return _db_relations()[1]


def _db_unlinking_fields():
    return _db_relations()[2]


# --- rows unlinked rather than deleted (SET_NULL, SET_DEFAULT, SET(), DB_SET_*) ---------


def _chunks(values):
    values = list(values)
    for start in range(0, len(values), CHUNK_SIZE):
        yield values[start : start + CHUNK_SIZE]


def _target_values(field, target, pks, using):
    """The values `field` holds when it points to these deleted rows of `target`."""
    target_field = field.target_field
    if target_field.primary_key:
        return set(pks)
    manager = target._base_manager.db_manager(using)
    values = set()
    for batch in _chunks(pks):
        values.update(manager.filter(pk__in=batch).values_list(target_field.attname, flat=True))
    return values


def _unlinked(collector, deleted):
    """Rows the delete will unlink, not deleting them: [{model, pk, field, was, _field}]."""
    using = collector.using
    candidates = defaultdict(set)  # field: {pk}
    for (field, _value), batches in collector.field_updates.items():
        if field.model._meta.app_label in NEVER_LISTED_APPS:
            continue  # a deleted user's trash items lose deleted_by: nothing to restore
        for objs in batches:
            if isinstance(objs, models.QuerySet):
                candidates[field].update(objs.values_list("pk", flat=True))
            else:
                candidates[field].update(obj.pk for obj in objs)

    deleted_by_model = defaultdict(set)
    for model, pk in deleted:
        deleted_by_model[model].add(pk)
    for target, fields in _db_unlinking_fields().items():
        if target not in deleted_by_model:
            continue
        for field in fields:
            values = _target_values(field, target, deleted_by_model[target], using)
            manager = field.model._base_manager.db_manager(using)
            for batch in _chunks(values):
                candidates[field].update(
                    manager.filter(**{f"{field.attname}__in": batch}).values_list("pk", flat=True)
                )

    found = []
    for field, pks in candidates.items():
        model = field.model._meta.concrete_model
        pks = [pk for pk in pks if (model, pk) not in deleted]  # going anyway
        manager = field.model._base_manager.db_manager(using)
        for batch in _chunks(pks):
            for pk, was in manager.filter(pk__in=batch).values_list("pk", field.attname):
                if was is not None:
                    found.append(
                        {
                            "model": model._meta.label_lower,
                            "pk": pk,
                            "field": field.attname,
                            "was": was,
                            "_field": field,
                        }
                    )
    return found


def _owner_key(unlink):
    """(model label, target attname or "pk", value): the deleted row it pointed to."""
    target_field = unlink["_field"].target_field
    label = target_field.model._meta.concrete_model._meta.label_lower
    attname = "pk" if target_field.primary_key else target_field.attname
    return (label, attname, unlink["was"])


def _row_keys(rows, attnames):
    for row in rows:
        yield (row["model"], "pk", row["pk"])
        for attname in attnames:
            if attname in row["fields"]:
                yield (row["model"], attname, row["fields"][attname])


def _record_unlinked(unlinked, using):
    """After the delete: what each unlinked row was set to, saved on its entry."""
    if not unlinked:
        return
    from trashcan.models import TrashItem

    by_field = defaultdict(dict)  # field: {pk: [unlink]}
    for item, unlink in unlinked:
        by_field[unlink["_field"]].setdefault(unlink["pk"], []).append((item, unlink))
    changed = {}
    for field, by_pk in by_field.items():
        manager = field.model._base_manager.db_manager(using)
        for batch in _chunks(by_pk):
            for pk, value in manager.filter(pk__in=batch).values_list("pk", field.attname):
                for item, unlink in by_pk[pk]:
                    entry = {k: v for k, v in unlink.items() if k != "_field"}
                    entry["set_to"] = value
                    item.snapshot["unlinked"].append(entry)
                    changed[item.pk] = item
    for item in changed.values():
        item.snapshot["unlinked"].sort(key=lambda u: (u["model"], str(u["pk"]), u["field"]))
    TrashItem.objects.using(using).bulk_update(changed.values(), ["snapshot"])


# --- saving the entries -----------------------------------------------------------------


def _describe(root, model):
    if root is None:
        return model._meta.verbose_name
    try:
        text = str(root)
    except Exception:  # a __str__ that fails must not stop the delete
        text = ""
    return (text or f"{model._meta.verbose_name} {root.pk}")[:255]


def _excluded(registry, keys):
    """{model label: [attnames]} left out of this item's rows by EXCLUDE_FIELDS."""
    excluded = {}
    for model in {model for model, _pk in keys}:
        attnames = registry.excluded_attnames(model)
        if attnames:
            excluded[model._meta.label_lower] = sorted(attnames)
    return excluded


def _count_by_model(keys):
    """{model label: rows} left out of an item by EXCLUDE."""
    counts = defaultdict(int)
    for model, _pk in keys:
        counts[model._meta.label_lower] += 1
    return dict(sorted(counts.items()))


def _user_name(user):
    if user is None:
        return ""
    name = user.get_username() if hasattr(user, "get_username") else str(user)
    return name[:255]


def _save_items(collector):
    from trashcan.models import TrashItem

    registry = get_registry()
    using = collector.using
    parent = current_outer_item()
    user = current_actor()
    all_rows, groups = _group(collector)
    unlinked = _unlinked(collector, set(all_rows))
    warn_rows = registry.warn_rows
    target_attnames = {key[1] for key in map(_owner_key, unlinked)} - {"pk"}
    owners = {}  # deleted row key: its entry
    items, kept = [], set()
    left_out = _left_out(all_rows, registry)
    for root, group_rows in groups:
        rows = group_rows - left_out
        if not any(registry.is_listed(model) for model, _pk in rows):
            continue  # nothing listed in this root's cascade: deleted for good
        keys = sorted(rows, key=lambda k: (k[0]._meta.label_lower, str(k[1])))
        snapshot_rows = [all_rows[key] for key in keys]

        if root is not None:
            model, object_id = root._meta.concrete_model, root.pk
        else:
            model, object_id = next(
                ((m, pk) for m, pk in keys if registry.is_listed(m)),
                keys[0] if keys else (None, ""),
            )
        item = TrashItem(
            model_label=model._meta.label_lower,
            object_id=str(object_id),
            label=_describe(root, model),
            snapshot={
                "version": SNAPSHOT_VERSION,
                "rows": snapshot_rows,
                "unlinked": [],
                "excluded": _excluded(registry, keys),
                "left_out": _count_by_model(group_rows & left_out),
            },
            row_count=len(snapshot_rows),
            database=using,
            parent=parent,
            deleted_by_id=user.pk if user else None,
            deleted_by_name=_user_name(user),
        )
        item.save(using=using)
        if warn_rows and item.row_count > warn_rows:
            logger.warning(
                "trashcan.large_item",
                extra={"item": item.pk, "model": item.model_label, "rows": item.row_count},
            )
        logger.info(
            "trashcan.trashed",
            extra={"item": item.pk, "model": item.model_label, "rows": item.row_count},
        )
        items.append(item)
        kept |= rows
        for key in _row_keys(snapshot_rows, target_attnames):
            owners.setdefault(key, item)

    # Each unlinked row goes with the entry of the row it pointed to. One that pointed
    # into a cascade nothing listed was in stays unlinked for good.
    pending = [(owners[_owner_key(u)], u) for u in unlinked if _owner_key(u) in owners]
    return items, pending, kept
