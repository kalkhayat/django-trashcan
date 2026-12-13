"""Putting a trash item back: check everything first, then restore all of it or nothing.

    report = trashcan.check_restore(item)     # writes nothing
    result = trashcan.restore(item)           # or raises RestoreError(problems)
    result = trashcan.restore(item, with_parents=True)

The checks, before anything is written:

- the database and every model of the snapshot still exist;
- the schema still fits: a column removed since is dropped with a warning; a column
  added since needs a default, a database default or null; a value that no longer
  converts is a problem;
- no row with the same primary key, or the same values in a unique field or a unique
  constraint, has appeared since;
- every row a foreign key points to exists, or is restored with it. When it is in
  another trash item, with_parents=True restores that one too, in the same transaction.

Rows go back as loaddata puts them: Model.save_base(raw=True), so stored values are
kept as they were (auto_now included), and pre_save / post_save receive raw=True.
Models are inserted parents first; foreign key checks are deferred to the end of the
insert, so cycles work too. A many-to-many link to a row gone since is left out with
a warning. Unlinked rows (SET_NULL...) are linked again when their field still holds
the value the delete gave them; one that has been changed since is left alone, with a
warning. Then the trash items are deleted and `trashcan.signals.restored` is sent.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connections, transaction
from django.db.models import Q

from trashcan.context import restoring
from trashcan.models import TrashItem
from trashcan.serialization import CHUNK_SIZE
from trashcan.signals import restored


@dataclass(frozen=True)
class Problem:
    code: str
    message: str
    model: str = ""
    pk: object = None


@dataclass
class RestoreReport:
    """What a restore would do: it can go ahead when there are no problems."""

    items: list
    problems: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.problems


@dataclass
class RestoreResult:
    items: list  # the trash items restored (now deleted)
    rows: int
    relinked: int
    warnings: list


class RestoreError(Exception):
    def __init__(self, problems):
        self.problems = problems
        super().__init__(" ".join(problem.message for problem in problems))


# --- reading the snapshot ---------------------------------------------------------------


@dataclass
class _Row:
    item: TrashItem
    model: type
    pk: object
    values: dict  # attname: Python value
    link: bool  # a row of an auto-created many-to-many table

    @property
    def label(self):
        return self.model._meta.label_lower


def _chunks(values):
    values = list(values)
    for start in range(0, len(values), CHUNK_SIZE):
        yield values[start : start + CHUNK_SIZE]


def _relations(model):
    return [
        f
        for f in model._meta.local_concrete_fields
        if f.is_relation and f.remote_field is not None and not f.generated
    ]


def _is_user_model(model):
    try:
        from django.contrib.auth.base_user import AbstractBaseUser
    except ImportError:  # pragma: no cover
        return False
    return issubclass(model, AbstractBaseUser)


def _verbose(model):
    return str(model._meta.verbose_name)


class _Plan:
    def __init__(self, items):
        self.items = list(items)
        self.using = self.items[0].database
        self.problems, self.warnings = [], []
        self._seen = set()
        self.rows = []

    def problem(self, code, message, model="", pk=None):
        self.problems.append(Problem(code, message, model, pk))

    def warn(self, code, message, model="", pk=None, once=None):
        if once is not None:
            if once in self._seen:
                return
            self._seen.add(once)
        self.warnings.append(Problem(code, message, model, pk))

    # --- loading

    def load(self):
        self.rows = []
        for item in self.items:
            for raw in item.snapshot.get("rows", []):
                row = self._load_row(item, raw)
                if row is not None:
                    self.rows.append(row)
            for label, count in item.snapshot.get("left_out", {}).items():
                self.warn(
                    "rows_left_out",
                    f"{count} {label} row{'s' if count != 1 else ''} deleted with "
                    f"{item.label!r} {'were' if count != 1 else 'was'} not kept (EXCLUDE), "
                    f"so {'they' if count != 1 else 'it'} will not come back.",
                    label,
                )

    def _load_row(self, item, raw):
        label = raw["model"]
        try:
            model = apps.get_model(label)
        except LookupError:
            if (label, "model") not in self._seen:
                self._seen.add((label, "model"))
                self.problem("model_missing", f"The model {label} no longer exists.", label)
            return None
        meta = model._meta
        by_attname = {f.attname: f for f in meta.local_concrete_fields if not f.generated}
        values = {}
        for attname, value in raw["fields"].items():
            model_field = by_attname.get(attname)
            if model_field is None:
                self.warn(
                    "field_removed",
                    f"{label}.{attname} no longer exists; its stored values are left out.",
                    label,
                    once=(label, attname),
                )
                continue
            try:
                values[attname] = model_field.to_python(value)
            except ValidationError:
                self.problem(
                    "value_invalid",
                    f"The stored {attname} of {_verbose(model)} {raw['pk']} ({value!r}) "
                    f"is no longer a valid value.",
                    label,
                    raw["pk"],
                )
        excluded = set(item.snapshot.get("excluded", {}).get(label, ()))
        for attname in sorted(excluded & set(by_attname)):
            values[attname] = self._excluded_value(model, by_attname[attname], label)
        for attname, model_field in by_attname.items():
            if model_field.primary_key or attname in raw["fields"] or attname in excluded:
                continue  # an excluded column comes back as the model's default
            optional = model_field.null or model_field.has_default() or model_field.has_db_default()
            if not optional and (label, attname, "required") not in self._seen:
                self._seen.add((label, attname, "required"))
                self.problem(
                    "field_required",
                    f"{label}.{attname} was added after the delete and has no default, "
                    f"so the deleted rows have no value for it.",
                    label,
                )
        try:
            pk = meta.pk.to_python(raw["pk"])
        except ValidationError:
            self.problem("value_invalid", f"The stored id {raw['pk']!r} of {label} is invalid.")
            return None
        return _Row(item, model, pk, values, bool(meta.auto_created))

    def _excluded_value(self, model, model_field, label):
        attname = model_field.attname
        """What an EXCLUDE_FIELDS column comes back as: a user's password unusable (as
        set_unusable_password() makes it), anything else the field's default."""
        if attname == "password" and _is_user_model(model):
            from django.contrib.auth.hashers import make_password

            self.warn(
                "field_excluded",
                f"{label}.password was not kept (EXCLUDE_FIELDS): restored users have no "
                f"usable password and need a new one before they can sign in.",
                label,
                once=(label, attname, "excluded"),
            )
            return make_password(None)
        self.warn(
            "field_excluded",
            f"{label}.{attname} was not kept (EXCLUDE_FIELDS): it comes back as its default.",
            label,
            once=(label, attname, "excluded"),
        )
        return model_field.get_default()

    # --- checks

    def check_database(self):
        if self.using not in settings.DATABASES:
            self.problem("database_missing", f"The database {self.using!r} is not configured.")
            return False
        return True

    def _manager(self, model):
        return model._base_manager.db_manager(self.using)

    def check_pks(self):
        by_model = defaultdict(dict)
        for row in self.rows:
            by_model[row.model][row.pk] = row
        for model, rows in by_model.items():
            for batch in _chunks(rows):
                for pk in self._manager(model).filter(pk__in=batch).values_list("pk", flat=True):
                    self._clash(rows[pk], f"A {_verbose(model)} with id {pk} exists again.")

    def _clash(self, row, message, code="pk_taken"):
        if row.link:
            self.drop(row, f"A link in {row.label} already exists again; it is left out.")
        else:
            self.problem(code, message, row.label, row.pk)

    def drop(self, row, message):
        if row in self.rows:
            self.rows.remove(row)
            self.warn("link_skipped", message, row.label, row.pk)

    def check_unique(self):
        by_model = defaultdict(list)
        for row in self.rows:
            by_model[row.model].append(row)
        for model, rows in by_model.items():
            meta = model._meta
            local = {f.name: f.attname for f in meta.local_concrete_fields}
            sets = [
                (f.attname,) for f in meta.local_concrete_fields if f.unique and not f.primary_key
            ]
            for names in meta.unique_together:
                if all(name in local for name in names):
                    sets.append(tuple(local[name] for name in names))
            for constraint in meta.total_unique_constraints:
                if all(name in local for name in constraint.fields):
                    sets.append(tuple(local[name] for name in constraint.fields))
            for attnames in dict.fromkeys(sets):
                self._check_unique_set(model, rows, attnames)

    def _check_unique_set(self, model, rows, attnames):
        wanted = {}
        for row in rows:
            key = tuple(row.values.get(a) for a in attnames)
            if None not in key:
                wanted[key] = row
        for batch in _chunks(wanted):
            query = Q()
            for key in batch:
                query |= Q(**dict(zip(attnames, key, strict=True)))
            for key in self._manager(model).filter(query).values_list(*attnames):
                row = wanted.get(tuple(key))
                if row is not None:
                    shown = ", ".join(f"{a}={v!r}" for a, v in zip(attnames, key, strict=True))
                    self._clash(
                        row,
                        f"Another {_verbose(model)} now has {shown}, which must be unique.",
                        code="unique_taken",
                    )

    def missing_parents(self):
        """[(row, field, value)] of foreign keys pointing to rows neither in the database
        nor in this restore."""
        present = defaultdict(set)  # (model, attname or "pk"): {value}
        for row in self.rows:
            present[(row.model._meta.concrete_model, "pk")].add(row.pk)
        needed = defaultdict(list)
        for row in self.rows:
            for fk in _relations(row.model):
                value = row.values.get(fk.attname)
                if value is None or not fk.db_constraint:
                    continue
                target = fk.target_field
                key = (
                    target.model._meta.concrete_model,
                    "pk" if target.primary_key else target.attname,
                )
                if key[1] != "pk" and key not in present:
                    present[key] = {
                        r.values.get(key[1])
                        for r in self.rows
                        if r.model._meta.concrete_model is key[0]
                    }
                if value not in present[key]:
                    needed[key].append((row, fk, value))
        missing = []
        for (model, attname), refs in needed.items():
            lookup = "pk" if attname == "pk" else attname
            values = {value for _row, _fk, value in refs}
            found = set()
            for batch in _chunks(values):
                found.update(
                    self._manager(model)
                    .filter(**{f"{lookup}__in": batch})
                    .values_list(lookup, flat=True)
                )
            missing.extend(ref for ref in refs if ref[2] not in found)
        return missing


