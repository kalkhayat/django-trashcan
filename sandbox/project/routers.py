ARCHIVED = {"archiveentry", "archivenote"}


class ArchiveRouter:
    """ArchiveEntry and ArchiveNote live in the "archive" database; so do the trash
    items of their deletes. Every app is migrated to both databases."""

    def db_for_read(self, model, **hints):
        if model._meta.app_label == "shop" and model._meta.model_name in ARCHIVED:
            return "archive"
        return None

    db_for_write = db_for_read
