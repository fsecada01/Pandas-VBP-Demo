from django.core.management.base import BaseCommand

from metrics.sources import fetchers

from ._fetch import run_fetch


class Command(BaseCommand):
    help = "Download hospital cost-report fields (HCRIS-derived) by year."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--years", nargs="*", type=int)

    def handle(self, *args, **opts):
        run_fetch(
            self,
            fetchers.fetch_hcris,
            years=opts["years"],
            force=opts["force"],
        )
