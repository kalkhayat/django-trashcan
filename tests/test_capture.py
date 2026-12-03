"""Problem 1: catching deletes (docs/PLAN.md, D3-D5)."""

import base64
import datetime as dt
import decimal
import uuid

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import models, transaction
from django.db.models.deletion import Collector
from django.db.models.signals import pre_delete

import trashcan
from tests.testapp.models import (
    Author,
    Category,
    Comment,
    Note,
    Payload,
    Place,
    Post,
    Restaurant,
    Tag,
)
from trashcan import capture
from trashcan.models import TrashItem

pytestmark = pytest.mark.django_db

HAS_DB_CASCADE = hasattr(models, "DB_CASCADE")


def rows(item):
    return {(row["model"], row["pk"]) for row in item.snapshot["rows"]}


def row(item, model, pk):
    return next(r for r in item.snapshot["rows"] if r["model"] == model and r["pk"] == pk)


def make_post(title="Hello", comments=2, author=None):
    post = Post.objects.create(title=title, author=author)
    for n in range(comments):
        Comment.objects.create(post=post, body=f"{title} {n}")
    return post


# --- one object -------------------------------------------------------------------------


def test_deleting_a_listed_object_keeps_it_and_its_cascade():
    post = make_post()
    post.tags.add(Tag.objects.create(name="news"))
    comment_pks = list(post.comments.values_list("pk", flat=True))
    pk = post.pk

    post.delete()

    item = TrashItem.objects.get()
    assert (item.model_label, item.object_id, item.label) == ("testapp.post", str(pk), "Hello")
    assert {("testapp.post", pk)} | {("testapp.comment", c) for c in comment_pks} <= rows(item)
    assert any(model == "testapp.post_tags" for model, _ in rows(item))  # the M2M link
    assert item.row_count == len(item.snapshot["rows"]) == 4
    assert row(item, "testapp.post", pk)["fields"]["title"] == "Hello"
    assert not Post.objects.exists()
    assert not Comment.objects.exists()


def test_set_null_rows_are_not_kept_as_deleted_rows():
    post = make_post(comments=0)
    note = Note.objects.create(post=post)

    post.delete()

    assert ("testapp.note", note.pk) not in rows(TrashItem.objects.get())
    note.refresh_from_db()
    assert note.post is None  # still unlinked as Django does (re-linking: problem 6)


def test_an_object_django_deletes_without_a_transaction_is_kept():
    # Nothing points to Payload and nothing listens: Django's single-object shortcut.
    payload = Payload.objects.create(amount=decimal.Decimal("1.50"))
    pk = payload.pk
    payload.delete()
    item = TrashItem.objects.get()
    assert (item.object_id, rows(item)) == (str(pk), {("testapp.payload", pk)})


def test_awkward_values_are_kept_as_json():
    when = dt.datetime(2026, 12, 3, 9, 30, tzinfo=dt.UTC)
    uid = uuid.uuid4()
    payload = Payload.objects.create(
        data=b"\x00\xffbytes",
        amount=decimal.Decimal("12.34"),
        uid=uid,
        meta={"a": [1, 2]},
        happened_at=when,
    )
    payload.delete()

    fields = TrashItem.objects.get().snapshot["rows"][0]["fields"]  # read back from the DB
    assert base64.b64decode(fields["data"]) == b"\x00\xffbytes"
    assert decimal.Decimal(fields["amount"]) == decimal.Decimal("12.34")
    assert fields["uid"] == str(uid)
    assert fields["meta"] == {"a": [1, 2]}
    assert Payload._meta.get_field("happened_at").to_python(fields["happened_at"]) == when


def test_multi_table_inheritance_keeps_both_rows():
    restaurant = Restaurant.objects.create(name="Luigi's", serves_pizza=True)
    pk = restaurant.pk  # Django clears obj.pk once it is deleted
    restaurant.delete()
    item = TrashItem.objects.get()
    assert rows(item) == {("testapp.restaurant", pk), ("testapp.place", pk)}


def test_deleting_an_unlisted_parent_row_keeps_its_listed_child():
    restaurant = Restaurant.objects.create(name="Luigi's")
    Place.objects.get(pk=restaurant.pk).delete()
    item = TrashItem.objects.get()
    assert item.model_label == "testapp.place"
    assert ("testapp.restaurant", restaurant.pk) in rows(item)


# --- unlisted roots (D4) ----------------------------------------------------------------


def test_an_unlisted_object_whose_cascade_reaches_listed_ones_is_kept_whole():
    author = Author.objects.create(name="Ada")
    first, second = make_post("One", 1, author), make_post("Two", 1, author)
    author_pk = author.pk

    author.delete()

    item = TrashItem.objects.get()
    assert (item.model_label, item.label) == ("testapp.author", "Ada")
    assert {
        ("testapp.author", author_pk),
        ("testapp.post", first.pk),
        ("testapp.post", second.pk),
    } <= rows(item)
    assert len([r for r in rows(item) if r[0] == "testapp.comment"]) == 2


