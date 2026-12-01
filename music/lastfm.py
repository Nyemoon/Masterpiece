"""Last.fm API client with timeout, retry, and pagination support."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

BASE_URL = "https://ws.audioscrobbler.com/2.0/"
DEFAULT_TIMEOUT = 10
DEFAULT_LIMIT = 200
LASTFM_PLACEHOLDER_HASH = "2a96cbd8b46e442fc41c2b86b821562f"
IMAGE_SIZE_PRIORITY = ("extralarge", "mega", "large", "medium", "small")


class LastFMError(Exception):
    """Raised when the Last.fm API returns an error or unreachable response."""


@dataclass(frozen=True)
class TrackScrobblePayload:
    """Normalized scrobble payload parsed from Last.fm user.getRecentTracks."""

    artist_name: str
    artist_mbid: str
    album_title: str
    album_mbid: str
    track_title: str
    track_mbid: str
    played_at: datetime
    album_image_url: str = ""


def extract_lastfm_image(raw_images: Any) -> str:
    """Pick the best Last.fm image URL and discard empty or placeholder images."""
    if isinstance(raw_images, dict):
        raw_images = [raw_images]
    if not isinstance(raw_images, list):
        return ""

    by_size: dict[str, str] = {}
    fallback = ""
    for entry in raw_images:
        if not isinstance(entry, dict):
            continue
        url = (entry.get("#text") or "").strip()
        if not url or LASTFM_PLACEHOLDER_HASH in url:
            continue
        size = (entry.get("size") or "").strip().lower()
        if size and size not in by_size:
            by_size[size] = url
        elif not fallback:
            fallback = url

    for size in IMAGE_SIZE_PRIORITY:
        if size in by_size:
            return by_size[size]
    return fallback


def _build_session(max_retries: int = 3, backoff_factor: float = 1.0) -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": "music-dashboard/0.1"})
    retry = Retry(
        total=max_retries,
        read=max_retries,
        connect=max_retries,
        backoff_factor=backoff_factor,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class LastFMClient:
    """Client for Last.fm 2.0 JSON API."""

    def __init__(
        self,
        api_key: str,
        timeout: int = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
        rate_limit_delay: float = 0.25,
    ) -> None:
        if not api_key:
            raise ValueError("LASTFM_API_KEY must be configured.")
        self.api_key = api_key
        self.timeout = timeout
        self.session = session or _build_session()
        self.rate_limit_delay = rate_limit_delay

    def _get(self, method: str, **params: Any) -> dict[str, Any]:
        query = {
            "method": method,
            "api_key": self.api_key,
            "format": "json",
            **params,
        }
        try:
            response = self.session.get(BASE_URL, params=query, timeout=self.timeout)
            payload: dict[str, Any] = {}
            try:
                payload = response.json()
            except ValueError:
                pass
            if isinstance(payload, dict) and "error" in payload:
                code = payload.get("error")
                message = payload.get("message", "Unknown Last.fm error")
                raise LastFMError(f"Last.fm API error {code}: {message}")
            response.raise_for_status()
        except LastFMError:
            raise
        except (requests.RequestException, ValueError) as exc:
            raise LastFMError(f"Last.fm request failed for {method}: {exc}") from exc

        return payload

    def fetch_recent_tracks(
        self,
        user: str,
        since: datetime | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> list[TrackScrobblePayload]:
        """Fetch all recent tracks for a user, handling pagination and nowplaying."""
        if not user:
            raise ValueError("LASTFM_USER must be configured.")

        params: dict[str, Any] = {"user": user, "limit": min(limit, DEFAULT_LIMIT)}
        if since is not None:
            params["from"] = int(since.timestamp())

        scrobbles: list[TrackScrobblePayload] = []
        page = 1
        total_pages = 1

        while page <= total_pages:
            data = self._get("user.getrecenttracks", page=page, **params)
            recent = data.get("recenttracks", {})
            attr = recent.get("@attr", {})
            total_pages = max(int(attr.get("totalPages", 1) or 1), 1)

            raw_tracks = recent.get("track", [])
            if isinstance(raw_tracks, dict):
                raw_tracks = [raw_tracks]

            for item in raw_tracks:
                if item.get("@attr", {}).get("nowplaying") == "true":
                    continue

                date_info = item.get("date")
                if not date_info or "uts" not in date_info:
                    continue

                uts = int(date_info["uts"])
                played_at = datetime.fromtimestamp(uts, tz=timezone.utc)

                artist_info = item.get("artist", {})
                artist_name = (artist_info.get("#text") or "").strip()
                track_title = (item.get("name") or "").strip()
                if not artist_name or not track_title:
                    continue

                album_info = item.get("album", {})
                scrobbles.append(
                    TrackScrobblePayload(
                        artist_name=artist_name,
                        artist_mbid=(artist_info.get("mbid") or "").strip(),
                        album_title=(album_info.get("#text") or "").strip(),
                        album_mbid=(album_info.get("mbid") or "").strip(),
                        track_title=track_title,
                        track_mbid=(item.get("mbid") or "").strip(),
                        played_at=played_at,
                        album_image_url=extract_lastfm_image(item.get("image")),
                    )
                )

            page += 1
            if page <= total_pages and self.rate_limit_delay > 0:
                time.sleep(self.rate_limit_delay)

        return scrobbles

    def fetch_artist_top_tags(self, artist_name: str, max_tags: int = 5) -> list[str]:
        """Fetch top normalized genre/style tags for an artist."""
        data = self._get("artist.getTopTags", artist=artist_name, autocorrect=1)
        raw_tags = data.get("toptags", {}).get("tag", [])
        if isinstance(raw_tags, dict):
            raw_tags = [raw_tags]

        tags: list[str] = []
        for tag in raw_tags:
            name = (tag.get("name") or "").strip().lower()
            if name and name not in tags:
                tags.append(name[:100])
            if len(tags) >= max_tags:
                break
        return tags

    def fetch_album_image(self, artist_name: str, album_title: str) -> str:
        """Fetch cover art URL for an album via album.getInfo."""
        data = self._get(
            "album.getInfo",
            artist=artist_name,
            album=album_title,
            autocorrect=1,
        )
        raw_images = data.get("album", {}).get("image", [])
        return extract_lastfm_image(raw_images)