# --- finding parents in the trash -------------------------------------------------------


def _trash_index(using, exclude):
    """{(concrete model label, attname or "pk", value): item} over the other trash items."""
    index = {}
    for item in TrashItem.objects.using(using).exclude(pk__in=exclude).order_by("deleted_at"):
        for raw in item.snapshot.get("rows", []):
            index.setdefault((raw["model"], "pk", str(raw["pk"])), item)
            for attname, value in raw["fields"].items():
                index.setdefault((raw["model"], attname, str(value)), item)
    return index


def _trash_key(fk, value):
    target = fk.target_field
    label = target.model._meta.concrete_model._meta.label_lower
    return (label, "pk" if target.primary_key else target.attname, str(value))


# --- planning ---------------------------------------------------------------------------


def _plan(item, with_parents):
    items = [item]
    while True:
        plan = _Plan(items)
        if not plan.check_database():
            return plan
        plan.load()
        if plan.problems:
            return plan
        missing = plan.missing_parents()
        if not missing:
            break
        index = _trash_index(plan.using, [i.pk for i in items])
        added = False
        for row, fk, value in missing:
            in_trash = index.get(_trash_key(fk, value))
            target = _verbose(fk.target_field.model)
            if row.link:
                plan.drop(row, f"A link in {row.label} points to a {target} gone since; left out.")
            elif in_trash is not None and with_parents:
                if in_trash not in items:
                    items.append(in_trash)
                    added = True
            elif in_trash is not None:
                plan.problem(
                    "parent_in_trash",
                    f"{_verbose(row.model).capitalize()} {row.pk} points to {target} {value}, "
                    f"which is in the trash too (item {in_trash.pk}, {in_trash.label!r}). "
                    f"Restore it with this one.",
                    row.label,
                    row.pk,
                )
            else:
                plan.problem(
                    "parent_missing",
                    f"{_verbose(row.model).capitalize()} {row.pk} points to {target} {value}, "
                    f"which no longer exists.",
                    row.label,
                    row.pk,
                )
        if not added:
            break
    plan.check_pks()
    plan.check_unique()
    return plan


