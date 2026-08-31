# Generated for Digit.Hotels by Chrismaz production onboarding.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0002_staffmember'),
    ]

    operations = [
        migrations.AlterField(
            model_name='establishment',
            name='subscription_status',
            field=models.CharField(choices=[('trial', 'Essai'), ('active', 'Actif'), ('suspended', 'Suspendu')], default='active', max_length=20),
        ),
    ]
