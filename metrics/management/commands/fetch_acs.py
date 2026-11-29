from django.core.management.base import BaseCommand

from metrics.sources import fetchers

from ._fetch import run_fetch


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
        run_fetch(self, fetchers.fetch_acs, force=opts["force"])
