"""Tests for Deezer client and image enrichment service."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from music.deezer import DeezerClient, DeezerError
from music.lastfm import LastFMClient
from music.models import Album, Artist
from music.services import enrich_missing_images


def _mock_response(payload: dict, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def test_deezer_client_prefers_exact_artist_match() -> None:
    session = MagicMock()
    session.get.return_value = _mock_response(
        {
            "data": [
                {"name": "Daft Punk Tribute", "picture_xl": "https://cdn.deezer.com/tribute.jpg"},
                {"name": "Daft Punk", "picture_xl": "https://cdn.deezer.com/daft.jpg"},
            ]
        }
    )

    client = DeezerClient(session=session, rate_limit_delay=0)
    url = client.fetch_artist_image("daft punk")

    assert url == "https://cdn.deezer.com/daft.jpg"


def test_deezer_client_handles_empty_and_errors() -> None:
    session = MagicMock()
    session.get.return_value = _mock_response({"data": []})
    client = DeezerClient(session=session, rate_limit_delay=0)
    assert client.fetch_artist_image("Unknown Artist") == ""

    session.get.return_value = _mock_response({"error": {"message": "Quota limit"}})
    with pytest.raises(DeezerError, match="Quota limit"):
        client.fetch_artist_image("Artist")


@pytest.mark.django_db
def test_enrich_missing_images_populates_and_marks_checked() -> None:
    artist_ok = Artist.objects.create(name="Radiohead")
    artist_fail = Artist.objects.create(name="Broken Artist")
    album_ok = Album.objects.create(title="OK Computer", artist=artist_ok)
    album_empty = Album.objects.create(title="No Cover", artist=artist_ok)

    lfm_session = MagicMock()
    lfm_session.get.side_effect = [
        _mock_response(
            {
                "album": {
                    "image": [
                        {"size": "extralarge", "#text": "https://lastfm.example/okc.jpg"},
                    ]
                }
            }
        ),
        _mock_response({"album": {"image": []}}),
    ]
    lastfm_client = LastFMClient(api_key="test-key", session=lfm_session, rate_limit_delay=0)

    dz_session = MagicMock()
    dz_session.get.side_effect = [
        # Fallback album lookup for album_empty (album_ok succeeded via Last.fm)
        _mock_response({"data": []}),
        # Artist lookups
        _mock_response({"data": [{"name": "Radiohead", "picture_xl": "https://dz.example/rh.jpg"}]}),
        _mock_response({"error": {"message": "Service unavailable"}}),
    ]
    deezer_client = DeezerClient(session=dz_session, rate_limit_delay=0)

    result = enrich_missing_images(lastfm_client=lastfm_client, deezer_client=deezer_client)

    assert result.albums_checked == 2
    assert result.albums_updated == 1
    assert result.artists_checked == 2
    assert result.artists_updated == 1

    album_ok.refresh_from_db()
    album_empty.refresh_from_db()
    artist_ok.refresh_from_db()
    artist_fail.refresh_from_db()

    assert album_ok.image_url == "https://lastfm.example/okc.jpg"
    assert album_ok.image_checked_at is not None
    assert album_empty.image_url == ""
    assert album_empty.image_checked_at is not None

    assert artist_ok.image_url == "https://dz.example/rh.jpg"
    assert artist_ok.image_checked_at is not None
    assert artist_fail.image_url == ""
    assert artist_fail.image_checked_at is not None

    # Second run without --force skips recently checked items
    second = enrich_missing_images(lastfm_client=lastfm_client, deezer_client=deezer_client)
    assert second.albums_checked == 0
    assert second.artists_checked == 0

    # With --force, unchecked-image items are re-checked (and --limit=1 caps each)
    lfm_session.get.side_effect = [_mock_response({"album": {"image": []}})]
    dz_session.get.side_effect = [_mock_response({"data": []}), _mock_response({"data": []})]
    forced = enrich_missing_images(
        lastfm_client=lastfm_client,
        deezer_client=deezer_client,
        limit=1,
        force=True,
    )
    assert forced.albums_checked == 1
    assert forced.artists_checked == 1
    assert isinstance(artist_fail.image_checked_at, datetime)
    assert artist_fail.image_checked_at.tzinfo == timezone.utc
