"""Problem 6: rows a delete unlinks instead of deleting (docs/PLAN.md)."""

import pytest
from django.db import models

from tests.testapp.models import Author, Mention, Note, Pin, Post
from trashcan.models import TrashItem

pytestmark = pytest.mark.django_db

HAS_DB_CASCADE = hasattr(models, "DB_CASCADE")


def unlinked(item):
    item.refresh_from_db()  # as stored, after the JSON round trip
    return item.snapshot["unlinked"]


def test_a_set_null_row_is_recorded_with_what_it_pointed_to():
    post = Post.objects.create(title="Hello")
    note = Note.objects.create(post=post)
    pk = post.pk

    post.delete()

    assert unlinked(TrashItem.objects.get()) == [
        {"model": "testapp.note", "pk": note.pk, "field": "post_id", "was": pk, "set_to": None}
    ]
    note.refresh_from_db()
    assert note.post_id is None  # Django still unlinks it; a restore links it again


def test_set_default_records_the_default_it_was_given():
    post = Post.objects.create(title="Hello")
    pin = Pin.objects.create(post=post)
    pk = post.pk

    post.delete()

    default = Post.objects.get(slug="default")
    (entry,) = unlinked(TrashItem.objects.get())
    assert (entry["pk"], entry["was"], entry["set_to"]) == (pin.pk, pk, default.pk)


def test_a_relation_by_slug_keeps_the_slug_it_pointed_to():
    post = Post.objects.create(title="Hello", slug="hello")
    mention = Mention.objects.create(post=post)

    post.delete()

    assert unlinked(TrashItem.objects.get()) == [
        {
            "model": "testapp.mention",
            "pk": mention.pk,
            "field": "post_id",
            "was": "hello",
            "set_to": None,
        }
    ]


def test_each_entry_of_a_bulk_delete_keeps_its_own_unlinked_rows():
    first = Post.objects.create(title="One", slug="one")
    second = Post.objects.create(title="Two", slug="two")
    first_note, second_note = Note.objects.create(post=first), Note.objects.create(post=second)
    mention = Mention.objects.create(post=second)

    Post.objects.all().delete()

    by_root = {item.label: unlinked(item) for item in TrashItem.objects.all()}
    assert [(u["model"], u["pk"]) for u in by_root["One"]] == [("testapp.note", first_note.pk)]
    assert [(u["model"], u["pk"]) for u in by_root["Two"]] == [
        ("testapp.mention", mention.pk),
        ("testapp.note", second_note.pk),
    ]


def test_a_row_deleted_in_the_same_cascade_is_not_also_unlinked():
    author = Author.objects.create(name="Ada")
    post = Post.objects.create(title="Hello", author=author)
    note = Note.objects.create(post=post, author=author)  # deleted with the author

    author.delete()

    item = TrashItem.objects.get()
    assert unlinked(item) == []
    assert ("testapp.note", note.pk) in {(r["model"], r["pk"]) for r in item.snapshot["rows"]}


def test_a_delete_that_unlinks_nothing_records_nothing():
    Post.objects.create(title="Alone").delete()
    assert unlinked(TrashItem.objects.get()) == []


@pytest.mark.skipif(not HAS_DB_CASCADE, reason="database-level on_delete is Django 6.1+")
def test_rows_the_database_sets_to_null_are_recorded():
    from tests.testapp.models import Folder, Shortcut

    folder = Folder.objects.create(name="Docs")
    shortcut = Shortcut.objects.create(folder=folder)
    pk = folder.pk

    folder.delete()

    assert unlinked(TrashItem.objects.get()) == [
        {
            "model": "testapp.shortcut",
            "pk": shortcut.pk,
            "field": "folder_id",
            "was": pk,
            "set_to": None,
        }
    ]
    shortcut.refresh_from_db()
    assert shortcut.folder_id is None


@pytest.mark.skipif(not HAS_DB_CASCADE, reason="database-level on_delete is Django 6.1+")
def test_database_unlinks_are_split_per_object_too():
    from tests.testapp.models import Folder, Shortcut

    a, b = Folder.objects.create(name="A"), Folder.objects.create(name="B")
    sa, sb = Shortcut.objects.create(folder=a), Shortcut.objects.create(folder=b)

    Folder.objects.all().delete()

    by_root = {item.label: [u["pk"] for u in unlinked(item)] for item in TrashItem.objects.all()}
    assert by_root == {"A": [sa.pk], "B": [sb.pk]}
