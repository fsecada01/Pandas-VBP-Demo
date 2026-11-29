from django.core.management.base import BaseCommand

from metrics.sources import fetchers

from ._fetch import run_fetch


class Command(BaseCommand):
    help = (
        "Download raw files: KFF EHBS, CMS NHE and CMS marketplace OEP files."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--force", action="store_true", help="re-download cached files"
        )

    def handle(self, *args, **opts):
        run_fetch(self, fetchers.fetch_costs, force=opts["force"])
