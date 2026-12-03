"""A Celery task, for projects that use Celery:

    CELERY_BEAT_SCHEDULE = {
        "empty-trash": {"task": "trashcan.empty_trash", "schedule": 60 * 60},
    }

Without Celery, run `manage.py trashcan_empty` from cron instead.
"""

from trashcan.purge import empty_trash as _empty_trash


def _run():
    return _empty_trash()


try:
    from celery import shared_task
except ImportError:  # Celery is optional
    empty_trash = _run
else:
    empty_trash = shared_task(name="trashcan.empty_trash")(_run)
