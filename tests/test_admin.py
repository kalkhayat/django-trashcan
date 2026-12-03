"""Problems 7, 14 and 15: who deleted it, the admin page, permissions (docs/PLAN.md)."""

import asyncio
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser, Permission
from django.test import override_settings
from django.urls import reverse

import trashcan
from tests.testapp.models import Category, Comment, Payload, Post
from trashcan.checks import check_middleware
from trashcan.context import current_actor
from trashcan.middleware import TrashcanMiddleware
from trashcan.models import TrashItem

pytestmark = pytest.mark.django_db

CHANGELIST = reverse("admin:trashcan_trashitem_changelist")


def change_url(item):
    return reverse("admin:trashcan_trashitem_change", args=[item.pk])


def restore_url(item):
    return reverse("admin:trashcan_trashitem_restore", args=[item.pk])


def actions_of(response):
    form = response.context["action_form"]  # None when the user has no action at all
    return [name for name, _label in form.fields["action"].choices] if form else []


def messages_of(response):
    return [str(m) for m in response.context["messages"]]


@pytest.fixture
def staff(django_user_model, client):
    def make(*codenames):
        user = django_user_model.objects.create_user("staff", password="x", is_staff=True)
        user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
        client.force_login(user)
        return user

    return make


def trashed_post(title="Hello", comments=2, **kwargs):
    post = Post.objects.create(title=title, **kwargs)
    for n in range(comments):
        Comment.objects.create(post=post, body=f"{title} {n}")
    post.delete()
    return TrashItem.objects.get(label=title)


# --- who deleted it (problem 7) ---------------------------------------------------------


def test_deleting_in_the_admin_records_who_did_it(admin_client, admin_user):
    post = Post.objects.create(title="Hello")
    url = reverse("admin:testapp_post_delete", args=[post.pk])
    admin_client.post(url, {"post": "yes"})

    item = TrashItem.objects.get()
    assert (item.deleted_by, item.deleted_by_name) == (admin_user, admin_user.username)


def test_actor_names_who_deletes_outside_a_request(admin_user):
    with trashcan.actor(admin_user):
        Post.objects.create(title="Scripted").delete()
    Post.objects.create(title="Nobody").delete()

    assert TrashItem.objects.get(label="Scripted").deleted_by == admin_user
    nobody = TrashItem.objects.get(label="Nobody")
    assert (nobody.deleted_by, nobody.deleted_by_name) == (None, "")


def test_an_anonymous_user_is_no_one():
    with trashcan.actor(AnonymousUser()):
        assert current_actor() is None


def test_the_middleware_works_for_async_requests():
    user = SimpleNamespace(is_authenticated=True, pk=7)

    async def get_response(request):
        return current_actor()

    middleware = TrashcanMiddleware(get_response)
    assert asyncio.run(middleware(SimpleNamespace(user=user))) is user


def test_a_missing_middleware_is_reported():
    with override_settings(MIDDLEWARE=[]):
        assert [w.id for w in check_middleware()] == ["trashcan.W001"]
    assert check_middleware() == []


def test_a_deleted_user_keeps_their_name_on_the_items(admin_user):
    with trashcan.actor(admin_user):
        Post.objects.create(title="Hello").delete()
    admin_user.delete()

    item = TrashItem.objects.get(label="Hello")
    assert (item.deleted_by_id, item.deleted_by_name) == (None, "admin")


# --- the trash page (problem 14) --------------------------------------------------------


def test_the_trash_lists_items_and_filters_by_model(admin_client):
    trashed_post()
    Payload.objects.create().delete()

    everything = admin_client.get(CHANGELIST)
    assert everything.status_code == 200
    assert "Hello" in everything.text
    assert "Payload" in everything.text

    posts = admin_client.get(CHANGELIST, {"model": "testapp.post"})
    assert list(posts.context["cl"].queryset) == [TrashItem.objects.get(label="Hello")]


def test_an_items_page_shows_its_rows_and_whether_it_can_come_back(admin_client):
    item = trashed_post(slug="hello")

    page = admin_client.get(change_url(item))
    assert page.status_code == 200
    assert "Comments (2)" in page.text
    assert "Hello 0" in page.text
    assert "Yes." in page.text

    Post.objects.create(title="New", slug="hello")
    page = admin_client.get(change_url(item))
    assert "Not now:" in page.text
    assert "slug=&#x27;hello&#x27;" in page.text


