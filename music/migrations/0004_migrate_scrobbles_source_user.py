"""Data migration to map existing Nyemoon scrobbles to the primary superuser."""

from __future__ import annotations

from django.conf import settings
from django.db import migrations


def forwards(apps, schema_editor) -> None:
    app_label, model_name = settings.AUTH_USER_MODEL.split(".")
    user_model = apps.get_model(app_label, model_name)
    profile_model = apps.get_model("music", "Profile")
    scrobble_model = apps.get_model("music", "Scrobble")

    superuser = user_model.objects.filter(is_superuser=True).order_by("id").first()
    if superuser is None:
        return

    scrobble_model.objects.filter(source_user="Nyemoon").update(source_user=superuser.username)
    profile_model.objects.get_or_create(
        user=superuser,
        defaults={"lastfm_username": "Nyemoon"},
    )


def backwards(apps, schema_editor) -> None:
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("music", "0003_profile"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
