import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """Parametres de la plateforme (menu Parametres de la console) : en-tete des recus d'abonnement."""

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('hotel', '0039_notification_action_link'),
    ]

    operations = [
        migrations.CreateModel(
            name='PlatformSettings',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('company_name', models.CharField(default='Digit.Hotels', max_length=120)),
                ('tagline', models.CharField(blank=True, default='by Chrismaz · logiciel de gestion hôtelière', max_length=160)),
                ('address', models.CharField(blank=True, max_length=240)),
                ('phone', models.CharField(blank=True, max_length=60)),
                ('email', models.CharField(blank=True, max_length=120)),
                ('website', models.CharField(blank=True, max_length=160)),
                ('legal_ids', models.CharField(blank=True, max_length=200)),
                ('receipt_footer', models.CharField(blank=True, default='Merci pour votre confiance.', max_length=240)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Paramètres de la plateforme',
                'verbose_name_plural': 'Paramètres de la plateforme',
            },
        ),
    ]
