"""Problem 8: sensitive data (docs/PLAN.md)."""

import pytest
from django.contrib.auth.models import User
from django.test import override_settings

import trashcan
from tests.testapp.models import Author, Comment, Post
from trashcan.checks import check_settings
from trashcan.models import TrashItem

pytestmark = pytest.mark.django_db

USERS = {"MODELS": ["auth.User", "testapp.Post"], "EXCLUDE_FIELDS": {"auth.User": ["password"]}}


@override_settings(TRASHCAN=USERS)
def test_an_excluded_field_is_never_stored():
    user = User.objects.create_user("ada", password="s3cret-value", email="ada@example.com")
    user.delete()

    (row,) = TrashItem.objects.get().snapshot["rows"]
    assert "password" not in row["fields"]
    assert row["fields"]["email"] == "ada@example.com"
    assert "s3cret" not in str(TrashItem.objects.get().snapshot)
    assert TrashItem.objects.get().snapshot["excluded"] == {"auth.user": ["password"]}


@override_settings(TRASHCAN=USERS)
def test_an_excluded_field_comes_back_as_its_default():
    user = User.objects.create_user("ada", password="s3cret-value")
    pk = user.pk
    user.delete()

    report = TrashItem.objects.get().check_restore()
    assert report.ok, report.problems
    trashcan.restore(TrashItem.objects.get())

    user = User.objects.get(pk=pk)
    assert user.username == "ada"
    assert not user.check_password("s3cret-value")  # they will need a new one


@override_settings(TRASHCAN=USERS)
def test_an_excluded_password_comes_back_unusable_with_a_warning():
    user = User.objects.create_user("ada", password="s3cret-value")
    pk = user.pk
    user.delete()

    report = TrashItem.objects.get().check_restore()
    assert [w.code for w in report.warnings] == ["field_excluded"]
    assert "new one" in report.warnings[0].message
    trashcan.restore(TrashItem.objects.get())

    user = User.objects.get(pk=pk)
    assert user.password.startswith("!")  # as set_unusable_password() leaves it
    assert not user.has_usable_password()


@override_settings(
    TRASHCAN={"MODELS": ["testapp.Post"], "EXCLUDE_FIELDS": {"testapp.Post": ["title"]}}
)
def test_another_excluded_field_comes_back_as_its_default_with_a_warning():
    post = Post.objects.create(title="Secret title", slug="kept")
    pk = post.pk
    post.delete()

    result = trashcan.restore(TrashItem.objects.get())

    assert [w.code for w in result.warnings] == ["field_excluded"]
    post = Post.objects.get(pk=pk)
    assert (post.title, post.slug) == ("", "kept")


def test_hard_delete_skips_the_trash_and_forgets_earlier_items():
    author = Author.objects.create(name="Ada")
    old = Post.objects.create(title="Old post", author=author)
    Comment.objects.create(post=old, body="by Ada")
    old.delete()  # an earlier item, whose post points to Ada
    Post.objects.create(title="Current post", author=author)
    unrelated = Post.objects.create(title="Someone else's")
    unrelated.delete()

    removed = trashcan.hard_delete(author)

    assert removed == 1
    assert not Author.objects.exists()
    assert not Post.objects.filter(title="Current post").exists()  # cascade, for good
    assert list(TrashItem.objects.values_list("label", flat=True)) == ["Someone else's"]


def test_forget_removes_the_items_of_something_already_deleted():
    post = Post.objects.create(title="Hello")
    pk = post.pk
    post.delete()
    Post.objects.create(title="Other").delete()

    assert trashcan.forget(Post, pk) == 1
    assert list(TrashItem.objects.values_list("label", flat=True)) == ["Other"]


@pytest.mark.parametrize(
    ("config", "error_id"),
    [
        ({"EXCLUDE_FIELDS": ["password"]}, "trashcan.E006"),
        ({"EXCLUDE_FIELDS": {"auth.Nope": ["password"]}}, "trashcan.E006"),
        ({"EXCLUDE_FIELDS": {"auth.User": ["pasword"]}}, "trashcan.E006"),
        ({"PURGE_FILES": "yes"}, "trashcan.E007"),
        ({"WARN_ROWS": 0}, "trashcan.E005"),
    ],
)
def test_mistakes_in_the_new_settings_are_reported(config, error_id):
    with override_settings(TRASHCAN=config):
        assert error_id in [error.id for error in check_settings()]
