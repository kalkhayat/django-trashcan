# django-trashcan

One recycle bin for your whole Django project.

List the models you care about in settings. Whenever one of them is deleted through
the ORM (`obj.delete()`, `queryset.delete()`, the admin, or a cascade), django-trashcan
keeps a snapshot of it and everything deleted with it. Staff can then restore it, or
delete it for good, from a single admin page. Your models don't change.

```python
INSTALLED_APPS = [..., "trashcan"]

TRASHCAN = {
    "MODELS": {
        "blog.Post": {},
        "shop.*": {},
        "links.ShareLink": {"keep_days": 7},
    },
    "KEEP_DAYS": 30,
}
```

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
