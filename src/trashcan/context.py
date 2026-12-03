"""Per-task state, safe across threads and async tasks (context variables)."""

from contextlib import contextmanager
from contextvars import ContextVar

_bypass = ContextVar("trashcan_bypass", default=False)
# The trash items of the delete in progress, so a delete started inside it (say, by a
# pre_delete handler) can point to them.
_outer_items = ContextVar("trashcan_outer_items", default=())


@contextmanager
def bypass():
    """Deletes inside this block are not kept in the trash: they are for good."""
    token = _bypass.set(True)
    try:
        yield
    finally:
        _bypass.reset(token)


def is_bypassed():
    return _bypass.get()


@contextmanager
def outer_items(items):
    token = _outer_items.set(tuple(items))
    try:
        yield
    finally:
        _outer_items.reset(token)


def current_outer_item():
    items = _outer_items.get()
    return items[0] if items else None
