"""Problem 17: large deletes (docs/PLAN.md)."""

import logging

import pytest
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from tests.testapp.models import Comment, Label, Post
from trashcan import capture
from trashcan.models import TrashItem

pytestmark = pytest.mark.django_db


def make_posts(count, prefix="p"):
    for n in range(count):
        post = Post.objects.create(title=f"{prefix}{n}")
        Comment.objects.create(post=post, body="a")
        Comment.objects.create(post=post, body="b")


def queries_to_delete(count, prefix):
    make_posts(count, prefix)
    with CaptureQueriesContext(connection) as queries:
        Post.objects.filter(title__startswith=prefix).delete()
    return len(queries)


def test_splitting_a_bulk_delete_costs_one_insert_per_object_not_a_collection(monkeypatch):
    monkeypatch.setattr(capture, "_group_by_collecting", None)  # must not be needed
    small, large = queries_to_delete(10, "s"), queries_to_delete(40, "l")
    # Each extra object adds its trash item's insert, and nothing else.
    assert large - small <= 30 + 2


def test_rows_linked_only_by_a_generic_relation_still_go_with_their_object(monkeypatch):
    slow = []
    original = capture._group_by_collecting
    monkeypatch.setattr(
        capture, "_group_by_collecting", lambda *args: slow.append(1) or original(*args)
    )
    for title in ("One", "Two"):
        post = Post.objects.create(title=title)
        Label.objects.create(target=post, text=f"{title} label")

    Post.objects.all().delete()  # labels are linked by content type + id, not a foreign key

    assert slow == [1]  # the fallback ran
    for item in TrashItem.objects.all():
        labels = [
            r["fields"]["text"] for r in item.snapshot["rows"] if r["model"] == "testapp.label"
        ]
        assert labels == [f"{item.label} label"]


def test_a_generic_relation_comes_back_on_restore():
    post = Post.objects.create(title="Hello")
    Label.objects.create(target=post, text="kept")
    pk = post.pk
    post.delete()

    TrashItem.objects.get().restore()

    assert [label.text for label in Post.objects.get(pk=pk).labels.all()] == ["kept"]


def test_a_very_large_item_is_logged(caplog):
    with override_settings(TRASHCAN={"MODELS": ["testapp.Post"], "WARN_ROWS": 3}):
        make_posts(1, "big")  # 1 post + 2 comments = 3 rows: not over
        make_posts(1, "huge")
        Comment.objects.create(post=Post.objects.get(title="huge0"), body="c")  # 4 rows
        with caplog.at_level(logging.WARNING, logger="trashcan"):
            Post.objects.all().delete()

    large = [r for r in caplog.records if r.getMessage() == "trashcan.large_item"]
    assert [r.rows for r in large] == [4]
