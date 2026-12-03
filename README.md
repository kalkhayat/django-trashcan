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
        "blog.Post": {},                      # one model
        "shop.*": {},                         # every model of an app
        "links.ShareLink": {"keep_days": 7},  # with its own options
    },
    "KEEP_DAYS": 30,
}
```

Then run `python manage.py migrate`. Staff with the "view trash items" permission get a
**Trash items** page in the admin. They see the items of models they may delete, and can
restore them (with "restore trash items") or delete them for good (with "delete trash
items").

## In code

```python
import trashcan
from trashcan.models import TrashItem

item = TrashItem.objects.filter(model_label="blog.post").first()
report = trashcan.check_restore(item)    # report.ok, report.problems, report.warnings
trashcan.restore(item)                   # everything back, or RestoreError
trashcan.restore(item, with_parents=True)  # also the trash items its rows need

with trashcan.bypass():                  # delete for good, skipping the trash
    obj.delete()

with trashcan.actor(user):               # name who deletes, outside a request
    obj.delete()
```

Only deletes made through the ORM are caught: `obj.delete()`, `queryset.delete()`, the
admin, and the cascades they start. Raw SQL and `QuerySet._raw_delete()` are not.

> Status: in design. See [docs/PLAN.md](docs/PLAN.md).

Supports Django 5.2 LTS, 6.0 and 6.1, on Python 3.11+.

## Development

```bash
uv sync                      # Python 3.12 + latest Django, with the dev tools
uv run pytest                # tests (SQLite)
uv run ruff check . && uv run ruff format --check .
DB=postgres uv run --with "psycopg[binary]" pytest   # against PostgreSQL
uv run --python 3.11 --with "Django~=5.2.0" pytest   # another Python / Django
```
