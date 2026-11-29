from django.core.management.base import BaseCommand

from metrics.sources import fetchers


class Command(BaseCommand):
    help = "Download hospital cost-report fields (HCRIS-derived) by year."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--years", nargs="*", type=int)

    def handle(self, *args, **opts):
        files = fetchers.fetch_hcris(
            years=opts["years"], force=opts["force"], log=self.stdout.write
        )
        self.stdout.write(self.style.SUCCESS(f"{len(files)} file(s) ready"))
