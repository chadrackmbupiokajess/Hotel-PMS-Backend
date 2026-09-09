import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('hotel', '0024_staffmember_roles_guestrequest'),
    ]

    operations = [
        migrations.AddField(
            model_name='foliocharge',
            name='created_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='folio_charges_created',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