def check_restore(item, *, with_parents=False):
    """What restoring `item` would do, without writing anything."""
    plan = _plan(item, with_parents)
    return RestoreReport(items=plan.items, problems=plan.problems, warnings=plan.warnings)


# --- writing ----------------------------------------------------------------------------


def _ordered(rows):
    """Parents before children: models by their foreign keys, then rows of a model that
    points to itself (a category tree) by their own links."""
    by_model = defaultdict(list)
    for row in rows:
        by_model[row.model].append(row)
    depends = {
        model: {
            fk.target_field.model._meta.concrete_model
            for fk in _relations(model)
            if fk.target_field.model._meta.concrete_model in by_model
            and fk.target_field.model._meta.concrete_model is not model
        }
        for model in by_model
    }
    order, done = [], set()
    while len(done) < len(depends):
        ready = [m for m in depends if m not in done and depends[m] <= done]
        if not ready:  # a cycle: foreign key checks are deferred to the end anyway
            ready = [next(m for m in depends if m not in done)]
        for model in sorted(ready, key=lambda m: m._meta.label_lower):
            order.append(model)
            done.add(model)
    result = []
    for model in order:
        result.extend(_ordered_within(model, by_model[model]))
    return result


def _ordered_within(model, rows):
    own = [
        fk
        for fk in _relations(model)
        if fk.target_field.model._meta.concrete_model is model._meta.concrete_model
        and fk.target_field.primary_key
    ]
    if not own:
        return rows
    pending, placed, result = list(rows), set(), []
    waiting_for = {row.pk for row in rows}
    while pending:
        ready = [
            row
            for row in pending
            if all(
                row.values.get(fk.attname) in placed
                or row.values.get(fk.attname) not in waiting_for
                or row.values.get(fk.attname) == row.pk
                for fk in own
            )
        ] or pending[:1]
        for row in ready:
            pending.remove(row)
            placed.add(row.pk)
            result.append(row)
    return result


