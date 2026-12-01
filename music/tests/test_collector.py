"""Tests for the Last.fm client and scrobble synchronization service."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from music.lastfm import LASTFM_PLACEHOLDER_HASH, LastFMClient, LastFMError
from music.models import Album, Artist, Scrobble, Track
from music.services import sync_user_scrobbles


def _mock_response(payload: dict, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def test_fetch_recent_tracks_paginates_and_skips_nowplaying() -> None:
    session = MagicMock()
    page_1 = {
        "recenttracks": {
            "@attr": {"page": "1", "totalPages": "2"},
            "track": [
                {
                    "@attr": {"nowplaying": "true"},
                    "name": "Playing Now",
                    "artist": {"#text": "Live Artist", "mbid": ""},
                    "album": {"#text": "Live Album", "mbid": ""},
                },
                {
                    "name": "Track One",
                    "mbid": "t1",
                    "artist": {"#text": "Artist A", "mbid": "a1"},
                    "album": {"#text": "Album A", "mbid": "al1"},
                    "date": {"uts": "1700000200"},
                },
            ],
        }
    }
    page_2 = {
        "recenttracks": {
            "@attr": {"page": "2", "totalPages": "2"},
            "track": [
                {
                    "name": "Track Two",
                    "mbid": "t2",
                    "artist": {"#text": "Artist B", "mbid": ""},
                    "album": {"#text": "", "mbid": ""},
                    "date": {"uts": "1700000100"},
                },
            ],
        }
    }
    session.get.side_effect = [_mock_response(page_1), _mock_response(page_2)]

    client = LastFMClient(api_key="test-key", session=session, rate_limit_delay=0)
    tracks = client.fetch_recent_tracks(user="Nyemoon")

    assert len(tracks) == 2
    assert tracks[0].track_title == "Track One"
    assert tracks[0].played_at == datetime(2023, 11, 14, 22, 16, 40, tzinfo=timezone.utc)
    assert tracks[1].track_title == "Track Two"
    assert tracks[1].album_title == ""
    assert session.get.call_count == 2


def test_fetch_recent_tracks_passes_from_timestamp() -> None:
    session = MagicMock()
    session.get.return_value = _mock_response(
        {"recenttracks": {"@attr": {"totalPages": "1"}, "track": []}}
    )
    client = LastFMClient(api_key="test-key", session=session, rate_limit_delay=0)
    since = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

    client.fetch_recent_tracks(user="Nyemoon", since=since)

    _, kwargs = session.get.call_args
    assert kwargs["params"]["from"] == int(since.timestamp())


def test_lastfm_api_error_raises_lastfm_error() -> None:
    session = MagicMock()
    session.get.return_value = _mock_response({"error": 8, "message": "Operation failed"})
    client = LastFMClient(api_key="test-key", session=session, rate_limit_delay=0)

    with pytest.raises(LastFMError, match="Last.fm API error 8"):
        client.fetch_recent_tracks(user="Nyemoon")


def test_fetch_artist_top_tags_normalizes_and_limits() -> None:
    session = MagicMock()
    session.get.return_value = _mock_response(
        {
            "toptags": {
                "tag": [
                    {"name": "Rock"},
                    {"name": "rock"},
                    {"name": "Indie Rock"},
                    {"name": "Alternative"},
                    {"name": "Shoegaze"},
                ]
            }
        }
    )
    client = LastFMClient(api_key="test-key", session=session, rate_limit_delay=0)

    tags = client.fetch_artist_top_tags("Artist A", max_tags=3)

    assert tags == ["rock", "indie rock", "alternative"]


@pytest.mark.django_db
def test_sync_user_scrobbles_is_idempotent_and_caches_tags() -> None:
    session = MagicMock()
    recent_payload = {
        "recenttracks": {
            "@attr": {"page": "1", "totalPages": "1"},
            "track": [
                {
                    "name": "Track One",
                    "mbid": "",
                    "artist": {"#text": "Artist A", "mbid": ""},
                    "album": {"#text": "Album A", "mbid": ""},
                    "date": {"uts": "1700000200"},
                },
                {
                    "name": "Track Two",
                    "mbid": "",
                    "artist": {"#text": "Artist A", "mbid": ""},
                    "album": {"#text": "Album A", "mbid": ""},
                    "date": {"uts": "1700000100"},
                },
            ],
        }
    }
    tags_payload = {
        "toptags": {"tag": [{"name": "Indie"}, {"name": "Synthpop"}]}
    }
    # First sync: recenttracks + getTopTags for Artist A
    # Second sync: recenttracks only (tags are cached)
    session.get.side_effect = [
        _mock_response(recent_payload),
        _mock_response(tags_payload),
        _mock_response(recent_payload),
    ]

    client = LastFMClient(api_key="test-key", session=session, rate_limit_delay=0)

    first = sync_user_scrobbles(client=client, source_user="Nyemoon")
    assert first.fetched == 2
    assert first.created == 2
    assert first.skipped == 0
    assert first.tags_updated == 1

    second = sync_user_scrobbles(client=client, source_user="Nyemoon")
    assert second.fetched == 2
    assert second.created == 0
    assert second.skipped == 2
    assert second.tags_updated == 0

    assert Artist.objects.count() == 1
    assert Album.objects.count() == 1
    assert Track.objects.count() == 2
    assert Scrobble.objects.count() == 2
    assert Artist.objects.get(name="Artist A").tags == ["indie", "synthpop"]


@pytest.mark.django_db
def test_sync_saves_valid_album_image_and_ignores_placeholder() -> None:
    session = MagicMock()
    valid_url = "https://lastfm.freetls.fastly.net/i/u/300x300/validcover.jpg"
    placeholder_url = f"https://lastfm.freetls.fastly.net/i/u/300x300/{LASTFM_PLACEHOLDER_HASH}.png"

    recent_payload = {
        "recenttracks": {
            "@attr": {"page": "1", "totalPages": "1"},
            "track": [
                {
                    "name": "Track Valid",
                    "mbid": "",
                    "artist": {"#text": "Artist Img", "mbid": ""},
                    "album": {"#text": "Album Valid", "mbid": ""},
                    "image": [
                        {"size": "medium", "#text": "https://lastfm.freetls.fastly.net/i/u/64s/validcover.jpg"},
                        {"size": "extralarge", "#text": valid_url},
                    ],
                    "date": {"uts": "1700000300"},
                },
                {
                    "name": "Track Placeholder",
                    "mbid": "",
                    "artist": {"#text": "Artist Img", "mbid": ""},
                    "album": {"#text": "Album Placeholder", "mbid": ""},
                    "image": [
                        {"size": "extralarge", "#text": placeholder_url},
                    ],
                    "date": {"uts": "1700000200"},
                },
            ],
        }
    }
    tags_payload = {"toptags": {"tag": []}}
    session.get.side_effect = [_mock_response(recent_payload), _mock_response(tags_payload)]

    client = LastFMClient(api_key="test-key", session=session, rate_limit_delay=0)
    sync_user_scrobbles(client=client, source_user="Nyemoon")

    assert Album.objects.get(title="Album Valid").image_url == valid_url
    assert Album.objects.get(title="Album Placeholder").image_url == ""

    # Existing image_url is preserved on subsequent syncs
    updated_payload = {
        "recenttracks": {
            "@attr": {"page": "1", "totalPages": "1"},
            "track": [
                {
                    "name": "Track Valid",
                    "mbid": "",
                    "artist": {"#text": "Artist Img", "mbid": ""},
                    "album": {"#text": "Album Valid", "mbid": ""},
                    "image": [
                        {"size": "extralarge", "#text": "https://example.com/other.jpg"},
                    ],
                    "date": {"uts": "1700000400"},
                },
            ],
        }
    }
    session.get.side_effect = [_mock_response(updated_payload)]
    sync_user_scrobbles(client=client, source_user="Nyemoon")
    assert Album.objects.get(title="Album Valid").image_url == valid_url
