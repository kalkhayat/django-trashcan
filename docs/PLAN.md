# django-trashcan: plan

Living document: every design decision is recorded here as it is made.

## The idea

Models listed in the `TRASHCAN` setting are never lost to an ORM delete. Before the
delete runs, the object and its whole cascade are snapshotted into one shared trash
table, in the same transaction, then the real delete goes ahead. Staff restore or
delete for good from one admin page. Models don't need any changes.

## Decisions

| # | Topic | Decision |
|---|---|---|
| D1 | Name | `django-trashcan`, imported as `trashcan` (`django-trash` and `django-recyclebin` already exist on PyPI, both abandoned). |
| D2 | Support | Django 5.2 LTS, 6.0 and 6.1; Python 3.11+ (Django 6.x needs 3.12+). 4.2 LTS and Python 3.10 were end-of-life by Dec 2026. |
| D3 | Hook | Wrap `django.db.models.deletion.Collector.delete`, installed in `AppConfig.ready()`. Every ORM delete passes through it and sees the whole cascade at once. |
| D4 | Unlisted root | If an unlisted model's delete cascades into listed models, trash it anyway. The entry holds the whole cascade, the root included, so it can be restored. |
| D5 | Bulk delete | One trash entry per deleted root object, so items can be restored one at a time. The cascade is split per root when the snapshot is taken. |
| D6 | License | MIT. |
| D7 | Repository | `kalkhayat/django-trashcan`, private for now. |
| D8 | Snapshot rows | `{"model": "app.model", "pk": ..., "fields": {attname: value}}`, holding each model's own concrete columns. Multi-table parents are rows of their own. Rows are read again in bulk with `QuerySet.values()` on the base manager, because the Collector often holds pk-only instances. Values are stored as JSON (`DjangoJSONEncoder`, with bytes as base64); each field's `to_python()` reads them back. |
| D9 | Entry model | `TrashItem` keeps the root as `model_label` + `object_id` (no content type FK, so an entry outlives its model). It also holds `label` (`str(root)` at deletion), `snapshot`, `row_count`, `database`, `parent` (the entry of an enclosing delete) and `deleted_at`. |
| D10 | Settings | `MODELS` is a dict or list of `app.Model`, `app.*` or `*`; the most specific pattern gives the options. `EXCLUDE` wins over `MODELS` and replaces the default exclusions (admin log, permissions, content types, sessions). The trashcan's own models and auto-created M2M tables are never listed. Mistakes are reported by system checks `trashcan.E001`–`E005`. |
| D11 | Unlinked rows | `snapshot["unlinked"]` lists the rows a delete unlinked instead of deleting: `{"model", "pk", "field": attname, "was", "set_to"}`. `was` is read before the delete; `set_to` is read back after it, so `SET()`, `SET_DEFAULT` and `DB_SET_DEFAULT` record what really happened. Each goes with the entry of the deleted row it pointed to, by pk or by `to_field`. Rows deleted in the same cascade are not listed. |
| D12 | Restore | `trashcan.check_restore(item)` reports problems and warnings without writing; `trashcan.restore(item, with_parents=False)` restores everything or raises `RestoreError(problems)`. Both are also methods on `TrashItem`. Rows go back as `loaddata` does (`save_base(raw=True)`): parents first, foreign key checks deferred to the end, then unlinked rows re-linked and the entries deleted, and `trashcan.signals.restored` is sent. The trash item is locked (`select_for_update`), so two people can't restore it at once. |
| D13 | Schema drift | Snapshots are compared with the current models field by field, not by migration state. A column removed since is dropped with a warning (`field_removed`); a column added since needs `null`, a default or a database default (`field_required`); a value that no longer converts is `value_invalid`; a model gone is `model_missing`. A rename shows up as a removed column plus an added one. |
| D14 | Refusals | Problems block a restore: `database_missing`, `model_missing`, `field_required`, `value_invalid`, `pk_taken`, `unique_taken` (unique fields, `unique_together`, unconditional unique constraints), `parent_missing`, `parent_in_trash` (names the other item; `with_parents=True` restores it too), `item_gone`. Warnings don't: `field_removed`, `link_skipped` (a many-to-many link to a row gone since is left out), `relink_skipped` (an unlinked row changed since is left alone), `field_excluded` (D23) and `rows_left_out` (D25). |
| D16 | Who deleted it | `TrashItem.deleted_by` (a user FK with no database constraint, so the trash may live in another database than the users) and `deleted_by_name`, which survives the user's own deletion. `TrashcanMiddleware` (sync and async) records the signed-in user for the request, loaded only when something is trashed; elsewhere use `with trashcan.actor(user):`. System check `trashcan.W001` warns when the middleware is missing. |
| D17 | Permissions | `TrashItem` has only `view` and `delete` permissions, plus `restore_trashitem`. Staff also only see items whose root model they may delete (`app.delete_model`); superusers see everything, including items of models removed since. |
| D18 | Admin | One read-only "Trash items" page: filters by model, date and who deleted it, plus search. An item's page shows whether it can be restored (problems and warnings), every row grouped by model (first 50 per model), and the rows that will be linked again. Actions: "Restore selected items", "…with the items they need", and Django's delete for good. Every restore shows a confirmation page with each item's report first. |
| D19 | Migrations | Until the first release, `0001_initial` is regenerated rather than adding migrations. |
| D20 | Large deletes | A delete reads its rows once, in bulk, and splits them per root in memory by following the relations a delete spreads along (CASCADE, DB_CASCADE, multi-table parent links). Collecting each root again is only a fallback, for rows linked in a way it can't follow (generic relations). Two roots sharing a cascaded row end up in one entry. 100 posts with 2 comments each: 613 → 118 queries, mostly one insert per entry. Snapshots aren't compressed (PostgreSQL already compresses large `jsonb` values). An entry over `WARN_ROWS` rows (default 10,000; `None` turns it off) logs a `trashcan.large_item` warning. |
| D21 | Expiry | An item stays `keep_days` of its root model when that model is listed and has one, otherwise `KEEP_DAYS` (default 30; `None` keeps items until deleted by hand). Computed when emptying, not stored, so a changed setting applies to items already in the trash. `trashcan.empty_trash(using=None, now=None, dry_run=False)`, `manage.py trashcan_empty [--dry-run] [--database]`, and an optional Celery task `trashcan.empty_trash` (`trashcan.tasks`). The admin shows the date each item goes. |
| D22 | Files | Files of trashed rows stay until their item is deleted for good. django-cleanup is handled out of the box: a file it is about to delete for a trashed row is kept, through its `cleanup_pre_delete` signal, with no patching. Other handlers check `trashcan.was_trashed(instance)`. When an item is deleted for good (in the admin, by `empty_trash`, or in code), `trashcan.signals.purged` lists its files after commit, and with `PURGE_FILES = True` (default `False`: Django itself never deletes files) the files no live row uses are deleted. Restoring never purges. |
| D23 | Privacy | `EXCLUDE_FIELDS = {"app.Model": ["field", ...]}` keeps columns out of snapshots; the item records which (`snapshot["excluded"]`), and a restore gives them the field's default with a `field_excluded` warning; a user model's password comes back unusable (`make_password(None)`, as `set_unusable_password()`), not empty. `trashcan.hard_delete(obj)` deletes for good, skipping the trash, then `trashcan.forget(model, pk)` deletes every item holding the object's row or a row whose foreign key cascades from it. New checks: `trashcan.E006` (`EXCLUDE_FIELDS`), `E007` (`PURGE_FILES`), and `WARN_ROWS` under `E005`. |
| D24 | Several databases | An item lives in the database of its rows, in the delete's own transaction, and is restored and emptied there. Where the routers keep the trash table out of a database, deletes there go ahead for good with a `trashcan.no_trash_in_database` warning, and system check `trashcan.W002` names that database. The admin gets a "database" filter when there are several; an item's page and its Restore link keep the choice. |
| D25 | Excluded rows | `EXCLUDE` is stronger than not listing: rows of an excluded model are left out of every item, with the rows deleted only because of them (below them by cascading relations), and counted in `snapshot["left_out"]`; a restore warns `rows_left_out`. An excluded row stays when a listed row below it needs it, as an unlisted root does (D4). Rows joined by multi-table parent links are one unit, judged by its most derived model. Unlisted models are still kept in a listed cascade. Dropped rows are not marked as trashed, so their files are cleaned up as usual. |
| D15 | Datetimes | Snapshots keep microseconds: `DjangoJSONEncoder` alone cuts datetimes and times to milliseconds. |

