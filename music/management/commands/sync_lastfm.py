"""Management command to synchronize Last.fm scrobbles."""

from __future__ import annotations

import logging
import signal
import time
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from music.lastfm import LastFMClient, LastFMError
from music.models import Profile
from music.services import sync_user_scrobbles

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Sync scrobbles from Last.fm into PostgreSQL."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--full",
            action="store_true",
            help="Fetch full scrobble history instead of incremental sync.",
        )
        parser.add_argument(
            "--refresh-tags",
            action="store_true",
            help="Force refresh of cached artist tags.",
        )
        parser.add_argument(
            "--loop",
            action="store_true",
            help="Run continuously in a loop using SYNC_INTERVAL_SECONDS.",
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=None,
            help="Override loop interval in seconds.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        api_key: str = settings.LASTFM_API_KEY
        user: str = settings.LASTFM_USER
        if not api_key:
            raise CommandError("LASTFM_API_KEY must be set in environment.")

        interval = options["interval"] or settings.SYNC_INTERVAL_SECONDS
        client = LastFMClient(api_key=api_key)

        if not options["loop"]:
            self._run_once(
                client=client,
                user=user,
                full=options["full"],
                refresh_tags=options["refresh_tags"],
            )
            return

        running = True

        def _stop(signum: int, frame: Any) -> None:
            nonlocal running
            running = False

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)

        self.stdout.write(
            self.style.SUCCESS(
                f"Starting Last.fm collector loop (interval={interval}s)"
            )
        )
        while running:
            try:
                self._run_once(
                    client=client,
                    user=user,
                    full=options["full"],
                    refresh_tags=options["refresh_tags"],
                )
            except LastFMError as exc:
                logger.error("Last.fm sync error (will retry next cycle): %s", exc)
                self.stderr.write(self.style.WARNING(f"Last.fm error: {exc}"))
            except Exception as exc:  # noqa: BLE001
                logger.exception("Unexpected error during sync: %s", exc)
                self.stderr.write(self.style.ERROR(f"Unexpected error: {exc}"))

            for _ in range(max(interval, 1)):
                if not running:
                    break
                time.sleep(1)

    def _run_once(
        self,
        client: LastFMClient,
        user: str,
        full: bool,
        refresh_tags: bool,
    ) -> None:
        profiles = list(Profile.objects.select_related("user").exclude(lastfm_username=""))
        targets = (
            [(p.user.username, p.lastfm_username) for p in profiles]
            if profiles
            else ([(user, user)] if user else [])
        )
        if not targets:
            raise CommandError("No Profile with lastfm_username found and LASTFM_USER is not set.")

        for source_user, api_user in targets:
            result = sync_user_scrobbles(
                client=client,
                source_user=source_user,
                api_user=api_user,
                full=full,
                refresh_tags=refresh_tags,
            )
            self.stdout.write(
                f"Sync complete ({source_user} <- {api_user}): fetched={result.fetched}, "
                f"created={result.created}, skipped={result.skipped}, "
                f"tags_updated={result.tags_updated}"
            )
