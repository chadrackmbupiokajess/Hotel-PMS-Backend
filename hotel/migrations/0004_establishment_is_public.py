# Generated for Digit.Hotels by Chrismaz public hotel pages.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0003_establishment_active_default'),
    ]

    operations = [
        migrations.AddField(
            model_name='establishment',
            name='is_public',
            field=models.BooleanField(default=False),
        ),
    ]