## Problems to solve, one by one

### A. Catching deletes
1. ✅ **Hook (D3).** Done: `src/trashcan/capture.py`, `tests/test_capture.py`. Details:
   - `collector.origin` (the instance or queryset that started the delete) gives the root.
   - The single-object shortcut in `Collector.delete` runs with no transaction, so the wrapper opens its own `atomic()`.
   - The trashcan's own models are never trashed.
   - A delete started inside a `pre_delete` handler gets its own entry, linked to the outer one.
   - A startup check fails loudly if Django's `Collector.delete` changes shape.
2. ✅ **Fast deletes.** `collector.fast_deletes` are querysets deleted without loading rows (auto M2M rows, cascades without signals). They are read into the snapshot first.
   - Splitting a bulk delete per root (D5) runs one extra collection per root object, which is costly for very large deletes. See 17.
3. ✅ **Deletes outside the ORM.** Documented in the README ("What is not caught"). `trashcan.bypass()` allows intentional hard deletes.
4. ✅ **Transactions.** The snapshot is saved in the same transaction as the delete, so a rollback leaves no entry behind.
20. ✅ **Database-level on_delete (Django 6.1).** `DB_CASCADE` rows are deleted by the database, so the Collector never sees them. Each root is collected again with `force_collection=True` to find them. `DB_SET_NULL` / `DB_SET_DEFAULT` rows go with problem 6. Django refuses to mix database and Python `on_delete` in one chain.

