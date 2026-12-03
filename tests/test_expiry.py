"""Problem 16: emptying the trash (docs/PLAN.md)."""

import datetime as dt
from io import StringIO

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import formats, timezone

import trashcan
from tests.testapp.models import Author, Payload, Post
from trashcan.models import TrashItem
from trashcan.tasks import empty_trash as empty_trash_task

pytestmark = pytest.mark.django_db(databases=["default", "other"])  # empty_trash visits both

# tests/settings.py: Payload keeps 7 days; everything else the default 30.


def trashed(obj, days_ago):
    obj.delete()
    item = TrashItem.objects.latest("pk")
    item.deleted_at = timezone.now() - dt.timedelta(days=days_ago)
    item.save()
    return item


def labels():
    return sorted(TrashItem.objects.values_list("label", flat=True))


def test_items_older_than_keep_days_go_and_the_rest_stay():
    trashed(Post.objects.create(title="Old"), days_ago=31)
    trashed(Post.objects.create(title="Recent"), days_ago=29)

    assert trashcan.empty_trash() == 1
    assert labels() == ["Recent"]


def test_a_models_own_keep_days_wins():
    trashed(Payload.objects.create(), days_ago=8)
    trashed(Post.objects.create(title="Post"), days_ago=8)

    trashcan.empty_trash()
    assert labels() == ["Post"]


def test_an_unlisted_root_uses_the_global_keep_days():
    author = Author.objects.create(name="Ada")
    Post.objects.create(title="Hello", author=author)
    item = trashed(author, days_ago=10)
    assert item.expires_at == item.deleted_at + dt.timedelta(days=30)


def test_changing_the_setting_applies_to_items_already_in_the_trash():
    trashed(Post.objects.create(title="Post"), days_ago=5)
    with override_settings(TRASHCAN={"MODELS": ["testapp.Post"], "KEEP_DAYS": 3}):
        assert trashcan.empty_trash() == 1


def test_keep_days_none_keeps_items_until_deleted_by_hand():
    item = trashed(Post.objects.create(title="Post"), days_ago=10_000)
    with override_settings(TRASHCAN={"MODELS": ["testapp.Post"], "KEEP_DAYS": None}):
        assert item.expires_at is None
        assert trashcan.empty_trash() == 0
    assert TrashItem.objects.exists()


def test_a_dry_run_counts_and_deletes_nothing():
    trashed(Post.objects.create(title="Old"), days_ago=31)
    assert trashcan.empty_trash(dry_run=True) == 1
    assert TrashItem.objects.exists()


def test_the_management_command():
    trashed(Post.objects.create(title="Old"), days_ago=31)
    trashed(Post.objects.create(title="Older"), days_ago=40)

    out = StringIO()
    call_command("trashcan_empty", "--dry-run", stdout=out)
    assert out.getvalue().strip() == "2 trash items would be deleted."

    out = StringIO()
    call_command("trashcan_empty", stdout=out)
    assert out.getvalue().strip() == "2 trash items deleted for good."
    assert not TrashItem.objects.exists()


def test_the_task_empties_the_trash_without_celery():
    trashed(Post.objects.create(title="Old"), days_ago=31)
    assert empty_trash_task() == 1


def test_the_admin_shows_when_an_item_goes(admin_client):
    item = trashed(Post.objects.create(title="Post"), days_ago=0)
    page = admin_client.get(reverse("admin:trashcan_trashitem_changelist"))
    assert "Deleted for good on" in page.text
    assert formats.date_format(timezone.localtime(item.expires_at), "DATE_FORMAT") in page.text
