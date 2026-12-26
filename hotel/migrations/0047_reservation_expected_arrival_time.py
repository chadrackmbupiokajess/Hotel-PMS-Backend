from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0046_reservation_vat_enabled'),
    ]

    operations = [
        migrations.AddField(
            model_name='reservation',
            name='expected_arrival_time',
            field=models.TimeField(blank=True, null=True),
        ),
    ]