def test_deleting_what_nothing_listed_depends_on_is_for_good():
    post = make_post(comments=0)
    tag = Tag.objects.create(name="news")
    post.tags.add(tag)
    tag.delete()  # removes a post_tags link, but no listed row
    Author.objects.create(name="Nobody").delete()
    assert not TrashItem.objects.exists()


# --- bulk deletes (D5) ------------------------------------------------------------------


def test_a_queryset_delete_makes_one_entry_per_object():
    posts = [make_post(f"P{n}", comments=1) for n in range(3)]

    Post.objects.all().delete()

    items = TrashItem.objects.order_by("object_id")
    assert [i.object_id for i in items] == [str(p.pk) for p in posts]
    for item, post in zip(items, posts, strict=True):
        assert {r[0] for r in rows(item)} == {"testapp.post", "testapp.comment"}
        assert row(item, "testapp.post", post.pk)["fields"]["title"] == post.title
    all_rows = [r for item in items for r in rows(item)]
    assert len(all_rows) == len(set(all_rows)) == 6  # every row once


def test_a_queryset_django_deletes_without_loading_is_split_too():
    first, second = Payload.objects.create(), Payload.objects.create()
    Payload.objects.all().delete()  # fast delete: no instances are loaded
    assert sorted(TrashItem.objects.values_list("object_id", flat=True)) == sorted(
        [str(first.pk), str(second.pk)]
    )


def test_a_child_deleted_with_its_parent_stays_in_the_parents_entry():
    parent = Category.objects.create(name="Parent")
    child = Category.objects.create(name="Child", parent=parent)

    Category.objects.filter(pk__in=[child.pk, parent.pk]).delete()

    item = TrashItem.objects.get()
    assert item.label == "Parent"
    assert rows(item) == {("testapp.category", parent.pk), ("testapp.category", child.pk)}


def test_an_unlisted_queryset_makes_entries_only_for_roots_that_reach_listed_rows():
    writer = Author.objects.create(name="Writer")
    make_post("Kept", 0, writer)
    Author.objects.create(name="Idle")

    Author.objects.all().delete()

    assert list(TrashItem.objects.values_list("label", flat=True)) == ["Writer"]


# --- transactions, bypass, the trash itself ---------------------------------------------


def test_a_rolled_back_delete_leaves_no_entry():
    post = make_post()
    pk = post.pk

    def delete_then_fail():
        with transaction.atomic():
            post.delete()
            raise RuntimeError

    with pytest.raises(RuntimeError):
        delete_then_fail()
    assert Post.objects.filter(pk=pk).exists()
    assert not TrashItem.objects.exists()


def test_bypass_deletes_for_good():
    post = make_post()
    with trashcan.bypass():
        post.delete()
    assert not TrashItem.objects.exists()
    make_post().delete()  # and only inside the block
    assert TrashItem.objects.count() == 1


def test_deleting_a_trash_item_is_not_trashed():
    make_post().delete()
    TrashItem.objects.get().delete()
    assert not TrashItem.objects.exists()


def test_a_delete_started_during_another_points_to_it():
    payload = Payload.objects.create()

    def delete_payload(sender, instance, **kwargs):
        Payload.objects.filter(pk=payload.pk).delete()

    pre_delete.connect(delete_payload, sender=Post)
    try:
        make_post().delete()
    finally:
        pre_delete.disconnect(delete_payload, sender=Post)

    outer = TrashItem.objects.get(model_label="testapp.post")
    inner = TrashItem.objects.get(model_label="testapp.payload")
    assert inner.parent == outer


# --- database-level on_delete (Django 6.1+) ---------------------------------------------


@pytest.mark.skipif(not HAS_DB_CASCADE, reason="database-level on_delete is Django 6.1+")
def test_rows_a_database_cascade_removes_are_kept():
    from tests.testapp.models import File, Folder

    folder = Folder.objects.create(name="Docs")
    files = [File.objects.create(folder=folder, name=f"f{n}") for n in range(2)]
    folder_pk = folder.pk

    folder.delete()

    item = TrashItem.objects.get()
    assert rows(item) == {("testapp.folder", folder_pk)} | {("testapp.file", f.pk) for f in files}
    assert not File.objects.exists()


@pytest.mark.skipif(not HAS_DB_CASCADE, reason="database-level on_delete is Django 6.1+")
def test_a_database_cascade_is_split_per_object():
    from tests.testapp.models import File, Folder

    a, b = Folder.objects.create(name="A"), Folder.objects.create(name="B")
    File.objects.create(folder=a, name="a1")
    File.objects.create(folder=b, name="b1")

    Folder.objects.all().delete()

    for item in TrashItem.objects.all():
        assert len(rows(item)) == 2


# --- installing -------------------------------------------------------------------------


def test_the_wrapper_is_installed_once():
    assert Collector.delete is capture.delete
    capture.install()
    assert Collector.delete is capture.delete


def test_a_changed_collector_stops_startup(monkeypatch):
    def delete(self, keep_parents):  # a future Django with another signature
        pass

    monkeypatch.setattr(capture, "_original_delete", delete)
    with pytest.raises(ImproperlyConfigured, match="does not support this version"):
        capture.check_collector()
