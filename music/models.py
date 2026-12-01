"""Database models for Last.fm scrobbles and music metadata."""

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models


class Profile(models.Model):
    """Links a Django user to their external scrobble service username."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    lastfm_username = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ["user__username"]

    def __str__(self) -> str:
        return f"{self.user.username} ({self.lastfm_username or '-'})"


class Artist(models.Model):
    """Musical artist with cached Last.fm top tags."""

    name = models.CharField(max_length=255, unique=True)
    mbid = models.CharField(max_length=36, blank=True, default="", db_index=True)
    tags = ArrayField(models.CharField(max_length=100), default=list, blank=True)
    tags_updated_at = models.DateTimeField(null=True, blank=True)
    image_url = models.URLField(max_length=500, blank=True, default="")
    image_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Album(models.Model):
    """Album belonging to an artist."""

    title = models.CharField(max_length=255)
    artist = models.ForeignKey(Artist, on_delete=models.CASCADE, related_name="albums")
    mbid = models.CharField(max_length=36, blank=True, default="", db_index=True)
    image_url = models.URLField(max_length=500, blank=True, default="")
    image_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["title"]
        constraints = [
            models.UniqueConstraint(
                fields=["artist", "title"],
                name="uniq_album_artist_title",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.artist.name} - {self.title}"


class Track(models.Model):
    """Musical track belonging to an artist and optionally an album."""

    title = models.CharField(max_length=255)
    artist = models.ForeignKey(Artist, on_delete=models.CASCADE, related_name="tracks")
    album = models.ForeignKey(
        Album,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tracks",
    )
    mbid = models.CharField(max_length=36, blank=True, default="", db_index=True)

    class Meta:
        ordering = ["title"]
        constraints = [
            models.UniqueConstraint(
                fields=["artist", "title"],
                name="uniq_track_artist_title",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.artist.name} - {self.title}"


class Scrobble(models.Model):
    """Single play event (scrobble) stored in UTC."""

    track = models.ForeignKey(Track, on_delete=models.CASCADE, related_name="scrobbles")
    played_at = models.DateTimeField(db_index=True)
    source_user = models.CharField(max_length=150, db_index=True)

    class Meta:
        ordering = ["-played_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_user", "track", "played_at"],
                name="uniq_scrobble_user_track_played_at",
            ),
        ]
        indexes = [
            models.Index(fields=["played_at"], name="idx_scrobble_played_at"),
            models.Index(
                fields=["source_user", "-played_at"],
                name="idx_scrobble_user_played_at",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.source_user}: {self.track} @ {self.played_at.isoformat()}"
