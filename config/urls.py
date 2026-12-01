"""URL configuration for music-dashboard (masterpiece)."""

from django.contrib import admin
from django.urls import path

from music.views import (
    dashboard,
    grafana_auth_check,
    health,
    login_view,
    logout_view,
    register_view,
    trigger_sync,
)

urlpatterns = [
    path("", dashboard, name="dashboard"),
    path("login/", login_view, name="login"),
    path("register/", register_view, name="register"),
    path("logout/", logout_view, name="logout"),
    path("auth/grafana-check/", grafana_auth_check, name="grafana-auth-check"),
    path("sync/", trigger_sync, name="trigger-sync"),
    path("admin/", admin.site.urls),
    path("health", health, name="health"),
    path("health/", health, name="health-slash"),
]
