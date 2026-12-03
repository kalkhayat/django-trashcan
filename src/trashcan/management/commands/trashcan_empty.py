from django.core.management.base import BaseCommand

from trashcan.purge import empty_trash


class Command(BaseCommand):
    help = (
        "Delete for good the trash items kept longer than KEEP_DAYS (or their model's keep_days)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--database", help="Only this database (default: every one with a trash)."
        )
        parser.add_argument("--dry-run", action="store_true", help="Count, but delete nothing.")

    def handle(self, *args, database=None, dry_run=False, **options):
        count = empty_trash(using=database, dry_run=dry_run)
        verb = "would be deleted" if dry_run else "deleted for good"
        self.stdout.write(f"{count} trash item{'s' if count != 1 else ''} {verb}.")