def test_nothing_is_added_or_edited_by_hand(admin_client):
    item = trashed_post()
    assert admin_client.get(reverse("admin:trashcan_trashitem_add")).status_code == 403
    page = admin_client.get(change_url(item))
    assert 'type="submit" value="Save"' not in page.text


# --- restoring --------------------------------------------------------------------------


def test_the_restore_action_asks_then_restores(admin_client):
    item = trashed_post()
    data = {"action": "restore_selected", "_selected_action": [item.pk]}

    confirm = admin_client.post(CHANGELIST, data)
    assert "Can be restored." in confirm.text
    assert Post.objects.count() == 0

    done = admin_client.post(CHANGELIST, {**data, "post": "yes"}, follow=True)
    assert Post.objects.get().title == "Hello"
    assert "1 item restored." in messages_of(done)
    assert not TrashItem.objects.exists()


def test_items_that_cannot_come_back_are_reported_and_the_rest_restored(admin_client):
    good = trashed_post("Good", comments=0)
    bad = trashed_post("Bad", comments=0, slug="bad")
    Post.objects.create(title="Taken", slug="bad")

    done = admin_client.post(
        CHANGELIST,
        {"action": "restore_selected", "_selected_action": [good.pk, bad.pk], "post": "yes"},
        follow=True,
    )

    assert Post.objects.filter(title="Good").exists()
    assert TrashItem.objects.get() == bad
    text = " ".join(messages_of(done))
    assert "“Bad” was not restored" in text
    assert "1 item restored." in text


def test_one_item_with_the_items_it_needs(admin_client):
    parent = Category.objects.create(name="Parent")
    child = Category.objects.create(name="Child", parent=parent)
    child.delete()
    parent.delete()
    item = TrashItem.objects.get(label="Child")

    page = admin_client.get(restore_url(item))
    assert "is in the trash too" in page.text
    assert "Restore it with the items it needs" in page.text

    done = admin_client.post(restore_url(item), {"with_parents": "1", "post": "yes"}, follow=True)
    assert "2 items restored." in messages_of(done)
    assert Category.objects.get(name="Child").parent.name == "Parent"


def test_delete_for_good(admin_client):
    item = trashed_post()
    admin_client.post(
        CHANGELIST, {"action": "delete_selected", "_selected_action": [item.pk], "post": "yes"}
    )
    assert not TrashItem.objects.exists()
    assert not Post.objects.exists()


# --- permissions (problem 15) -----------------------------------------------------------


def test_the_trash_needs_its_view_permission(client, staff):
    staff("delete_post")
    assert client.get(CHANGELIST).status_code == 403


def test_staff_only_see_items_of_models_they_may_delete(client, staff):
    trashed_post()
    Payload.objects.create().delete()
    staff("view_trashitem", "delete_post")

    labels = [item.label for item in client.get(CHANGELIST).context["cl"].queryset]
    assert labels == ["Hello"]
    payload_item = TrashItem.objects.get(model_label="testapp.payload")
    assert client.get(change_url(payload_item)).status_code == 302  # not found for them


def test_restoring_needs_the_restore_permission(client, staff):
    item = trashed_post()
    staff("view_trashitem", "delete_post")

    assert "restore_selected" not in actions_of(client.get(CHANGELIST))
    assert client.get(restore_url(item)).status_code == 403
    assert ">Restore<" not in client.get(change_url(item)).text


def test_with_the_restore_permission_staff_can_restore(client, staff):
    item = trashed_post()
    staff("view_trashitem", "restore_trashitem", "delete_post")

    assert ">Restore<" in client.get(change_url(item)).text
    client.post(restore_url(item), {"post": "yes"})
    assert Post.objects.filter(title="Hello").exists()


def test_deleting_for_good_needs_the_delete_permission(client, staff):
    trashed_post()
    staff("view_trashitem", "restore_trashitem", "delete_post")
    actions = actions_of(client.get(CHANGELIST))
    assert "restore_selected" in actions
    assert "delete_selected" not in actions
