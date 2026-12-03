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

Supports Django 5.2 LTS and 6.0, on Python 3.11+.
