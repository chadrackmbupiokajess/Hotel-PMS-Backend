import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0028_guestrequest_assigned_to'),
    ]

    operations = [
        migrations.CreateModel(
            name='HousekeepingClosure',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('rooms_done', models.PositiveIntegerField(default=0)),
                ('requests_done', models.PositiveIntegerField(default=0)),
                ('notes', models.CharField(blank=True, max_length=240)),
                ('period_start', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='housekeeping_closures', to='hotel.establishment')),
                ('staff', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='housekeeping_closures', to='hotel.staffmember')),
            ],
            options={
                'ordering': ('-created_at', '-id'),
            },
        ),
    ]
