"""Synchronization services for Last.fm scrobbles and artist tag caching."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from django.db import transaction
from django.db.models import Max, Q

from music.deezer import DeezerClient, DeezerError
from music.lastfm import LastFMClient, LastFMError, TrackScrobblePayload
from music.listenbrainz import ListenBrainzClient
from music.models import Album, Artist, Scrobble, Track

logger = logging.getLogger(__name__)

TAG_CACHE_TTL = timedelta(days=7)
IMAGE_CHECK_TTL = timedelta(days=30)


@dataclass(frozen=True)
class SyncResult:
    """Summary of a Last.fm sync run."""

    fetched: int
    created: int
    skipped: int
    tags_updated: int


@dataclass(frozen=True)
class EnrichResult:
    """Summary of an image enrichment run."""

    albums_checked: int
    albums_updated: int
    artists_checked: int
    artists_updated: int


def _needs_tag_refresh(artist: Artist, now: datetime, refresh_tags: bool) -> bool:
    if refresh_tags:
        return True
    if artist.tags_updated_at is None:
        return True
    return (now - artist.tags_updated_at) >= TAG_CACHE_TTL


def _upsert_scrobble(item: TrackScrobblePayload, source_user: str) -> tuple[Artist, bool]:
    artist, _ = Artist.objects.get_or_create(
        name=item.artist_name[:255],
        defaults={"mbid": item.artist_mbid[:36]},
    )
    if item.artist_mbid and not artist.mbid:
        artist.mbid = item.artist_mbid[:36]
        artist.save(update_fields=["mbid"])

    album: Album | None = None
    if item.album_title:
        album, _ = Album.objects.get_or_create(
            artist=artist,
            title=item.album_title[:255],
            defaults={
                "mbid": item.album_mbid[:36],
                "image_url": item.album_image_url[:500],
            },
        )
        album_updates: list[str] = []
        if item.album_mbid and not album.mbid:
            album.mbid = item.album_mbid[:36]
            album_updates.append("mbid")
        if item.album_image_url and not album.image_url:
            album.image_url = item.album_image_url[:500]
            album_updates.append("image_url")
        if album_updates:
            album.save(update_fields=album_updates)

    track, _ = Track.objects.get_or_create(
        artist=artist,
        title=item.track_title[:255],
        defaults={"album": album, "mbid": item.track_mbid[:36]},
    )
    track_updates: list[str] = []
    if album is not None and track.album_id is None:
        track.album = album
        track_updates.append("album")
    if item.track_mbid and not track.mbid:
        track.mbid = item.track_mbid[:36]
        track_updates.append("mbid")
    if track_updates:
        track.save(update_fields=track_updates)

    _, created = Scrobble.objects.get_or_create(
        source_user=source_user,
        track=track,
        played_at=item.played_at,
    )
    return artist, created


def sync_user_scrobbles(
    client: LastFMClient,
    source_user: str,
    full: bool = False,
    refresh_tags: bool = False,
    api_user: str | None = None,
) -> SyncResult:
    """Sync scrobbles for a Last.fm user incrementally (or full) and cache artist tags."""
    since: datetime | None = None
    if not full:
        since = (
            Scrobble.objects.filter(source_user=source_user)
            .aggregate(latest=Max("played_at"))
            .get("latest")
        )

    items = client.fetch_recent_tracks(user=api_user or source_user, since=since)

    created_count = 0
    skipped_count = 0
    artists_seen: dict[int, Artist] = {}

    with transaction.atomic():
        for item in items:
            artist, created = _upsert_scrobble(item, source_user=source_user)
            artists_seen[artist.id] = artist
            if created:
                created_count += 1
            else:
                skipped_count += 1

    now = datetime.now(tz=timezone.utc)
    tags_updated = 0
    for artist in artists_seen.values():
        if not _needs_tag_refresh(artist, now=now, refresh_tags=refresh_tags):
            continue
        try:
            tags = client.fetch_artist_top_tags(artist.name, max_tags=5)
        except LastFMError as exc:
            logger.warning("Failed to fetch tags for artist %r: %s", artist.name, exc)
            continue
        artist.tags = tags
        artist.tags_updated_at = now
        artist.save(update_fields=["tags", "tags_updated_at"])
        tags_updated += 1

    return SyncResult(
        fetched=len(items),
        created=created_count,
        skipped=skipped_count,
        tags_updated=tags_updated,
    )


def sync_listenbrainz_listens(
    client: ListenBrainzClient,
    source_user: str,
    full: bool = False,
    api_user: str | None = None,
) -> SyncResult:
    """Sync listens for a ListenBrainz user incrementally (or full)."""
    since: datetime | None = None
    if not full:
        since = (
            Scrobble.objects.filter(source_user=source_user)
            .aggregate(latest=Max("played_at"))
            .get("latest")
        )

    items = client.fetch_recent_listens(user=api_user or source_user, since=since)

    created_count = 0
    skipped_count = 0
    with transaction.atomic():
        for item in items:
            _, created = _upsert_scrobble(item, source_user=source_user)
            if created:
                created_count += 1
            else:
                skipped_count += 1

    return SyncResult(
        fetched=len(items),
        created=created_count,
        skipped=skipped_count,
        tags_updated=0,
    )


def enrich_missing_images(
    lastfm_client: LastFMClient | None,
    deezer_client: DeezerClient,
    limit: int | None = None,
    force: bool = False,
) -> EnrichResult:
    """Populate missing Album (Last.fm) and Artist (Deezer) image URLs."""
    now = datetime.now(tz=timezone.utc)
    stale_before = now - IMAGE_CHECK_TTL

    albums_checked = 0
    albums_updated = 0
    album_qs = Album.objects.select_related("artist").filter(image_url="")
    if not force:
        album_qs = album_qs.filter(
            Q(image_checked_at__isnull=True) | Q(image_checked_at__lt=stale_before)
        )
    album_qs = album_qs.order_by("id")
    if limit is not None:
        album_qs = album_qs[:limit]

    for album in album_qs:
        albums_checked += 1
        image_url = ""
        if lastfm_client is not None:
            try:
                image_url = lastfm_client.fetch_album_image(album.artist.name, album.title)
            except LastFMError as exc:
                logger.warning(
                    "Failed to fetch Last.fm album image for %s - %s: %s",
                    album.artist.name,
                    album.title,
                    exc,
                )

        if not image_url:
            try:
                image_url = deezer_client.fetch_album_image(album.artist.name, album.title)
            except DeezerError as exc:
                logger.warning(
                    "Failed to fetch Deezer album image for %s - %s: %s",
                    album.artist.name,
                    album.title,
                    exc,
                )

        album.image_checked_at = now
        update_fields = ["image_checked_at"]
        if image_url:
            album.image_url = image_url[:500]
            update_fields.append("image_url")
            albums_updated += 1
        album.save(update_fields=update_fields)

    artists_checked = 0
    artists_updated = 0
    artist_qs = Artist.objects.filter(image_url="")
    if not force:
        artist_qs = artist_qs.filter(
            Q(image_checked_at__isnull=True) | Q(image_checked_at__lt=stale_before)
        )
    artist_qs = artist_qs.order_by("id")
    if limit is not None:
        artist_qs = artist_qs[:limit]

    for artist in artist_qs:
        artists_checked += 1
        image_url = ""
        try:
            image_url = deezer_client.fetch_artist_image(artist.name)
        except DeezerError as exc:
            logger.warning("Failed to fetch artist image for %r: %s", artist.name, exc)

        artist.image_checked_at = now
        update_fields = ["image_checked_at"]
        if image_url:
            artist.image_url = image_url[:500]
            update_fields.append("image_url")
            artists_updated += 1
        artist.save(update_fields=update_fields)

    return EnrichResult(
        albums_checked=albums_checked,
        albums_updated=albums_updated,
        artists_checked=artists_checked,
        artists_updated=artists_updated,
    )