def _insert(row, using):
    obj = row.model()
    for attname, value in row.values.items():
        setattr(obj, attname, value)
    obj.pk = row.pk
    obj._state.db = using
    obj.save_base(raw=True, force_insert=True, using=using)
    return obj


def _relink(items, using, warnings):
    relinked = 0
    for item in items:
        for entry in item.snapshot.get("unlinked", []):
            label = entry["model"]
            try:
                model = apps.get_model(label)
                fk = next(
                    f for f in model._meta.local_concrete_fields if f.attname == entry["field"]
                )
                was, set_to = fk.to_python(entry["was"]), fk.to_python(entry["set_to"])
                pk = model._meta.pk.to_python(entry["pk"])
            except (LookupError, StopIteration, ValidationError):
                warnings.append(
                    Problem(
                        "relink_skipped",
                        f"{label} {entry['pk']}.{entry['field']} could not be linked again: "
                        f"the model or field has changed.",
                        label,
                        entry["pk"],
                    )
                )
                continue
            still = {fk.attname: set_to} if set_to is not None else {f"{fk.attname}__isnull": True}
            count = (
                model._base_manager.db_manager(using)
                .filter(pk=pk, **still)
                .update(**{fk.attname: was})
            )
            if count:
                relinked += 1
            else:
                warnings.append(
                    Problem(
                        "relink_skipped",
                        f"{_verbose(model).capitalize()} {pk} was not linked again: it has been "
                        f"changed or deleted since.",
                        label,
                        pk,
                    )
                )
    return relinked


def restore(item, *, with_parents=False):
    """Restore `item` (and, with_parents, the trash items its rows need). All or nothing."""
    using = item.database
    if using not in settings.DATABASES:
        raise RestoreError(
            [Problem("database_missing", f"The database {using!r} is not configured.")]
        )
    with transaction.atomic(using=using):
        locked = TrashItem.objects.using(using).select_for_update().filter(pk=item.pk).first()
        if locked is None:
            raise RestoreError(
                [
                    Problem(
                        "item_gone", f"Trash item {item.pk} has already been restored or deleted."
                    )
                ]
            )
        plan = _plan(locked, with_parents)
        if plan.problems:
            raise RestoreError(plan.problems)
        others = [i.pk for i in plan.items if i.pk != locked.pk]
        if others and TrashItem.objects.using(using).select_for_update().filter(
            pk__in=others
        ).count() != len(others):
            raise RestoreError(
                [Problem("item_gone", "A trash item this restore needs has just been removed.")]
            )

        connection = connections[using]
        rows = _ordered(plan.rows)
        with connection.constraint_checks_disabled():
            for row in rows:
                _insert(row, using)
        tables = {row.model._meta.db_table for row in rows}
        connection.check_constraints(table_names=sorted(tables))
        relinked = _relink(plan.items, using, plan.warnings)

        with restoring():  # the rows are back: their files stay
            TrashItem.objects.using(using).filter(pk__in=[i.pk for i in plan.items]).delete()
        for restored_item in plan.items:
            restored.send(sender=TrashItem, item=restored_item, using=using)
    return RestoreResult(
        items=plan.items, rows=len(rows), relinked=relinked, warnings=plan.warnings
    )


__all__ = [
    "Problem",
    "RestoreError",
    "RestoreReport",
    "RestoreResult",
    "check_restore",
    "restore",
]
