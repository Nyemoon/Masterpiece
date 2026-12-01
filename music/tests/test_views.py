"""Tests for masterpiece auth, multi-user isolation, Grafana forward-auth, and health."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from music.models import Album, Artist, Profile, Scrobble, Track


@pytest.mark.django_db
def test_health_endpoint_returns_ok() -> None:
    client = Client()
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}


@pytest.mark.django_db
def test_landing_redirects_to_login_when_unauthenticated() -> None:
    client = Client()
    response = client.get("/")
    assert response.status_code == 302
    assert response.url.startswith("/login/")


@pytest.mark.django_db
def test_grafana_auth_check_requires_session_and_returns_header() -> None:
    client = Client()
    unauth = client.get("/auth/grafana-check/")
    assert unauth.status_code == 401

    resp = client.post(
        "/register/",
        {
            "email": "ketlyn@example.com",
            "lastfm_username": "NyemoonLB",
            "password": "secret",
        },
        follow=True,
    )
    assert resp.status_code == 200
    user = get_user_model().objects.get(username="ketlyn@example.com")
    assert Profile.objects.get(user=user).lastfm_username == "NyemoonLB"

    auth_check = client.get("/auth/grafana-check/")
    assert auth_check.status_code == 200
    assert auth_check["X-WEBAUTH-USER"] == "ketlyn@example.com"

    logout_resp = client.post("/logout/")
    assert logout_resp.status_code == 302
    assert logout_resp.url == "/login/"


@pytest.mark.django_db
def test_landing_isolates_scrobbles_per_user() -> None:
    user_model = get_user_model()
    user_a = user_model.objects.create_user(username="alice", password="secret")
    user_b = user_model.objects.create_user(username="bob", password="secret")

    artist_a = Artist.objects.create(name="Daft Punk", image_url="https://cdn.example/daft.jpg")
    album_a = Album.objects.create(
        title="Discovery",
        artist=artist_a,
        image_url="https://cdn.example/discovery.jpg",
    )
    track_a = Track.objects.create(title="One More Time", artist=artist_a, album=album_a)
    Scrobble.objects.create(
        track=track_a,
        played_at=datetime.now(tz=timezone.utc),
        source_user=user_a.username,
    )

    artist_b = Artist.objects.create(name="Radiohead", image_url="https://cdn.example/rh.jpg")
    album_b = Album.objects.create(
        title="OK Computer",
        artist=artist_b,
        image_url="https://cdn.example/okc.jpg",
    )
    track_b = Track.objects.create(title="Paranoid Android", artist=artist_b, album=album_b)
    Scrobble.objects.create(
        track=track_b,
        played_at=datetime.now(tz=timezone.utc),
        source_user=user_b.username,
    )

    client = Client()
    client.force_login(user_a)
    html = client.get("/").content.decode()

    assert "masterpiece" in html
    assert "/grafana/d/music-overview/music-dashboard-last-fm" in html
    assert "Daft Punk" in html
    assert "https://cdn.example/discovery.jpg" in html
    assert "cover-fallback.png" in html
    assert "Radiohead" not in html
    assert "Paranoid Android" not in html
