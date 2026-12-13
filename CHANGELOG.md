# Changelog

## 0.1.0 (unreleased)

First release.

- Deletes made through the ORM (`obj.delete()`, `queryset.delete()`, the admin and
  their cascades) of models listed in the `TRASHCAN` setting are kept in one trash: a
  snapshot of every row, one item per deleted object, in the delete's own transaction.
- Rows a delete unlinks (`SET_NULL`, `SET_DEFAULT`, `SET()`) are recorded and linked
  again on restore. On Django 6.1, so are the rows database-level `on_delete` options
  remove or unlink.
- `trashcan.restore()` and `trashcan.check_restore()`: everything checked first (ids
  and unique values taken again, missing parents, schema changes), then all of it
  restored or nothing. `with_parents=True` brings back the items a restore needs.
- A Trash items page in the admin, with its own permissions; staff only see items of
  models they may delete. `TrashcanMiddleware` records who deleted what.
- Expiry: `KEEP_DAYS` and per-model `keep_days`, emptied by `trashcan.empty_trash()`,
  the `trashcan_empty` command or a Celery task.
- Stored files are kept until an item is deleted for good, with django-cleanup
  handled; `PURGE_FILES` deletes them then.
- `EXCLUDE_FIELDS`, `trashcan.hard_delete()` and `trashcan.forget()` for sensitive data.
  An excluded user password comes back unusable; restores warn about excluded fields.
- Rows of `EXCLUDE`d models, and rows deleted only because of them, are left out of
  trash items and counted; a restore warns about them.
- Several databases: an item lives with its rows.
- Django 5.2, 6.0 and 6.1; Python 3.11 to 3.14; SQLite, PostgreSQL and MySQL.
