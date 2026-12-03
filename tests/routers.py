class NoTrashOnOther:
    """Keeps the trash table out of the "other" database."""

    def allow_migrate(self, db, app_label, **hints):
        if db == "other" and app_label == "trashcan":
            return False
        return None
