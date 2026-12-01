"""Django Admin configuration for music models."""

from django.contrib import admin
from django.utils.html import format_html

from music.models import Album, Artist, Profile, Scrobble, Track


def _render_image_preview(url: str) -> str:
    if not url:
        return "-"
    return format_html(
        '<img src="{}" height="48" style="border-radius:4px;object-fit:cover;" />',
        url,
    )


@admin.register(Artist)
class ArtistAdmin(admin.ModelAdmin):
    list_display = ("image_preview", "name", "mbid", "tags_display", "tags_updated_at")
    search_fields = ("name", "mbid")
    list_filter = ("tags_updated_at",)
    readonly_fields = ("image_preview",)
    ordering = ("name",)

    @admin.display(description="Imagem")
    def image_preview(self, obj: Artist) -> str:
        return _render_image_preview(obj.image_url)

    @admin.display(description="Tags")
    def tags_display(self, obj: Artist) -> str:
        return ", ".join(obj.tags) if obj.tags else "-"


@admin.register(Album)
class AlbumAdmin(admin.ModelAdmin):
    list_display = ("image_preview", "title", "artist", "mbid")
    search_fields = ("title", "artist__name", "mbid")
    list_select_related = ("artist",)
    readonly_fields = ("image_preview",)
    ordering = ("artist__name", "title")

    @admin.display(description="Capa")
    def image_preview(self, obj: Album) -> str:
        return _render_image_preview(obj.image_url)


@admin.register(Track)
class TrackAdmin(admin.ModelAdmin):
    list_display = ("title", "artist", "album", "mbid")
    search_fields = ("title", "artist__name", "album__title", "mbid")
    list_filter = ("artist",)
    list_select_related = ("artist", "album")
    ordering = ("artist__name", "title")


@admin.register(Scrobble)
class ScrobbleAdmin(admin.ModelAdmin):
    list_display = ("played_at", "source_user", "track", "artist_name")
    search_fields = ("source_user", "track__title", "track__artist__name")
    list_filter = ("source_user", "played_at")
    list_select_related = ("track", "track__artist")
    date_hierarchy = "played_at"
    ordering = ("-played_at",)

    @admin.display(description="Artist", ordering="track__artist__name")
    def artist_name(self, obj: Scrobble) -> str:
        return obj.track.artist.name


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "lastfm_username")
    search_fields = ("user__username", "user__email", "lastfm_username")
    list_select_related = ("user",)
