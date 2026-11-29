"""Shared runner for the fetch_* commands."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from metrics.sources.http import FetchFailed


def run_fetch(command: BaseCommand, fetch, **kwargs) -> None:
    """Run ``fetch`` and report; exit non-zero if any download failed.

    Reporting "SUCCESS" with exit code 0 after a failed download hides gaps
    that only show up later as missing years in the charts.
    """
    try:
        files = fetch(log=command.stdout.write, **kwargs)
    except FetchFailed as exc:
        command.stdout.write(
            command.style.WARNING(f"{len(exc.files)} file(s) ready")
        )
        raise CommandError(
            f"{len(exc.failed)} download(s) failed: " + ", ".join(exc.failed)
        ) from None
    command.stdout.write(command.style.SUCCESS(f"{len(files)} file(s) ready"))
