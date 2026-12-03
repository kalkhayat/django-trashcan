from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class TrashcanConfig(AppConfig):
    name = "trashcan"
    verbose_name = _("Trash")
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from trashcan import capture, checks, files  # noqa: F401  (checks registers itself)

        capture.install()
        files.connect()
