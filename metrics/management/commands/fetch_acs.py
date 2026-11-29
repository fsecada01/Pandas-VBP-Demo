from django.core.management.base import BaseCommand

from metrics.sources import fetchers


class Command(BaseCommand):
    help = (
        "Download raw files: Census ACS B27016 (needs CENSUS_API_KEY; "
        "skips cleanly without it)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--force", action="store_true", help="re-download cached files"
        )

    def handle(self, *args, **opts):
        files = fetchers.fetch_acs(force=opts["force"], log=self.stdout.write)
        self.stdout.write(self.style.SUCCESS(f"{len(files)} file(s) ready"))
