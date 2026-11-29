from django.core.management.base import BaseCommand

from metrics.sources import fetchers


class Command(BaseCommand):
    help = (
        "Download raw files: CMS-64 Financial Management Report zips "
        "(FY2014-FY2025)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--force", action="store_true", help="re-download cached files"
        )

    def handle(self, *args, **opts):
        files = fetchers.fetch_cms64(force=opts["force"], log=self.stdout.write)
        self.stdout.write(self.style.SUCCESS(f"{len(files)} file(s) ready"))
