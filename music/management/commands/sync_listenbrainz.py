"""Management command to synchronize ListenBrainz listens."""

from __future__ import annotations

import logging
import signal
import time
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from music.listenbrainz import ListenBrainzClient, ListenBrainzError
from music.models import Profile
from music.services import sync_listenbrainz_listens

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Sync listens from ListenBrainz into PostgreSQL."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--full",
            action="store_true",
            help="Fetch full listen history instead of incremental sync.",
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
        fallback_user: str = settings.LISTENBRAINZ_USER
        interval = options["interval"] or settings.SYNC_INTERVAL_SECONDS
        client = ListenBrainzClient(user_token=settings.LISTENBRAINZ_TOKEN)

        if not options["loop"]:
            self._run_once(client=client, fallback_user=fallback_user, full=options["full"])
            return

        running = True

        def _stop(signum: int, frame: Any) -> None:
            nonlocal running
            running = False

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)

        self.stdout.write(
            self.style.SUCCESS(
                f"Starting ListenBrainz collector loop (interval={interval}s)"
            )
        )
        while running:
            try:
                self._run_once(client=client, fallback_user=fallback_user, full=options["full"])
            except ListenBrainzError as exc:
                logger.error("ListenBrainz sync error (will retry next cycle): %s", exc)
                self.stderr.write(self.style.WARNING(f"ListenBrainz error: {exc}"))
            except Exception as exc:  # noqa: BLE001
                logger.exception("Unexpected error during ListenBrainz sync: %s", exc)
                self.stderr.write(self.style.ERROR(f"Unexpected error: {exc}"))

            for _ in range(max(interval, 1)):
                if not running:
                    break
                time.sleep(1)

    def _run_once(
        self,
        client: ListenBrainzClient,
        fallback_user: str,
        full: bool,
    ) -> None:
        profiles = list(Profile.objects.select_related("user").exclude(lastfm_username=""))
        targets = (
            [(p.user.username, p.lastfm_username) for p in profiles]
            if profiles
            else ([(fallback_user, fallback_user)] if fallback_user else [])
        )
        if not targets:
            raise CommandError(
                "No Profile with lastfm_username found and LISTENBRAINZ_USER is not set."
            )

        for source_user, api_user in targets:
            result = sync_listenbrainz_listens(
                client=client,
                source_user=source_user,
                api_user=api_user,
                full=full,
            )
            self.stdout.write(
                f"ListenBrainz sync complete ({source_user} <- {api_user}): "
                f"fetched={result.fetched}, created={result.created}, skipped={result.skipped}"
            )