### B. Snapshot contents
5. Serializer JSON of every row in the cascade, M2M links, and the parent and child rows of multi-table inheritance.
6. ✅ **`SET_NULL` / `SET_DEFAULT` / `SET()` / `DB_SET_*`** (D11). Done: `capture.py`, `tests/test_unlinked.py`. Sources are `collector.field_updates` (sometimes querysets not yet evaluated), plus, on Django 6.1, queries on the database-level unlinking relations that point to deleted rows. Restore side (13): re-link a row only if its field still equals `set_to`, otherwise leave it and report it.
7. ✅ **Who deleted it** (D16). Done: `middleware.py`, `context.py`, `tests/test_admin.py`.
8. ✅ **Sensitive data** (D23). Done: `conf.py`, `purge.py`, `tests/test_privacy.py`.

### C. Stored files
9. ✅ **Stored files** (D22). Done: `files.py`, `tests/test_files.py` (with django-cleanup installed).

### D. Restore
Done (D12–D15): `src/trashcan/restoring.py`, `tests/test_restore.py`.
10. ✅ **Unique clashes:** a reused primary key or unique value stops the restore.
11. ✅ **Missing FK targets:** named, and taken from the trash with `with_parents=True`.
12. ✅ **Schema drift:** checked field by field (D13); no migration state is stored.
13. ✅ **Signals:** saves send `raw=True`, then `trashcan.signals.restored`. Everything is checked first; then all of it is restored, or nothing.
   - Looking for parents in the trash scans the other entries of that database in Python. That's fine for now; see 17.

### E. Admin and permissions
14. ✅ **Admin page** (D18). Done: `admin.py` and its templates.
15. ✅ **Permissions** (D17). Done: `permissions.py`.

### F. Operations
16. ✅ **Expiry** (D21). Done: `purge.py`, `management/commands/trashcan_empty.py`, `tasks.py`, `tests/test_expiry.py`.
17. ✅ **Large cascades** (D20). Done: `capture.py`, `tests/test_large.py`. Still open: looking for parents in the trash on restore (D12) and `hard_delete` (8) scan entries in Python.
18. ✅ **Several databases** (D24). Done: `capture.py`, `checks.py`, `admin.py`, `tests/test_databases.py`.
19. **CI and release:** Release workflow ready (`.github/workflows/release.yml`: a `v*` tag builds and publishes to PyPI by trusted publishing, after checking the tag matches the version); CHANGELOG started; the built wheel passes a smoke test in a fresh project. Waiting on: the decision to publish, PyPI trusted-publisher setup, and making the repository public. GitHub Actions tests every supported Python × Django pair on SQLite, and Django 5.2 / 6.0 / 6.1 on PostgreSQL 17 and MySQL 8.4 (all green; MySQL restores work through ordered inserts and Django's constraint-check switch). Still to add: PyPI trusted publishing.

## Phases
1. Core: settings, hook, snapshot, restore, purge (problems 1–6, 10–13). Done except purge, which goes with 16.
2. Admin and permissions (14, 15, 7). Done.
3. Files, privacy, expiry (8, 9, 16, 17). Done.
4. Release (18, 19, docs, PyPI).
