"""Views for the masterpiece landing page, auth, Grafana proxy check, sync, and health."""

from __future__ import annotations

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.db import DatabaseError, connection
from django.db.models import Count
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from music.lastfm import LastFMClient, LastFMError
from music.listenbrainz import ListenBrainzClient, ListenBrainzError
from music.models import Album, Artist, Profile, Scrobble
from music.services import sync_listenbrainz_listens, sync_user_scrobbles

DISPLAY_TZ = ZoneInfo("America/Fortaleza")


def health(request: HttpRequest) -> JsonResponse:
    """Return service and database health status."""
    try:
        connection.ensure_connection()
    except DatabaseError:
        return JsonResponse({"status": "error", "db": "unavailable"}, status=503)
    return JsonResponse({"status": "ok", "db": "ok"})


@login_required
def dashboard(request: HttpRequest) -> HttpResponse:
    """Render the masterpiece landing page filtered by the authenticated user."""
    username = request.user.username
    qs = Scrobble.objects.filter(source_user=username).select_related("track", "track__artist")
    total_scrobbles = qs.count()
    unique_artists = qs.values("track__artist_id").distinct().count()
    unique_tracks = qs.values("track_id").distinct().count()
    latest_scrobble = qs.order_by("-played_at").first()
    latest_played_local = (
        latest_scrobble.played_at.astimezone(DISPLAY_TZ).strftime("%d/%m/%Y %H:%M")
        if latest_scrobble
        else "—"
    )

    since = timezone.now() - timedelta(days=30)
    top_albums = list(
        Album.objects.filter(
            tracks__scrobbles__source_user=username,
            tracks__scrobbles__played_at__gte=since,
        )
        .annotate(plays=Count("tracks__scrobbles"))
        .select_related("artist")
        .order_by("-plays", "title")[:12]
    )
    top_artists = list(
        Artist.objects.filter(
            tracks__scrobbles__source_user=username,
            tracks__scrobbles__played_at__gte=since,
        )
        .annotate(plays=Count("tracks__scrobbles"))
        .order_by("-plays", "name")[:12]
    )
    recent_scrobbles = [
        {
            "track_title": s.track.title,
            "artist_name": s.track.artist.name,
            "album_title": s.track.album.title if s.track.album else "",
            "cover_url": (
                s.track.album.image_url
                if s.track.album and s.track.album.image_url
                else s.track.artist.image_url
            ),
            "played_local": s.played_at.astimezone(DISPLAY_TZ).strftime("%d/%m %H:%M"),
        }
        for s in qs.select_related("track__album").order_by("-played_at")[:16]
    ]

    profile = Profile.objects.filter(user=request.user).first()
    display_user = (profile.lastfm_username if profile and profile.lastfm_username else "") or username

    return render(
        request,
        "music/dashboard.html",
        {
            "lastfm_user": display_user,
            "total_scrobbles": total_scrobbles,
            "unique_artists": unique_artists,
            "unique_tracks": unique_tracks,
            "latest_played_local": latest_played_local,
            "grafana_dashboard_url": "/grafana/d/music-overview/music-dashboard-last-fm",
            "top_albums": top_albums,
            "top_artists": top_artists,
            "recent_scrobbles": recent_scrobbles,
            "sync_status": request.GET.get("sync", ""),
        },
    )


def login_view(request: HttpRequest) -> HttpResponse:
    """Authenticate an existing masterpiece user."""
    if request.user.is_authenticated:
        return redirect("/")

    error = ""
    if request.method == "POST":
        identifier = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        user = authenticate(request, username=identifier, password=password)
        if user is None and "@" in identifier:
            user_model = get_user_model()
            matched = user_model.objects.filter(email__iexact=identifier).first()
            if matched is not None:
                user = authenticate(request, username=matched.username, password=password)

        if user is not None:
            login(request, user)
            next_url = request.POST.get("next") or request.GET.get("next") or "/"
            return redirect(next_url)
        error = "Usuário/e-mail ou senha inválidos."

    return render(
        request,
        "music/login.html",
        {
            "mode": "login",
            "error": error,
            "next": request.GET.get("next", "/"),
        },
    )


def register_view(request: HttpRequest) -> HttpResponse:
    """Register a new masterpiece user with email, password, and scrobble username."""
    if request.user.is_authenticated:
        return redirect("/")

    error = ""
    if request.method == "POST":
        email = (request.POST.get("email") or "").strip().lower()
        password = request.POST.get("password") or ""
        lastfm_username = (request.POST.get("lastfm_username") or "").strip()

        if not email or "@" not in email or len(password) < 4 or not lastfm_username:
            error = "Preencha e-mail válido, senha (mín. 4 caracteres) e usuário do ListenBrainz/Last.fm."
        else:
            user_model = get_user_model()
            if (
                user_model.objects.filter(username=email).exists()
                or user_model.objects.filter(email__iexact=email).exists()
            ):
                error = "Já existe uma conta cadastrada com esse e-mail."
            else:
                user = user_model.objects.create_user(
                    username=email,
                    email=email,
                    password=password,
                )
                Profile.objects.create(user=user, lastfm_username=lastfm_username)
                login(request, user)
                return redirect("/")

    return render(
        request,
        "music/login.html",
        {
            "mode": "register",
            "error": error,
            "next": "/",
        },
    )


@require_POST
def logout_view(request: HttpRequest) -> HttpResponse:
    """Log out the current user and redirect to /login/."""
    logout(request)
    return redirect("/login/")


def grafana_auth_check(request: HttpRequest) -> HttpResponse:
    """Forward-auth endpoint for Caddy -> Grafana SSO."""
    if not request.user.is_authenticated:
        return HttpResponse("Unauthorized", status=401)
    response = HttpResponse("OK", status=200)
    response["X-WEBAUTH-USER"] = request.user.username
    return response


@login_required
@require_POST
def trigger_sync(request: HttpRequest) -> HttpResponse:
    """Run an immediate incremental sync for the logged-in user."""
    profile = Profile.objects.filter(user=request.user).first()
    external_user = (
        (profile.lastfm_username if profile and profile.lastfm_username else "")
        or settings.LISTENBRAINZ_USER
        or settings.LASTFM_USER
    )
    if not external_user:
        return redirect("/?sync=missing_config")

    source_user = request.user.username
    if settings.LISTENBRAINZ_USER or not settings.LASTFM_API_KEY:
        try:
            client = ListenBrainzClient(user_token=settings.LISTENBRAINZ_TOKEN)
            result = sync_listenbrainz_listens(
                client=client,
                source_user=source_user,
                api_user=external_user,
            )
            return redirect(f"/?sync=ok&created={result.created}")
        except ListenBrainzError:
            return redirect("/?sync=error")

    try:
        lfm_client = LastFMClient(api_key=settings.LASTFM_API_KEY)
        result = sync_user_scrobbles(
            client=lfm_client,
            source_user=source_user,
            api_user=external_user,
        )
        return redirect(f"/?sync=ok&created={result.created}")
    except LastFMError:
        return redirect("/?sync=error")
