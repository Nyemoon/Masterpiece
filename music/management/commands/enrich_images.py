"""Management command to enrich missing album covers and artist photos."""

from __future__ import annotations

import logging
import signal
import time
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandParser

from music.deezer import DeezerClient
from music.lastfm import LastFMClient
from music.services import enrich_missing_images

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Enrich missing album covers (Last.fm) and artist photos (Deezer)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Maximum number of albums and artists to check per run.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Re-check items even if image_checked_at is recent.",
        )
        parser.add_argument(
            "--loop",
            action="store_true",
            help="Run continuously in a loop.",
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=None,
            help="Override loop interval in seconds (default: SYNC_INTERVAL_SECONDS).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        api_key: str = settings.LASTFM_API_KEY
        lastfm_client: LastFMClient | None = None
        if api_key:
            lastfm_client = LastFMClient(api_key=api_key)
        else:
            self.stderr.write(
                self.style.WARNING(
                    "LASTFM_API_KEY not set; skipping album covers and enriching artists only."
                )
            )

        deezer_client = DeezerClient()
        limit: int | None = options["limit"]
        force: bool = options["force"]

        if not options["loop"]:
            self._run_once(
                lastfm_client=lastfm_client,
                deezer_client=deezer_client,
                limit=limit,
                force=force,
            )
            return

        interval = options["interval"] or settings.SYNC_INTERVAL_SECONDS
        running = True

        def _stop(signum: int, frame: Any) -> None:
            nonlocal running
            running = False

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)

        self.stdout.write(
            self.style.SUCCESS(f"Starting image enrichment loop (interval={interval}s)")
        )
        while running:
            try:
                self._run_once(
                    lastfm_client=lastfm_client,
                    deezer_client=deezer_client,
                    limit=limit,
                    force=force,
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("Unexpected error during image enrichment: %s", exc)
                self.stderr.write(self.style.ERROR(f"Unexpected error: {exc}"))

            for _ in range(max(interval, 1)):
                if not running:
                    break
                time.sleep(1)

    def _run_once(
        self,
        lastfm_client: LastFMClient | None,
        deezer_client: DeezerClient,
        limit: int | None,
        force: bool,
    ) -> None:
        result = enrich_missing_images(
            lastfm_client=lastfm_client,
            deezer_client=deezer_client,
            limit=limit,
            force=force,
        )
        self.stdout.write(
            f"Enrich complete: albums_checked={result.albums_checked}, "
            f"albums_updated={result.albums_updated}, "
            f"artists_checked={result.artists_checked}, "
            f"artists_updated={result.artists_updated}"
        )
