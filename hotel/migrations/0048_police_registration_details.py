from django.db import migrations, models


def populate_adult_count(apps, schema_editor):
    Reservation = apps.get_model('hotel', 'Reservation')
    Reservation.objects.update(adult_count=models.F('guest_count'), child_count=0)


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0047_reservation_expected_arrival_time'),
    ]

    operations = [
        migrations.AddField('guest', 'origin_country', models.CharField(blank=True, max_length=80)),
        migrations.AddField('guest', 'origin_city', models.CharField(blank=True, max_length=120)),
        migrations.AddField('guest', 'residence_address', models.CharField(blank=True, max_length=240)),
        migrations.AddField('guest', 'identity_issuing_country', models.CharField(blank=True, max_length=80)),
        migrations.AddField('guest', 'identity_expiry_date', models.DateField(blank=True, null=True)),
        migrations.AddField('guest', 'emergency_contact_name', models.CharField(blank=True, max_length=160)),
        migrations.AddField('guest', 'emergency_contact_phone', models.CharField(blank=True, max_length=40)),
        migrations.AddField('guest', 'emergency_contact_relationship', models.CharField(blank=True, max_length=80)),
        migrations.AddField('reservation', 'adult_count', models.PositiveSmallIntegerField(default=1)),
        migrations.AddField('reservation', 'child_count', models.PositiveSmallIntegerField(default=0)),
        migrations.AddField('reservation', 'stay_purpose', models.CharField(blank=True, max_length=160)),
        migrations.AddField('reservation', 'police_registered_at', models.DateTimeField(blank=True, null=True)),
        migrations.AddField('reservation', 'police_registered_by', models.CharField(blank=True, max_length=160)),
        migrations.RunPython(populate_adult_count, migrations.RunPython.noop),
    ]
