"""Snapshot rows: what a deleted row looked like, in plain JSON.

A row is {"model": "app.model", "pk": ..., "fields": {attname: value}}, with the model's
own concrete columns only (multi-table parents are rows of their own). Values come from
QuerySet.values(), so they are database values after from_db_value(); each field's
to_python() reads them back on restore.
"""

import base64
import datetime as dt

from django.core.serializers.json import DjangoJSONEncoder

SNAPSHOT_VERSION = 1
CHUNK_SIZE = 500  # pk__in batches, under every backend's parameter limit


class SnapshotEncoder(DjangoJSONEncoder):
    def default(self, o):
        # DjangoJSONEncoder cuts datetimes and times to milliseconds: keep microseconds.
        if isinstance(o, dt.datetime | dt.time):
            return o.isoformat()
        if isinstance(o, bytes | memoryview):
            # BinaryField.to_python() reads base64 text back into bytes.
            return base64.b64encode(bytes(o)).decode("ascii")
        return super().default(o)


def fetch_rows(model, pks, using, exclude=frozenset()):
    """The current rows of `model` with these primary keys, as snapshot rows, without
    the `exclude` columns."""
    meta = model._meta
    pk_attname = meta.pk.attname
    attnames = [
        field.attname
        for field in meta.local_concrete_fields
        if field.attname not in exclude or field.attname == pk_attname
    ]
    manager = model._base_manager.db_manager(using)
    pks = sorted(pks, key=str)
    rows = []
    for start in range(0, len(pks), CHUNK_SIZE):
        batch = pks[start : start + CHUNK_SIZE]
        for values in manager.filter(pk__in=batch).order_by("pk").values(*attnames):
            pk = values.pop(pk_attname)
            rows.append({"model": meta.label_lower, "pk": pk, "fields": values})
    return rows
