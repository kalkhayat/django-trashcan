"""Problem 9: stored files (docs/PLAN.md). django-cleanup is installed in the tests."""

import pytest
from django.core.files.base import ContentFile
from django.test import override_settings

import trashcan
from tests.testapp.models import Document
from trashcan.models import TrashItem
from trashcan.signals import purged

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "other"])  # on commit


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def document(title="Report", content=b"hello"):
    doc = Document(title=title)
    doc.file.save(f"{title}.txt", ContentFile(content), save=True)
    return doc


def exists(media, name):
    return (media / name).exists()


def test_a_trashed_rows_file_is_kept(media):
    doc = document()
    name = doc.file.name

    doc.delete()  # django-cleanup would delete the file on commit

    assert exists(media, name)
    assert TrashItem.objects.get().snapshot["rows"][0]["fields"]["file"] == name


def test_a_file_deleted_for_good_still_goes_with_django_cleanup(media):
    doc = document()
    name = doc.file.name
    with trashcan.bypass():
        doc.delete()
    assert not exists(media, name)


def test_a_restored_row_has_its_file(media):
    doc = document()
    pk, name = doc.pk, doc.file.name
    doc.delete()

    TrashItem.objects.get().restore()

    assert Document.objects.get(pk=pk).file.read() == b"hello"
    assert exists(media, name)


def test_files_stay_when_an_item_is_purged_unless_purge_files_is_on(media):
    doc = document()
    name = doc.file.name
    doc.delete()

    TrashItem.objects.get().delete()
    assert exists(media, name)  # Django's own rule: files are never deleted by default


def test_purge_files_deletes_the_files_of_items_deleted_for_good(media):
    first, second = document("first"), document("second")
    names = [first.file.name, second.file.name]
    first.delete()
    second.delete()

    with override_settings(TRASHCAN={"MODELS": ["testapp.Document"], "PURGE_FILES": True}):
        TrashItem.objects.all().delete()

    assert not any(exists(media, name) for name in names)


def test_purge_files_keeps_a_file_a_live_row_still_uses(media):
    doc = document()
    name = doc.file.name
    doc.delete()
    Document.objects.create(title="Copy", file=name)  # shares the stored file

    with override_settings(TRASHCAN={"MODELS": ["testapp.Document"], "PURGE_FILES": True}):
        TrashItem.objects.get().delete()

    assert exists(media, name)


def test_purge_files_leaves_restored_files_alone(media):
    doc = document()
    name = doc.file.name
    doc.delete()
    with override_settings(TRASHCAN={"MODELS": ["testapp.Document"], "PURGE_FILES": True}):
        TrashItem.objects.get().restore()
    assert exists(media, name)


def test_purged_lists_the_files_after_commit(media):
    doc = document()
    name = doc.file.name
    doc.delete()
    sent = []

    def on_purged(sender, item, using, files, **kwargs):
        sent.append((item.label, [(field.name, n) for field, n in files]))

    purged.connect(on_purged)
    try:
        TrashItem.objects.get().delete()
    finally:
        purged.disconnect(on_purged)

    assert sent == [("Report", [("file", name)])]


def test_emptying_the_trash_purges_files(media):
    import datetime as dt

    from django.utils import timezone

    doc = document()
    name = doc.file.name
    doc.delete()
    TrashItem.objects.update(deleted_at=timezone.now() - dt.timedelta(days=60))

    with override_settings(
        TRASHCAN={"MODELS": ["testapp.Document"], "PURGE_FILES": True, "KEEP_DAYS": 30}
    ):
        assert trashcan.empty_trash() == 1

    assert not exists(media, name)


def test_was_trashed_tells_your_own_handlers():
    from django.db.models.signals import post_delete

    seen = []

    def handler(sender, instance, **kwargs):
        seen.append(trashcan.was_trashed(instance))

    post_delete.connect(handler, sender=Document)
    try:
        Document.objects.create(title="kept", file="a.txt").delete()
        with trashcan.bypass():
            Document.objects.create(title="gone", file="b.txt").delete()
    finally:
        post_delete.disconnect(handler, sender=Document)

    assert seen == [True, False]
