# django-trashcan

One recycle bin for your whole Django project.

List the models you care about in settings. Whenever one of them is deleted through
the ORM (`obj.delete()`, `queryset.delete()`, the admin, or a cascade), django-trashcan
keeps a snapshot of it and everything deleted with it. Staff can then restore it, or
delete it for good, from a single admin page. Your models don't change.

> Status: pre-release (0.1.0 is not on PyPI yet). Supports Django 5.2 LTS, 6.0 and 6.1,
> Python 3.11 to 3.14 (Django 6.x needs 3.12+), and SQLite, PostgreSQL and MySQL. Design
> decisions are recorded in [docs/PLAN.md](docs/PLAN.md).

## Contents

- [Setup](#setup)
- [Settings](#settings)
- [How deletes are kept](#how-deletes-are-kept)
- [The admin page and permissions](#the-admin-page-and-permissions)
- [Restoring](#restoring)
- [Expiry](#expiry)
- [Stored files](#stored-files)
- [Sensitive data](#sensitive-data)
- [Several databases](#several-databases)
- [Python API](#python-api)
- [Signals](#signals)
- [Logging](#logging)
- [System checks](#system-checks)
- [What is not caught](#what-is-not-caught)
- [Trying it: the sandbox](#trying-it-the-sandbox)
- [Development](#development)

## Setup

Until the first release, install it from the repository. It is private for now, so
this needs access to it:

```bash
pip install "git+ssh://git@github.com/kalkhayat/django-trashcan.git"
# or, from a clone:
pip install -e path/to/django-trashcan
```

```python
INSTALLED_APPS = [..., "trashcan"]

MIDDLEWARE = [
    ...,
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "trashcan.middleware.TrashcanMiddleware",  # records who deleted what
]

TRASHCAN = {
    "MODELS": {
        "blog.Post": {},  # one model
        "shop.*": {},  # every model of an app
    },
}
```

Then run `python manage.py migrate`, and empty the trash regularly (see [Expiry](#expiry)).

## Settings

Everything lives in one `TRASHCAN` dict. Only `MODELS` is needed.

| Key              | Default          | What it does |
|------------------|------------------|--------------|
| `MODELS`         | `{}`             | The models whose deletes are kept. A dict of pattern → options, or a plain list of patterns. |
| `EXCLUDE`        | see below        | Patterns never kept, even when `MODELS` matches them, nor stored in other items. |
| `KEEP_DAYS`      | `30`             | Days an item stays in the trash before `empty_trash()` deletes it for good. `None` keeps items until someone deletes them. |
| `EXCLUDE_FIELDS` | `{}`             | `{"app.Model": ["field", ...]}`: columns never stored in the trash. |
| `PURGE_FILES`    | `False`          | `True`: when an item is deleted for good, also delete its stored files that no live row still uses. |
| `WARN_ROWS`      | `10000`          | An item with more rows logs a `trashcan.large_item` warning. `None` turns it off. |

A full example:

```python
from trashcan.conf import DEFAULT_EXCLUDE

TRASHCAN = {
    "MODELS": {
        "*": {},  # every model of the project...
        "shop.*": {},  # ...or every model of an app...
        "blog.Post": {},  # ...or one model
        "links.ShareLink": {"keep_days": 7},  # with its own expiry
    },
    "EXCLUDE": [*DEFAULT_EXCLUDE, "analytics.*", "shop.PageView"],
    "KEEP_DAYS": 30,
    "EXCLUDE_FIELDS": {
        "auth.User": ["password"],
        "crm.Customer": ["national_id"],
    },
    "PURGE_FILES": False,
    "WARN_ROWS": 10_000,
}
```

**Patterns.** `"app_label.Model"`, `"app_label.*"` or `"*"`, not case-sensitive. When
several patterns match a model, the most specific one gives its options: `"app.Model"`,
then `"app.*"`, then `"*"`. The only model option is `keep_days`.

**`EXCLUDE`** wins over `MODELS`, and an excluded model's rows are left out of every
trash item (see [How deletes are kept](#how-deletes-are-kept)). Its default, `trashcan.conf.DEFAULT_EXCLUDE`, keeps
framework tables out when you list `"*"`: `admin.LogEntry`, `auth.Permission`,
`contenttypes.*` and `sessions.*`. Setting `EXCLUDE` replaces that list, so extend it as
above to keep those out too.

**Never listed:** the trashcan's own models, and the tables Django creates for
many-to-many fields. Rows of those tables are still kept when a listed delete removes
them, so a restore brings the links back.

Mistakes in these settings are reported by [system checks](#system-checks) at startup.

## How deletes are kept

django-trashcan wraps `django.db.models.deletion.Collector.delete()`, which every ORM
delete goes through. When a delete touches a listed model:

1. Every row about to go is read in bulk, the cascade included: child rows,
   many-to-many links, multi-table parents and children, and rows Django deletes without
   loading them.
2. One **trash item** is saved per deleted object (the "root"), holding that object's
   rows. A queryset delete of 100 posts makes 100 items, so each can be restored on its
   own. Two roots that share a cascaded row end up in one item.
3. The real delete runs. All of this happens in one transaction, so a rollback takes the
   trash item away with the rows.

Some details:

- **Unlisted models.** When an unlisted model's delete cascades into a listed model, the
  item is kept anyway, and it holds the whole cascade, the unlisted root included. Rows
  of unlisted models in a listed cascade are kept too, so a restore brings back
  everything.
- **Excluded models.** Rows of a model named in `EXCLUDE` are left out, and so are the
  rows deleted only because of them: they are deleted for good. The item counts what was
  left out (`snapshot["left_out"]`), and a restore warns about it. An excluded row is
  still kept when a listed row below it needs it to be restored. A multi-table parent
  row goes with its child: excluding `Place` does not drop a `Restaurant`'s place row.
- **Unlinked rows.** Rows that `SET_NULL`, `SET_DEFAULT` or `SET()` change instead of
  deleting are recorded: the value they had, and the value the delete gave them. A
  restore links them again.
- **Nested deletes.** A delete started inside another one (in a `pre_delete` handler,
  say) gets its own item, whose *deleted during* field points to the outer item.
- **Django 6.1 database-level `on_delete`** (`DB_CASCADE`, `DB_SET_NULL`,
  `DB_SET_DEFAULT`): the rows the database removes or unlinks are found and kept too.
- **Who deleted it.** `TrashcanMiddleware` (sync and async) records the signed-in user
  for the whole request. Outside a request, use `with trashcan.actor(user):`. The
  username is kept as well, so it stays after that user is deleted.
- **Snapshots** are plain JSON. Each row is
  `{"model": "app.model", "pk": ..., "fields": {column: value}}`, with microseconds kept
  and binary data as base64.

## The admin page and permissions

Staff with the right permissions get a **Trash items** page in the admin. It lists each
item with its model, when and by whom it was deleted, its row count and when it expires.
You can filter by model, date, who deleted it and, with several databases, by database,
and search by label, object id or username.

An item's page shows:
- whether it can be restored, with every problem and warning;
- every row it holds, grouped by model (the first 50 per model);
- the rows that will be linked again.

The actions are **Restore selected items**, **Restore selected items, with the items
they need**, and Django's delete, which deletes them for good. Every restore shows a
confirmation page with each item's report first.

| Permission                    | Allows |
|-------------------------------|--------|
| `trashcan.view_trashitem`     | seeing the Trash items page |
| `trashcan.restore_trashitem`  | restoring |
| `trashcan.delete_trashitem`   | deleting for good |

On top of these, a staff user only sees items whose root model they may delete
themselves: an item of a deleted post needs `blog.delete_post`. Superusers see every
item, including items of models removed since. Trash items can't be added or edited.

## Restoring

```python
import trashcan
from trashcan.models import TrashItem

item = TrashItem.objects.filter(model_label="blog.post").first()

report = trashcan.check_restore(item)  # writes nothing
report.ok, report.problems, report.warnings

result = trashcan.restore(item)  # everything back, or RestoreError
result.rows, result.relinked, result.warnings

trashcan.restore(item, with_parents=True)  # also the trash items its rows need
```

`item.check_restore()` and `item.restore()` do the same. A restore checks everything
first, then puts back all of it or nothing:

- Rows go back the way `loaddata` puts them (`save_base(raw=True)`), so stored values
  are kept as they were, `auto_now` included. `pre_save` and `post_save` receivers get
  `raw=True`.
- Parent tables go in before the tables that point to them, and foreign key checks wait
  until the end, so cycles work too.
- Unlinked rows are linked again if their field still holds the value the delete gave
  them.
- Then the trash items are deleted, without touching their files, and
  `trashcan.signals.restored` is sent.
- The item is locked while it is restored, so two people can't restore it at once.

**Problems** stop a restore:

| Code               | Meaning |
|--------------------|---------|
| `database_missing` | the item's database is no longer configured |
| `model_missing`    | a model of the snapshot no longer exists |
| `field_required`   | a column added since has no default, database default or `null` |
| `value_invalid`    | a stored value no longer converts to its field's type |
| `pk_taken`         | a row with the same primary key exists now |
| `unique_taken`     | another row now has the same value in a unique field, `unique_together` or unique constraint |
| `parent_missing`   | a foreign key points to a row that is gone, and not in the trash |
| `parent_in_trash`  | a foreign key points to a row in another trash item: restore with `with_parents=True` |
| `item_gone`        | a trash item this restore needs was removed in the meantime |

**Warnings** don't:

| Code             | Meaning |
|------------------|---------|
| `field_removed`  | a column removed since: its stored value is dropped |
| `link_skipped`   | a many-to-many link to a row that is gone since is left out |
| `relink_skipped` | an unlinked row changed since is left alone |
| `field_excluded` | a column left out by `EXCLUDE_FIELDS` comes back as its default (a user's password comes back unusable) |
| `rows_left_out`  | rows of an excluded model were deleted with it and will not come back |

A snapshot is compared with the current models field by field, so an item can still be
restored after migrations. A renamed field shows up as one field removed and one added.

## Expiry

An item stays `keep_days` days if its root model is listed with that option, otherwise
`KEEP_DAYS` days. The time is worked out each time the trash is emptied, so a changed
setting applies to items already in the trash. Nothing expires on its own: empty the
trash on a schedule.

```bash
python manage.py trashcan_empty             # every database that has a trash
python manage.py trashcan_empty --dry-run   # count only
python manage.py trashcan_empty --database other
```

With Celery beat (Celery is optional):

```python
CELERY_BEAT_SCHEDULE = {
    "empty-trash": {"task": "trashcan.empty_trash", "schedule": 60 * 60},
}
```

In code: `trashcan.empty_trash(using=None, now=None, dry_run=False)` returns how many
items it deleted (or would delete).

## Stored files

A trashed row keeps its files, so a restore brings them back with it.

- [django-cleanup](https://github.com/un1t/django-cleanup) is handled out of the box:
  it leaves the files of trashed rows alone.
- Your own file cleanup code can call `trashcan.was_trashed(instance)` and skip those
  rows.
- When an item is deleted for good (emptied, deleted in the admin or in code),
  `trashcan.signals.purged` lists its files after the transaction commits.
- With `PURGE_FILES = True`, those files are then deleted, except those a live row
  still uses. Django never deletes files on its own, so this is off by default.
- Restoring never deletes files.

## Sensitive data

- **`EXCLUDE_FIELDS`** keeps columns out of the trash. Each item records which columns
  were left out. On restore they get the field's default, with a `field_excluded`
  warning. An excluded password of a user model (any `AbstractBaseUser`) comes back
  *unusable*, as `set_unusable_password()` leaves it: the admin shows "No password set",
  and the user needs a new password before they can sign in. Without this setting, the
  password hash is stored like any other column and a restored user signs in as before.
  Note that anyone who may see an item can read its stored values on its admin page.
- **`trashcan.hard_delete(obj)`** deletes an object for good, skipping the trash, and
  then removes it from every trash item that holds it. Use it for requests to erase
  someone's data.
- **`trashcan.forget(model, pk)`** deletes for good every trash item that holds that
  object's row, or a row deleted because of it.

For regulated data, check how long deleted records may be kept: items stay in the
database (and in its backups) until they expire.

## Several databases

An item lives in the database of its rows, saved in the delete's own transaction, and is
restored and emptied there. Migrate the `trashcan` app on every database that holds
listed models. Where your routers keep the trash table out of a database, deletes there
are for good: a `trashcan.no_trash_in_database` warning is logged, and system check
`trashcan.W002` names that database. With several databases, the admin page has a
*database* filter.

## Python API

```python
import trashcan

trashcan.check_restore(item, with_parents=False)  # RestoreReport
trashcan.restore(item, with_parents=False)  # RestoreResult, or RestoreError
trashcan.empty_trash(using=None, now=None, dry_run=False)  # items deleted for good
trashcan.hard_delete(obj)  # erase: for good, and out of every trash item
trashcan.forget(model, pk, using=None)  # trash items holding it, deleted for good
trashcan.was_trashed(instance)  # True if this deleted instance was kept

with trashcan.bypass():  # deletes in this block skip the trash: for good
    obj.delete()

with trashcan.actor(user):  # name who deletes, outside a request
    obj.delete()
```

`trashcan.Problem(code, message, model, pk)` describes each problem and warning.
`RestoreError.problems` lists the problems that stopped a restore.

**`TrashItem`** (`trashcan.models`) fields: `model_label`, `object_id`, `label` (the
object's `str()` when deleted), `snapshot`, `row_count`, `database`, `parent` (the item
it was deleted during), `deleted_at`, `deleted_by` and `deleted_by_name`. It also has
the properties `expires_at`, `model` (the model class, or `None` if it is gone) and
`model_name`.

## Signals

All in `trashcan.signals`, with `sender=TrashItem`:

| Signal     | Sent | Arguments |
|------------|------|-----------|
| `restored` | after an item's rows are back, inside the restore's transaction | `item` (now deleted), `using` |
| `purged`   | after an item is deleted for good, once the transaction commits | `item`, `using`, `files`: `[(field, name)]` |

## Logging

Logger `trashcan`. The message is the event name; the details are in the log record's
`extra`.

| Event                           | Level   | Details |
|---------------------------------|---------|---------|
| `trashcan.trashed`              | INFO    | `item`, `model`, `rows` |
| `trashcan.large_item`           | WARNING | `item`, `model`, `rows` (more than `WARN_ROWS`) |
| `trashcan.emptied`              | INFO    | `database`, `items` |
| `trashcan.no_trash_in_database` | WARNING | `database` |
| `trashcan.file_not_deleted`     | ERROR   | `file` (with `PURGE_FILES`) |

## System checks

| Id              | Reports |
|-----------------|---------|
| `trashcan.E001` | `TRASHCAN` is not a dict, or `MODELS` is not a dict or a list |
| `trashcan.E002` | a pattern that is not `app_label.Model`, `app_label.*` or `*` |
| `trashcan.E003` | a pattern naming an app or model that does not exist |
| `trashcan.E004` | an unknown model option (only `keep_days` is known) |
| `trashcan.E005` | `KEEP_DAYS`, `keep_days` or `WARN_ROWS` is not a whole number of 1 or more, or `None` |
| `trashcan.E006` | `EXCLUDE_FIELDS` is not a dict of lists, or names a model or field that does not exist |
| `trashcan.E007` | `PURGE_FILES` is not `True` or `False` |
| `trashcan.W001` | `TrashcanMiddleware` is missing, so items won't record who deleted them |
| `trashcan.W002` | a database holds listed models but not the trash table, so deletes there are for good |

At startup, django-trashcan also checks that Django's `Collector` still looks the way it
expects, and fails loudly if it does not.

## What is not caught

Only deletes made through the Django ORM are kept: `obj.delete()`, `queryset.delete()`,
the admin, and the cascades they start (on Django 6.1, database-level cascades too).
These go straight past the trash:

- raw SQL (`DELETE`, `TRUNCATE`), `cursor.execute()`, and `QuerySet._raw_delete()`;
- `QuerySet.update()`: an update is not a delete, so overwritten values are not kept;
- deletes in a database whose routers keep the trash table out (system check
  `trashcan.W002` names it);
- anything inside `with trashcan.bypass():`.

## Trying it: the sandbox

`sandbox/` is a small shop project for trying everything by hand. It has a model with
every built-in field type, images and files, every kind of relation and `on_delete`,
users with different permissions, a second database, and trash items made in advance.
It runs on the code in `src/`, for local use only:

```bash
sandbox/reset.sh               # databases, media, migrations and data, from nothing
sandbox/manage.sh runserver    # http://127.0.0.1:8000/admin/  (admin / sandbox)
DB=postgres sandbox/reset.sh   # or on PostgreSQL / MySQL in Docker
```

See [sandbox/README.md](sandbox/README.md) for the users, the ready-made items and what
to try.

## Development

```bash
uv sync                      # Python 3.12 + latest Django, with the dev tools
uv run pytest                # tests (SQLite)
uv run ruff check . && uv run ruff format --check .
DB=postgres uv run --with "psycopg[binary]" pytest   # against PostgreSQL
DB=mysql uv run --with mysqlclient pytest            # against MySQL
uv run --python 3.11 --with "Django~=5.2.0" pytest   # another Python / Django
```

Releases: set the version in `pyproject.toml`, then push a tag such as `v0.1.0`. The
`Release` workflow checks the tag against the version and publishes to PyPI through a
trusted publisher.
