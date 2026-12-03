"""Problem 18: several databases (docs/PLAN.md). tests/settings.py adds "other"."""

import logging

import pytest
from django.test import override_settings
from django.urls import reverse

import trashcan
from tests.testapp.models import Comment, Note, Post
from trashcan.checks import check_databases
from trashcan.models import TrashItem

pytestmark = pytest.mark.django_db(databases=["default", "other"])

CHANGELIST = reverse("admin:trashcan_trashitem_changelist")
NO_TRASH_ON_OTHER = ["tests.routers.NoTrashOnOther"]


def trashed_on_other(title="Elsewhere"):
    post = Post.objects.using("other").create(title=title)
    Comment.objects.using("other").create(post=post, body="x")
    note = Note.objects.using("other").create(post=post)
    pk = post.pk
    post.delete()
    return pk, note


def test_an_item_lives_in_the_database_of_its_rows():
    trashed_on_other()

    assert not TrashItem.objects.using("default").exists()
    item = TrashItem.objects.using("other").get()
    assert (item.database, item.row_count) == ("other", 2)
    assert item.snapshot["unlinked"][0]["model"] == "testapp.note"


def test_it_is_restored_into_that_database():
    pk, note = trashed_on_other()

    TrashItem.objects.using("other").get().restore()

    assert Post.objects.using("other").get(pk=pk).comments.count() == 1
    assert not Post.objects.using("default").exists()
    note.refresh_from_db(using="other")
    assert note.post_id == pk


def test_emptying_goes_through_every_database():
    import datetime as dt

    from django.utils import timezone

    trashed_on_other()
    Post.objects.create(title="Here").delete()
    old = timezone.now() - dt.timedelta(days=60)
    for alias in ("default", "other"):
        TrashItem.objects.using(alias).update(deleted_at=old)

    assert trashcan.empty_trash() == 2


@override_settings(DATABASE_ROUTERS=NO_TRASH_ON_OTHER)
def test_a_database_without_the_trash_table_deletes_for_good(caplog):
    with caplog.at_level(logging.WARNING, logger="trashcan"):
        trashed_on_other()

    assert not Post.objects.using("other").exists()
    assert not TrashItem.objects.using("default").exists()
    assert "trashcan.no_trash_in_database" in [r.getMessage() for r in caplog.records]


def test_the_check_names_a_database_without_the_trash_table():
    assert check_databases() == []
    with override_settings(DATABASE_ROUTERS=NO_TRASH_ON_OTHER):
        (warning,) = check_databases()
    assert warning.id == "trashcan.W002"
    assert "'other'" in warning.msg


def test_the_admin_switches_database_with_a_filter(admin_client):
    trashed_on_other("Elsewhere")
    Post.objects.create(title="Here").delete()

    here = admin_client.get(CHANGELIST)
    assert [i.label for i in here.context["cl"].queryset] == ["Here"]
    assert "database" in here.text  # the filter shows with several databases

    there = admin_client.get(CHANGELIST, {"database": "other"})
    assert [i.label for i in there.context["cl"].queryset] == ["Elsewhere"]


def test_an_item_of_another_database_opens_and_restores_from_the_admin(admin_client):
    pk, _note = trashed_on_other()
    item = TrashItem.objects.using("other").get()
    filters = {"_changelist_filters": "database=other"}

    page = admin_client.get(reverse("admin:trashcan_trashitem_change", args=[item.pk]), filters)
    assert page.status_code == 200
    assert "Elsewhere" in page.text
    assert "_changelist_filters=database%3Dother" in page.text  # the Restore link keeps it

    restore = reverse("admin:trashcan_trashitem_restore", args=[item.pk])
    done = admin_client.post(f"{restore}?_changelist_filters=database%3Dother", {"post": "yes"})
    assert done["Location"].endswith("?database=other")
    assert Post.objects.using("other").filter(pk=pk).exists()


def test_actions_work_on_the_filtered_database(admin_client):
    trashed_on_other()
    item = TrashItem.objects.using("other").get()

    admin_client.post(
        f"{CHANGELIST}?database=other",
        {"action": "delete_selected", "_selected_action": [item.pk], "post": "yes"},
    )

    assert not TrashItem.objects.using("other").exists()
