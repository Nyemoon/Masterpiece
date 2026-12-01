"""Deezer public API client for artist images."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from music.lastfm import _build_session

logger = logging.getLogger(__name__)

DEEZER_SEARCH_ARTIST_URL = "https://api.deezer.com/search/artist"
DEEZER_SEARCH_ALBUM_URL = "https://api.deezer.com/search/album"
DEFAULT_TIMEOUT = 10


class DeezerError(Exception):
    """Raised when the Deezer API returns an error or unreachable response."""


class DeezerClient:
    """Client for Deezer public artist search API (no API key required)."""

    def __init__(
        self,
        timeout: int = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
        rate_limit_delay: float = 0.25,
    ) -> None:
        self.timeout = timeout
        self.session = session or _build_session()
        self.rate_limit_delay = rate_limit_delay

    def fetch_artist_image(self, artist_name: str) -> str:
        """Search Deezer for an artist and return the best picture URL, or empty string."""
        cleaned = artist_name.strip()
        if not cleaned:
            return ""

        try:
            response = self.session.get(
                DEEZER_SEARCH_ARTIST_URL,
                params={"q": cleaned, "limit": 5},
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise DeezerError(f"Deezer request failed for artist {cleaned!r}: {exc}") from exc

        if isinstance(payload, dict) and "error" in payload:
            err = payload["error"]
            message = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise DeezerError(f"Deezer API error for {cleaned!r}: {message}")

        results = payload.get("data") or []
        if not isinstance(results, list) or not results:
            return ""

        target = cleaned.lower()
        chosen = next(
            (
                item
                for item in results
                if isinstance(item, dict)
                and (item.get("name") or "").strip().lower() == target
            ),
            results[0],
        )
        if not isinstance(chosen, dict):
            return ""

        url = (
            chosen.get("picture_xl")
            or chosen.get("picture_big")
            or chosen.get("picture_medium")
            or ""
        ).strip()

        if self.rate_limit_delay > 0:
            time.sleep(self.rate_limit_delay)

        return url

    def fetch_album_image(self, artist_name: str, album_title: str) -> str:
        """Search Deezer for an album cover and return the best cover URL, or empty string."""
        cleaned_artist = artist_name.strip()
        cleaned_album = album_title.strip()
        if not cleaned_album:
            return ""

        query = f'artist:"{cleaned_artist}" album:"{cleaned_album}"' if cleaned_artist else cleaned_album
        try:
            response = self.session.get(
                DEEZER_SEARCH_ALBUM_URL,
                params={"q": query, "limit": 5},
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise DeezerError(
                f"Deezer album request failed for {cleaned_artist!r} - {cleaned_album!r}: {exc}"
            ) from exc

        if isinstance(payload, dict) and "error" in payload:
            err = payload["error"]
            message = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise DeezerError(
                f"Deezer API error for album {cleaned_artist!r} - {cleaned_album!r}: {message}"
            )

        results = payload.get("data") or []
        if not isinstance(results, list) or not results:
            return ""

        target_album = cleaned_album.lower()
        chosen = next(
            (
                item
                for item in results
                if isinstance(item, dict)
                and (item.get("title") or "").strip().lower() == target_album
            ),
            results[0],
        )
        if not isinstance(chosen, dict):
            return ""

        url = (
            chosen.get("cover_xl")
            or chosen.get("cover_big")
            or chosen.get("cover_medium")
            or ""
        ).strip()

        if self.rate_limit_delay > 0:
            time.sleep(self.rate_limit_delay)

        return url
