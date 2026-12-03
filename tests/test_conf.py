"""The TRASHCAN setting: which models are listed, and its checks."""

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.test import override_settings

from tests.testapp.models import Author, Payload, Post, Restaurant
from trashcan.checks import check_settings
from trashcan.conf import ModelOptions, Registry, get_registry
from trashcan.models import TrashItem


def test_exact_app_and_project_patterns_with_the_most_specific_options():
    registry = Registry(
        {
            "MODELS": {"*": {}, "testapp.*": {"keep_days": 3}, "testapp.Payload": {"keep_days": 7}},
            "EXCLUDE": [],
        }
    )
    assert registry.options_for(Payload) == ModelOptions(keep_days=7)
    assert registry.options_for(Post) == ModelOptions(keep_days=3)
    assert registry.options_for(User) == ModelOptions()


def test_a_list_of_labels_is_accepted():
    assert Registry({"MODELS": ["testapp.Post"]}).is_listed(Post)


def test_exclude_wins_and_defaults_leave_out_framework_tables():
    registry = Registry({"MODELS": ["*"]})
    assert not registry.is_listed(ContentType)
    assert not registry.is_listed(Permission)
    assert registry.is_listed(User)
    assert not Registry({"MODELS": ["*"], "EXCLUDE": ["testapp.*"]}).is_listed(Post)


def test_the_trash_and_auto_created_tables_are_never_listed():
    registry = Registry({"MODELS": ["*"], "EXCLUDE": []})
    assert not registry.is_listed(TrashItem)
    assert not registry.is_listed(Post.tags.through)


def test_a_proxy_or_child_follows_its_own_concrete_model():
    registry = Registry({"MODELS": ["testapp.Restaurant"]})
    assert registry.is_listed(Restaurant)
    assert not registry.is_listed(Author)


def test_changing_the_setting_resets_the_registry():
    assert get_registry().is_listed(Post)
    with override_settings(TRASHCAN={"MODELS": []}):
        assert not get_registry().is_listed(Post)
    assert get_registry().is_listed(Post)


@pytest.mark.parametrize(
    ("config", "error_id"),
    [
        ([], "trashcan.E001"),
        ({"MODELS": "testapp.Post"}, "trashcan.E001"),
        ({"MODELS": ["Post"]}, "trashcan.E002"),
        ({"MODELS": ["nope.Post"]}, "trashcan.E003"),
        ({"MODELS": ["testapp.Nope"]}, "trashcan.E003"),
        ({"MODELS": {"testapp.Post": {"keep": 1}}}, "trashcan.E004"),
        ({"MODELS": {"testapp.Post": {"keep_days": 0}}}, "trashcan.E005"),
        ({"KEEP_DAYS": "30"}, "trashcan.E005"),
        ({"EXCLUDE": ["nope.*"]}, "trashcan.E003"),
    ],
)
def test_mistakes_in_the_setting_are_reported(config, error_id):
    with override_settings(TRASHCAN=config):
        assert error_id in [error.id for error in check_settings()]


def test_the_test_setting_is_valid():
    assert check_settings() == []
