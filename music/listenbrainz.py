"""ListenBrainz API client with timeout, retry, and pagination support."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

import requests

from music.lastfm import TrackScrobblePayload, _build_session

logger = logging.getLogger(__name__)

BASE_URL = "https://api.listenbrainz.org/1"
DEFAULT_TIMEOUT = 10
DEFAULT_COUNT = 100


class ListenBrainzError(Exception):
    """Raised when the ListenBrainz API returns an error or unreachable response."""


def _first_str(value: Any) -> str:
    if isinstance(value, list) and value:
        return str(value[0] or "").strip()
    if isinstance(value, str):
        return value.strip()
    return ""


class ListenBrainzClient:
    """Client for ListenBrainz v1 JSON API."""

    def __init__(
        self,
        user_token: str = "",
        timeout: int = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
        rate_limit_delay: float = 0.25,
    ) -> None:
        self.user_token = user_token.strip()
        self.timeout = timeout
        self.session = session or _build_session()
        if self.user_token:
            self.session.headers.update({"Authorization": f"Token {self.user_token}"})
        self.rate_limit_delay = rate_limit_delay

    def _get(self, path: str, **params: Any) -> dict[str, Any]:
        url = f"{BASE_URL}/{path.lstrip('/')}"
        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
            payload: dict[str, Any] = {}
            try:
                payload = response.json()
            except ValueError:
                pass
            if response.status_code >= 400:
                detail = payload.get("error") if isinstance(payload, dict) else None
                raise ListenBrainzError(
                    f"ListenBrainz API error {response.status_code}: {detail or response.reason}"
                )
            if not isinstance(payload, dict):
                raise ListenBrainzError("ListenBrainz returned invalid JSON payload.")
            return payload
        except ListenBrainzError:
            raise
        except requests.RequestException as exc:
            raise ListenBrainzError(f"ListenBrainz request failed for {path}: {exc}") from exc

    def fetch_recent_listens(
        self,
        user: str,
        since: datetime | None = None,
        count: int = DEFAULT_COUNT,
    ) -> list[TrackScrobblePayload]:
        """Fetch recent listens for a user, paginating backwards with max_ts."""
        cleaned_user = user.strip()
        if not cleaned_user:
            raise ValueError("LISTENBRAINZ_USER must be configured.")

        min_ts = int(since.timestamp()) if since is not None else None
        max_ts: int | None = None
        listens: list[TrackScrobblePayload] = []
        per_page = max(1, min(count, 1000))

        while True:
            params: dict[str, Any] = {"count": per_page}
            if min_ts is not None:
                params["min_ts"] = min_ts
            if max_ts is not None:
                params["max_ts"] = max_ts

            data = self._get(f"user/{cleaned_user}/listens", **params)
            payload = data.get("payload", {})
            raw_listens = payload.get("listens", [])
            if not isinstance(raw_listens, list) or not raw_listens:
                break

            oldest_ts_in_page: int | None = None
            for item in raw_listens:
                ts = item.get("listened_at")
                if ts is None:
                    continue
                ts_int = int(ts)
                if oldest_ts_in_page is None or ts_int < oldest_ts_in_page:
                    oldest_ts_in_page = ts_int

                if min_ts is not None and ts_int <= min_ts:
                    continue

                meta = item.get("track_metadata") or {}
                artist_name = (meta.get("artist_name") or "").strip()
                track_title = (meta.get("track_name") or "").strip()
                if not artist_name or not track_title:
                    continue

                album_title = (meta.get("release_name") or "").strip()
                mapping = meta.get("mbid_mapping") or {}
                info = meta.get("additional_info") or {}

                artist_mbid = _first_str(mapping.get("artist_mbids")) or _first_str(
                    info.get("artist_mbids")
                )
                album_mbid = _first_str(mapping.get("release_mbid")) or _first_str(
                    info.get("release_mbid")
                )
                track_mbid = _first_str(mapping.get("recording_mbid")) or _first_str(
                    info.get("recording_mbid")
                )

                listens.append(
                    TrackScrobblePayload(
                        artist_name=artist_name,
                        artist_mbid=artist_mbid,
                        album_title=album_title,
                        album_mbid=album_mbid,
                        track_title=track_title,
                        track_mbid=track_mbid,
                        played_at=datetime.fromtimestamp(ts_int, tz=timezone.utc),
                    )
                )

            if len(raw_listens) < per_page or oldest_ts_in_page is None:
                break
            if min_ts is not None and oldest_ts_in_page <= min_ts:
                break
            if max_ts is not None and oldest_ts_in_page >= max_ts:
                break

            max_ts = oldest_ts_in_page
            if self.rate_limit_delay > 0:
                time.sleep(self.rate_limit_delay)

        return listens
