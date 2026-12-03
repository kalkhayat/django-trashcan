"""Per-task state, safe across threads and async tasks (context variables)."""

from contextlib import contextmanager
from contextvars import ContextVar

_bypass = ContextVar("trashcan_bypass", default=False)
# Who is deleting: a user, or a callable returning one (the middleware passes
# `lambda: request.user`, so the user is only loaded when something is trashed).
_actor = ContextVar("trashcan_actor", default=None)
# The trash items of the delete in progress, so a delete started inside it (say, by a
# pre_delete handler) can point to them.
_outer_items = ContextVar("trashcan_outer_items", default=())
# True while a restore deletes the trash items it has put back: their files stay.
_restoring = ContextVar("trashcan_restoring", default=False)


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


@contextmanager
def actor(user):
    """Record `user` as the one deleting, in this block (shell, tasks, scripts)."""
    token = _actor.set(user)
    try:
        yield
    finally:
        _actor.reset(token)


def current_actor():
    """The signed-in user deleting right now, or None."""
    user = _actor.get()
    if callable(user):
        user = user()
    if user is None or not getattr(user, "is_authenticated", False) or user.pk is None:
        return None
    return user


@contextmanager
def restoring():
    token = _restoring.set(True)
    try:
        yield
    finally:
        _restoring.reset(token)


def is_restoring():
    return _restoring.get()


def was_trashed(instance):
    """True for an instance whose delete was kept in the trash: a file cleanup handler
    should leave its files, which a restore needs. They go when the item is deleted for
    good (trashcan.signals.purged)."""
    return getattr(instance, "_trashcan_trashed", False)
