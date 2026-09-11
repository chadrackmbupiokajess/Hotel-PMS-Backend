import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0027_alter_guestrequest_id'),
    ]

    operations = [
        migrations.AddField(
            model_name='guestrequest',
            name='assigned_to',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='guest_requests_assigned',
                to='hotel.staffmember',
            ),
        ),
    ]
