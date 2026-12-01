"""Tests for the ListenBrainz client and listen synchronization service."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from music.listenbrainz import ListenBrainzClient, ListenBrainzError
from music.models import Album, Artist, Scrobble, Track
from music.services import sync_listenbrainz_listens


def _mock_response(payload: dict, status_code: int = 200, reason: str = "OK") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.reason = reason
    resp.json.return_value = payload
    return resp


def test_fetch_recent_listens_paginates_and_extracts_mbids() -> None:
    session = MagicMock()
    session.headers = {}
    page_1 = {
        "payload": {
            "listens": [
                {
                    "listened_at": 1700000300,
                    "track_metadata": {
                        "artist_name": "Artist A",
                        "track_name": "Track One",
                        "release_name": "Album A",
                        "mbid_mapping": {
                            "artist_mbids": ["a1"],
                            "release_mbid": "al1",
                            "recording_mbid": "t1",
                        },
                    },
                },
                {
                    "listened_at": 1700000200,
                    "track_metadata": {
                        "artist_name": "Artist B",
                        "track_name": "Track Two",
                        "release_name": "",
                        "additional_info": {
                            "artist_mbids": ["a2"],
                            "recording_mbid": "t2",
                        },
                    },
                },
            ]
        }
    }
    page_2 = {
        "payload": {
            "listens": [
                {
                    "listened_at": 1700000100,
                    "track_metadata": {
                        "artist_name": "Artist C",
                        "track_name": "Track Three",
                        "release_name": "Album C",
                    },
                }
            ]
        }
    }
    session.get.side_effect = [_mock_response(page_1), _mock_response(page_2)]

    client = ListenBrainzClient(user_token="tok-123", session=session, rate_limit_delay=0)
    assert session.headers["Authorization"] == "Token tok-123"

    listens = client.fetch_recent_listens(user="ketlyn", count=2)

    assert len(listens) == 3
    assert listens[0].artist_name == "Artist A"
    assert listens[0].artist_mbid == "a1"
    assert listens[0].album_mbid == "al1"
    assert listens[0].track_mbid == "t1"
    assert listens[0].played_at == datetime(2023, 11, 14, 22, 18, 20, tzinfo=timezone.utc)
    assert listens[1].album_title == ""
    assert listens[2].track_title == "Track Three"

    # Second call used max_ts = oldest timestamp from page 1
    _, second_kwargs = session.get.call_args_list[1]
    assert second_kwargs["params"]["max_ts"] == 1700000200


def test_fetch_recent_listens_raises_on_http_error() -> None:
    session = MagicMock()
    session.headers = {}
    session.get.return_value = _mock_response(
        {"code": 404, "error": "Cannot find user: unknown"},
        status_code=404,
        reason="Not Found",
    )

    client = ListenBrainzClient(session=session, rate_limit_delay=0)
    with pytest.raises(ListenBrainzError, match="Cannot find user: unknown"):
        client.fetch_recent_listens(user="unknown")


@pytest.mark.django_db
def test_sync_listenbrainz_listens_is_idempotent() -> None:
    session = MagicMock()
    session.headers = {}
    payload = {
        "payload": {
            "listens": [
                {
                    "listened_at": 1700000200,
                    "track_metadata": {
                        "artist_name": "Daft Punk",
                        "track_name": "Around the World",
                        "release_name": "Homework",
                    },
                },
                {
                    "listened_at": 1700000100,
                    "track_metadata": {
                        "artist_name": "Daft Punk",
                        "track_name": "Da Funk",
                        "release_name": "Homework",
                    },
                },
            ]
        }
    }
    session.get.side_effect = [_mock_response(payload), _mock_response(payload)]

    client = ListenBrainzClient(session=session, rate_limit_delay=0)

    first = sync_listenbrainz_listens(client=client, source_user="ketlyn")
    assert first.fetched == 2
    assert first.created == 2
    assert first.skipped == 0

    # Full re-sync is idempotent (skips already-stored listens)
    second = sync_listenbrainz_listens(client=client, source_user="ketlyn", full=True)
    assert second.fetched == 2
    assert second.created == 0
    assert second.skipped == 2

    assert Artist.objects.count() == 1
    assert Album.objects.count() == 1
    assert Track.objects.count() == 2
    assert Scrobble.objects.count() == 2
