from django.db import migrations, models


class Migration(migrations.Migration):
    """En-tete des documents de l'hotel (Parametres du Manager) et effet applique des validations."""

    dependencies = [
        ('hotel', '0040_platform_settings'),
    ]

    operations = [
        migrations.AddField(
            model_name='establishment',
            name='receipt_header',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name='managerapproval',
            name='applied_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='managerapproval',
            name='applied_summary',
            field=models.CharField(blank=True, max_length=240),
        ),
    ]
