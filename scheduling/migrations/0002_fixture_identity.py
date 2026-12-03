from django.db import migrations, models


def backfill_fixtures(apps, schema_editor):
    Fixture = apps.get_model("scheduling", "Fixture")
    Match = apps.get_model("scheduling", "Match")
    database = schema_editor.connection.alias
    fixtures = {}
    matches = Match.objects.using(database).select_related("version").prefetch_related("sides__participants").order_by("pk")
    for match in matches.iterator(chunk_size=250):
        sides = sorted(
            (side.number, tuple(sorted(str(player.player_id) for player in side.participants.all())))
            for side in match.sides.all()
        )
        key = (match.version.event_id, match.round_number, tuple(sides))
        fixture = fixtures.get(key) if match.version.published_at else None
        if fixture is None:
            fixture = Fixture.objects.using(database).create(event_id=match.version.event_id)
            if match.version.published_at:
                fixtures[key] = fixture
        Match.objects.using(database).filter(pk=match.pk).update(fixture_id=fixture.id)


class Migration(migrations.Migration):
    dependencies = [("scheduling", "0001_initial")]
    operations = [
        migrations.CreateModel(
            name="Fixture",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("event", models.ForeignKey(on_delete=models.PROTECT, to="competitions.event")),
            ],
        ),
        migrations.AddField(
            model_name="match",
            name="fixture",
            field=models.ForeignKey(null=True, on_delete=models.PROTECT, related_name="revisions", to="scheduling.fixture"),
        ),
        migrations.RunPython(backfill_fixtures, migrations.RunPython.noop),
        migrations.RunSQL("SET CONSTRAINTS ALL IMMEDIATE", reverse_sql=migrations.RunSQL.noop),
        migrations.AlterField(
            model_name="match",
            name="fixture",
            field=models.ForeignKey(on_delete=models.PROTECT, related_name="revisions", to="scheduling.fixture"),
        ),
        migrations.AddConstraint(
            model_name="match",
            constraint=models.UniqueConstraint(fields=["fixture", "version"], name="schedule_fixture_per_version"),
        ),
    ]
