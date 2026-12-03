# django-trashcan

One recycle bin for your whole Django project.

List the models you care about in settings. Whenever one of them is deleted through
the ORM (`obj.delete()`, `queryset.delete()`, the admin, or a cascade), django-trashcan
keeps a snapshot of it and everything deleted with it. Staff can then restore it, or
delete it for good, from a single admin page. Your models don't change.

## Setup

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
        "links.ShareLink": {"keep_days": 7},  # with its own options
    },
    "KEEP_DAYS": 30,  # then deleted for good (None: never)
    "EXCLUDE_FIELDS": {"auth.User": ["password"]},  # never stored in the trash
    "PURGE_FILES": False,  # True: delete stored files with the item
}
```

Empty the trash regularly, from cron (`python manage.py trashcan_empty`) or with
Celery beat (task `trashcan.empty_trash`).

Then run `python manage.py migrate`. Staff with the "view trash items" permission get a
**Trash items** page in the admin. They see the items of models they may delete, and can
restore them (with "restore trash items") or delete them for good (with "delete trash
items").

## In code

```python
import trashcan
from trashcan.models import TrashItem

item = TrashItem.objects.filter(model_label="blog.post").first()
report = trashcan.check_restore(item)  # report.ok, report.problems, report.warnings
trashcan.restore(item)  # everything back, or RestoreError
trashcan.restore(item, with_parents=True)  # also the trash items its rows need

with trashcan.bypass():  # delete for good, skipping the trash
    obj.delete()

with trashcan.actor(user):  # name who deletes, outside a request
    obj.delete()

trashcan.empty_trash()  # delete expired items for good
trashcan.hard_delete(user)  # erase: for good, and out of every trash item
```

## Stored files

A trashed row keeps its files, so a restore brings them back. If you use
[django-cleanup](https://github.com/un1t/django-cleanup), this works out of the box.
Your own file cleanup code can ask `trashcan.was_trashed(instance)` and skip those
rows. When an item is deleted for good, `trashcan.signals.purged` lists its files; with
`PURGE_FILES = True` the files no live row still uses are deleted.

## What is not caught

Only deletes made through the Django ORM are kept: `obj.delete()`, `queryset.delete()`,
the admin, and the cascades they start (on Django 6.1, database-level cascades too).
These go straight past the trash:

- raw SQL (`DELETE`, `TRUNCATE`), `cursor.execute()`, and `QuerySet._raw_delete()`;
- `QuerySet.update()`: an update is not a delete, so overwritten values are not kept;
- deletes in a database whose routers keep the trash table out (system check
  `trashcan.W002` names it);
- anything inside `with trashcan.bypass():`.

> Status: pre-release; the core, the admin, expiry, files and privacy work. See
> [docs/PLAN.md](docs/PLAN.md).

Supports Django 5.2 LTS, 6.0 and 6.1, on Python 3.11+.

## Development

```bash
uv sync                      # Python 3.12 + latest Django, with the dev tools
uv run pytest                # tests (SQLite)
uv run ruff check . && uv run ruff format --check .
DB=postgres uv run --with "psycopg[binary]" pytest   # against PostgreSQL
uv run --python 3.11 --with "Django~=5.2.0" pytest   # another Python / Django
```
