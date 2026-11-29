from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from metrics import pipeline
from metrics.transforms.common import DuplicateUnitError

STEPS = {
    "reference": lambda raw: pipeline.build_reference(),
    "enrollment": pipeline.build_enrollment,
    "cms64": pipeline.build_cms64,
    "hcris": pipeline.build_hcris,
    "sahie": pipeline.build_sahie,
    "acs": pipeline.build_acs,
    "costs": pipeline.build_costs,
    "gap": lambda raw: pipeline.build_gap(),
}


# A step is derived from the output of these, so it must not run on stale data
# once one of them has failed.
DEPENDS_ON = {"gap": ("hcris", "sahie")}


class Command(BaseCommand):
    help = (
        "Transform cached raw files (data/raw) into processed tables in the "
        "database. Steps whose raw input is missing are skipped with a reason."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--only",
            nargs="*",
            choices=list(STEPS),
            help="run only these steps",
        )

    def handle(self, *args, **opts):
        raw = settings.RAW_DATA_DIR
        failed: list[str] = []
        for name in opts["only"] or STEPS:
            broken = [d for d in DEPENDS_ON.get(name, ()) if d in failed]
            if broken:
                self.stderr.write(
                    self.style.ERROR(
                        f"{name}: NOT RUN - depends on failed step(s) {broken}"
                    )
                )
                failed.append(name)
                continue
            try:
                n = STEPS[name](raw)
            except pipeline.StepSkipped as exc:
                self.stdout.write(
                    self.style.WARNING(f"{name}: skipped - {exc}")
                )
                continue
            except DuplicateUnitError as exc:
                # Corrupt source data: say which step, run the rest, fail.
                self.stderr.write(self.style.ERROR(f"{name}: FAILED - {exc}"))
                failed.append(name)
                continue
            self.stdout.write(self.style.SUCCESS(f"{name}: {n} rows"))
        if failed:
            raise CommandError(f"step(s) failed on bad source data: {failed}")
