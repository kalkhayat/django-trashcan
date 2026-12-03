import datetime

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from trashcan.serialization import SnapshotEncoder


class TrashItem(models.Model):
    """One delete of one root object, with every row that went with it.

    The root's model is kept as a label rather than a content type, so an entry outlives
    the model it came from (and stale content types can be cleaned up freely).
    """

    model_label = models.CharField(_("model"), max_length=255, db_index=True)
    object_id = models.CharField(_("object id"), max_length=255)
    label = models.CharField(_("label"), max_length=255)
    snapshot = models.JSONField(_("snapshot"), encoder=SnapshotEncoder)
    row_count = models.PositiveIntegerField(_("rows"))
    database = models.CharField(_("database"), max_length=100)
    parent = models.ForeignKey(
        "self",
        verbose_name=_("deleted during"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="children",
    )
    deleted_at = models.DateTimeField(_("deleted at"), default=timezone.now, db_index=True)
    # No database constraint: the trash may live in another database than the users.
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("deleted by"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_constraint=False,
        related_name="+",
    )
    # Who it was, kept when that user is deleted too.
    deleted_by_name = models.CharField(_("deleted by (name)"), max_length=255, blank=True)

    class Meta:
        verbose_name = _("trash item")
        verbose_name_plural = _("trash items")
        ordering = ["-deleted_at", "-pk"]
        # Nothing is added or edited by hand: see it, restore it, delete it for good.
        default_permissions = ("view", "delete")
        permissions = [("restore_trashitem", _("Can restore trash items"))]

    def __str__(self):
        return self.label

    @property
    def expires_at(self):
        """When the trash is emptied of this item, or None if it is kept for ever."""
        from trashcan.conf import get_registry

        days = get_registry().keep_days_for(self.model_label)
        return None if days is None else self.deleted_at + datetime.timedelta(days=days)

    @property
    def model(self):
        """The root's model class, or None if it no longer exists."""
        from django.apps import apps

        try:
            return apps.get_model(self.model_label)
        except LookupError:
            return None

    @property
    def model_name(self):
        model = self.model
        return str(model._meta.verbose_name).capitalize() if model else self.model_label

    def check_restore(self, *, with_parents=False):
        from trashcan.restoring import check_restore

        return check_restore(self, with_parents=with_parents)

    def restore(self, *, with_parents=False):
        from trashcan.restoring import restore

        return restore(self, with_parents=with_parents)
