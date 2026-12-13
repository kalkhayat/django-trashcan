"""EXCLUDE: rows of excluded models are left out of trash items (docs/PLAN.md, D25)."""

import pytest
from django.contrib.auth.models import User
from django.test import override_settings

import trashcan
from tests.testapp.models import Author, Comment, Place, Post, Restaurant, Tag
from trashcan.conf import Registry
from trashcan.models import TrashItem

pytestmark = pytest.mark.django_db


def models_in(item):
    return sorted({row["model"] for row in item.snapshot["rows"]})


@override_settings(TRASHCAN={"MODELS": ["testapp.Post"], "EXCLUDE": ["testapp.Comment"]})
def test_rows_of_an_excluded_model_are_left_out_and_counted():
    post = Post.objects.create(title="Hello")
    post.tags.add(Tag.objects.create(name="t"))
    Comment.objects.create(post=post, body="a")
    Comment.objects.create(post=post, body="b")
    pk = post.pk
    post.delete()

    item = TrashItem.objects.get()
    assert models_in(item) == ["testapp.post", "testapp.post_tags"]
    assert item.snapshot["left_out"] == {"testapp.comment": 2}
    assert item.row_count == 2
    assert not Comment.objects.exists()  # deleted for good

    report = item.check_restore()
    assert report.ok, report.problems
    assert [w.code for w in report.warnings] == ["rows_left_out"]
    assert "2 testapp.comment rows" in report.warnings[0].message
    trashcan.restore(item)
    restored = Post.objects.get(pk=pk)
    assert restored.tags.count() == 1
    assert not restored.comments.exists()


@override_settings(TRASHCAN={"MODELS": ["testapp.Author"], "EXCLUDE": ["testapp.Post"]})
def test_rows_deleted_because_of_an_excluded_row_go_with_it():
    author = Author.objects.create(name="Ada")
    post = Post.objects.create(title="Hello", author=author)
    Comment.objects.create(post=post, body="a")  # unlisted, below an excluded post
    pk = author.pk
    author.delete()

    item = TrashItem.objects.get()
    assert models_in(item) == ["testapp.author"]
    assert item.snapshot["left_out"] == {"testapp.comment": 1, "testapp.post": 1}
    trashcan.restore(item)
    assert Author.objects.filter(pk=pk).exists()
    assert not Post.objects.exists()


@override_settings(TRASHCAN={"MODELS": ["testapp.Comment"], "EXCLUDE": ["testapp.Post"]})
def test_an_excluded_row_a_listed_row_needs_is_kept():
    post = Post.objects.create(title="Hello")
    Comment.objects.create(post=post, body="a")
    pk = post.pk
    post.delete()

    item = TrashItem.objects.get()
    assert models_in(item) == ["testapp.comment", "testapp.post"]
    assert item.snapshot["left_out"] == {}
    trashcan.restore(item)
    assert Post.objects.get(pk=pk).comments.count() == 1


@override_settings(TRASHCAN={"MODELS": ["testapp.Restaurant"], "EXCLUDE": ["testapp.Place"]})
def test_a_multi_table_parent_row_follows_its_child():
    restaurant = Restaurant.objects.create(name="Pizza place", serves_pizza=True)
    Place.objects.create(name="Plain place")  # excluded, and not part of this delete
    pk = restaurant.pk
    restaurant.delete()

    item = TrashItem.objects.get()
    assert models_in(item) == ["testapp.place", "testapp.restaurant"]
    trashcan.restore(item)
    assert Restaurant.objects.get(pk=pk).name == "Pizza place"


@override_settings(TRASHCAN={"MODELS": ["testapp.Post"], "EXCLUDE": []})
def test_unlisted_models_are_still_kept_in_a_listed_cascade():
    post = Post.objects.create(title="Hello")
    Comment.objects.create(post=post, body="a")
    post.delete()

    item = TrashItem.objects.get()
    assert models_in(item) == ["testapp.comment", "testapp.post"]
    assert item.snapshot["left_out"] == {}


def test_excluded_is_not_the_same_as_unlisted():
    registry = Registry({"MODELS": ["testapp.Post"], "EXCLUDE": ["testapp.Comment", "auth.*"]})
    assert registry.is_excluded(Comment)
    assert registry.is_excluded(User)
    assert not registry.is_excluded(Author)  # unlisted only
    assert not registry.is_excluded(Post.tags.through)
    assert not registry.is_excluded(User.groups.through)  # auto-created: never excluded
