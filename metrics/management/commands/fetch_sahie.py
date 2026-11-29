from django.core.management.base import BaseCommand

from metrics.sources import fetchers


class Command(BaseCommand):
    help = (
        "Download raw files: Census SAHIE state estimates 2012-2024 "
        "(reduced to state rows)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--force", action="store_true", help="re-download cached files"
        )

    def handle(self, *args, **opts):
        files = fetchers.fetch_sahie(force=opts["force"], log=self.stdout.write)
        self.stdout.write(self.style.SUCCESS(f"{len(files)} file(s) ready"))
