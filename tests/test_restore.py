"""Problems 10-13: restoring (docs/PLAN.md)."""

import datetime as dt
import decimal
import uuid

import pytest
from django.db import models
from django.db.models.signals import post_save

import trashcan
from tests.testapp.models import (
    Author,
    Category,
    Comment,
    Note,
    Payload,
    Pin,
    Place,
    Post,
    Restaurant,
    Tag,
)
from trashcan.models import TrashItem
from trashcan.signals import restored

pytestmark = pytest.mark.django_db

HAS_DB_CASCADE = hasattr(models, "DB_CASCADE")


def codes(problems):
    return [problem.code for problem in problems]


def only_item():
    return TrashItem.objects.get()


# --- round trips ------------------------------------------------------------------------


def test_a_post_comes_back_with_its_comments_tags_and_notes():
    tag = Tag.objects.create(name="news")
    post = Post.objects.create(title="Hello", slug="hello")
    post.tags.add(tag)
    comments = {Comment.objects.create(post=post, body=f"c{n}").pk for n in range(2)}
    note = Note.objects.create(post=post)
    pk = post.pk
    post.delete()

    result = trashcan.restore(only_item())

    post = Post.objects.get(pk=pk)
    assert (post.title, post.slug) == ("Hello", "hello")
    assert set(post.comments.values_list("pk", flat=True)) == comments
    assert list(post.tags.all()) == [tag]
    note.refresh_from_db()
    assert note.post_id == pk
    assert (result.rows, result.relinked, result.warnings) == (4, 1, [])
    assert not TrashItem.objects.exists()


def test_every_value_type_comes_back_as_it_was():
    when = dt.datetime(2026, 12, 3, 9, 30, 15, 123456, tzinfo=dt.UTC)
    uid = uuid.uuid4()
    payload = Payload.objects.create(
        data=b"\x00\xff",
        amount=decimal.Decimal("12.34"),
        uid=uid,
        meta={"a": [1, None]},
        happened_at=when,
    )
    pk = payload.pk
    payload.delete()

    only_item().restore()

    payload = Payload.objects.get(pk=pk)
    assert bytes(payload.data) == b"\x00\xff"
    assert payload.amount == decimal.Decimal("12.34")
    assert payload.uid == uid
    assert payload.meta == {"a": [1, None]}
    assert payload.happened_at == when


def test_multi_table_inheritance_comes_back_whole():
    restaurant = Restaurant.objects.create(name="Luigi's", serves_pizza=True)
    pk = restaurant.pk
    restaurant.delete()

    only_item().restore()

    restaurant = Restaurant.objects.get(pk=pk)
    assert (restaurant.name, restaurant.serves_pizza) == ("Luigi's", True)
    assert Place.objects.filter(pk=pk).exists()


def test_a_tree_comes_back_parents_first():
    root = Category.objects.create(name="Root")
    child = Category.objects.create(name="Child", parent=root)
    grandchild = Category.objects.create(name="Grandchild", parent=child)
    pks = [root.pk, child.pk, grandchild.pk]
    root.delete()

    only_item().restore()

    assert Category.objects.get(pk=pks[2]).parent.parent.pk == pks[0]


def test_an_unlisted_root_comes_back_with_everything():
    author = Author.objects.create(name="Ada")
    for title in ("One", "Two"):
        Comment.objects.create(post=Post.objects.create(title=title, author=author), body="x")
    author.delete()

    only_item().restore()

    author = Author.objects.get(name="Ada")
    assert sorted(author.posts.values_list("title", flat=True)) == ["One", "Two"]
    assert Comment.objects.count() == 2


def test_one_object_of_a_bulk_delete_can_come_back_alone():
    for title in ("One", "Two", "Three"):
        Post.objects.create(title=title)
    Post.objects.all().delete()

    TrashItem.objects.get(label="Two").restore()

    assert list(Post.objects.values_list("title", flat=True)) == ["Two"]
    assert TrashItem.objects.count() == 2


def test_set_default_rows_are_linked_back():
    post = Post.objects.create(title="Hello")
    pin = Pin.objects.create(post=post)
    pk = post.pk
    post.delete()

    only_item().restore()

    pin.refresh_from_db()
    assert pin.post_id == pk


# --- what a restore leaves alone ---------------------------------------------------------


def test_a_row_relinked_elsewhere_since_is_left_alone():
    post = Post.objects.create(title="Hello")
    note = Note.objects.create(post=post)
    post.delete()
    other = Post.objects.create(title="Other")
    Note.objects.filter(pk=note.pk).update(post=other)

    result = only_item().restore()

    note.refresh_from_db()
    assert note.post == other
    assert codes(result.warnings) == ["relink_skipped"]


def test_a_link_to_a_tag_deleted_since_is_left_out():
    post = Post.objects.create(title="Hello")
    kept, gone = Tag.objects.create(name="kept"), Tag.objects.create(name="gone")
    post.tags.add(kept, gone)
    pk = post.pk
    post.delete()
    gone.delete()

    report = only_item().check_restore()
    assert report.ok
    assert codes(report.warnings) == ["link_skipped"]

    only_item().restore()
    assert list(Post.objects.get(pk=pk).tags.all()) == [kept]


# --- refusing ---------------------------------------------------------------------------


