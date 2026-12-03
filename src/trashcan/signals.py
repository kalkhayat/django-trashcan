"""Signals sent by django-trashcan."""

from django.dispatch import Signal

# Sent after a trash item's rows are back, inside the restore's transaction:
# sender=TrashItem, item=<the TrashItem, now deleted>, using=<database alias>.
restored = Signal()

# Sent once a trash item is deleted for good (emptied, or deleted in the admin), after
# the transaction commits: sender=TrashItem, item=<the TrashItem>, using=<alias>,
# files=[(field, name)] of the files its rows held. With TRASHCAN["PURGE_FILES"] the
# files no live row still uses are deleted right after this signal.
purged = Signal()
