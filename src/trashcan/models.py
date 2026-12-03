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

    class Meta:
        verbose_name = _("trash item")
        verbose_name_plural = _("trash items")
        ordering = ["-deleted_at", "-pk"]

    def __str__(self):
        return self.label

    def check_restore(self, *, with_parents=False):
        from trashcan.restoring import check_restore

        return check_restore(self, with_parents=with_parents)

    def restore(self, *, with_parents=False):
        from trashcan.restoring import restore

        return restore(self, with_parents=with_parents)
