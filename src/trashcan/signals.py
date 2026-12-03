"""Signals sent by django-trashcan."""

from django.dispatch import Signal

# Sent after a trash item's rows are back, inside the restore's transaction:
# sender=TrashItem, item=<the TrashItem, now deleted>, using=<database alias>.
restored = Signal()