def test_a_reused_id_stops_the_restore_and_writes_nothing():
    post = Post.objects.create(title="Hello")
    Comment.objects.create(post=post, body="x")
    pk = post.pk
    post.delete()
    Post.objects.create(pk=pk, title="Taken")

    with pytest.raises(trashcan.RestoreError) as error:
        only_item().restore()

    assert codes(error.value.problems) == ["pk_taken"]
    assert Post.objects.get(pk=pk).title == "Taken"
    assert not Comment.objects.exists()
    assert TrashItem.objects.exists()


def test_a_unique_value_taken_since_stops_the_restore():
    Post.objects.create(title="Old", slug="hello").delete()
    Post.objects.create(title="New", slug="hello")

    report = only_item().check_restore()

    assert codes(report.problems) == ["unique_taken"]
    assert "slug='hello'" in report.problems[0].message


def test_a_parent_that_no_longer_exists_stops_the_restore():
    author = Author.objects.create(name="Ada")
    Post.objects.create(title="Hello", author=author).delete()
    with trashcan.bypass():
        author.delete()

    assert codes(only_item().check_restore().problems) == ["parent_missing"]


def test_a_parent_in_the_trash_is_named_and_can_come_back_with_it():
    parent = Category.objects.create(name="Parent")
    child = Category.objects.create(name="Child", parent=parent)
    child_pk = child.pk
    child.delete()
    parent.delete()
    child_item = TrashItem.objects.get(label="Child")
    parent_item = TrashItem.objects.get(label="Parent")

    report = child_item.check_restore()
    assert codes(report.problems) == ["parent_in_trash"]
    assert f"item {parent_item.pk}" in report.problems[0].message

    result = child_item.restore(with_parents=True)

    assert {i.pk for i in result.items} == {child_item.pk, parent_item.pk}
    assert Category.objects.get(pk=child_pk).parent.name == "Parent"
    assert not TrashItem.objects.exists()


def test_a_restored_item_cannot_be_restored_twice():
    Post.objects.create(title="Hello").delete()
    item = only_item()
    item.restore()

    with pytest.raises(trashcan.RestoreError) as error:
        item.restore()
    assert codes(error.value.problems) == ["item_gone"]


def test_an_unknown_database_is_a_problem():
    Post.objects.create(title="Hello").delete()
    item = only_item()
    item.database = "elsewhere"
    with pytest.raises(trashcan.RestoreError) as error:
        item.restore()
    assert codes(error.value.problems) == ["database_missing"]


# --- the schema changed since -----------------------------------------------------------


def edit_rows(item, change):
    for row in item.snapshot["rows"]:
        change(row)
    item.save()
    return item


def test_a_column_removed_since_is_dropped_with_a_warning():
    post = Post.objects.create(title="Hello")
    pk = post.pk
    post.delete()
    item = edit_rows(only_item(), lambda row: row["fields"].update(subtitle="gone"))

    result = item.restore()

    assert Post.objects.get(pk=pk).title == "Hello"
    assert codes(result.warnings) == ["field_removed"]


def test_a_required_column_added_since_stops_the_restore():
    Post.objects.create(title="Hello").delete()
    item = edit_rows(only_item(), lambda row: row["fields"].pop("title"))
    assert codes(item.check_restore().problems) == ["field_required"]


def test_a_value_that_no_longer_converts_stops_the_restore():
    Payload.objects.create(amount=decimal.Decimal(1)).delete()
    item = edit_rows(only_item(), lambda row: row["fields"].update(amount="not a number"))
    assert codes(item.check_restore().problems) == ["value_invalid"]


def test_a_model_removed_since_stops_the_restore():
    Post.objects.create(title="Hello").delete()
    item = edit_rows(only_item(), lambda row: row.update(model="testapp.removed"))
    assert codes(item.check_restore().problems) == ["model_missing"]


# --- signals ----------------------------------------------------------------------------


def test_saves_are_raw_and_restored_is_sent():
    Post.objects.create(title="Hello").delete()
    item = only_item()
    saves, sent = [], []

    def on_save(sender, raw, **kwargs):
        saves.append(raw)

    def on_restored(sender, item, using, **kwargs):
        sent.append((item.label, using))

    post_save.connect(on_save, sender=Post)
    restored.connect(on_restored)
    try:
        item.restore()
    finally:
        post_save.disconnect(on_save, sender=Post)
        restored.disconnect(on_restored)

    assert saves == [True]
    assert sent == [("Hello", "default")]


def test_check_restore_writes_nothing():
    Post.objects.create(title="Hello").delete()
    only_item().check_restore()
    assert not Post.objects.exists()
    assert TrashItem.objects.exists()


# --- database-level on_delete (Django 6.1+) ---------------------------------------------


@pytest.mark.skipif(not HAS_DB_CASCADE, reason="database-level on_delete is Django 6.1+")
def test_a_database_cascade_comes_back_and_relinks():
    from tests.testapp.models import File, Folder, Shortcut

    folder = Folder.objects.create(name="Docs")
    File.objects.create(folder=folder, name="a")
    shortcut = Shortcut.objects.create(folder=folder)
    pk = folder.pk
    folder.delete()

    only_item().restore()

    assert Folder.objects.get(pk=pk).files.count() == 1
    shortcut.refresh_from_db()
    assert shortcut.folder_id == pk
