import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('hotel', '0033_staffsessiontoken'),
    ]

    operations = [
        migrations.AddField(
            model_name='establishment',
            name='created_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='created_establishments',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
