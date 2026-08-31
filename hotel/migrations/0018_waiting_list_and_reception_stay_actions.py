from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('hotel', '0017_groupbooking_reservation_group_booking'),
    ]

    operations = [
        migrations.AddField(
            model_name='guest',
            name='company',
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.AddField(
            model_name='reservation',
            name='actual_departure_date',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='reservation',
            name='no_show_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name='reservation',
            name='status',
            field=models.CharField(choices=[('pending', 'En attente'), ('confirmed', 'Confirmee'), ('checked_in', 'Check-in'), ('checked_out', 'Check-out'), ('no_show', 'No-show'), ('canceled', 'Annulee')], default='pending', max_length=20),
        ),
        migrations.CreateModel(
            name='WaitingListEntry',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('guest_name', models.CharField(max_length=160)),
                ('guest_phone', models.CharField(blank=True, max_length=40)),
                ('guest_email', models.EmailField(blank=True, max_length=254)),
                ('company', models.CharField(blank=True, max_length=160)),
                ('room_category', models.CharField(blank=True, max_length=80)),
                ('arrival_date', models.DateField()),
                ('departure_date', models.DateField()),
                ('rooms_count', models.PositiveIntegerField(default=1)),
                ('notes', models.CharField(blank=True, max_length=240)),
                ('status', models.CharField(choices=[('waiting', 'En attente'), ('contacted', 'Contacte'), ('converted', 'Convertie'), ('canceled', 'Annulee')], default='waiting', max_length=20)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='created_waiting_list_entries', to=settings.AUTH_USER_MODEL)),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='waiting_list_entries', to='hotel.establishment')),
            ],
            options={
                'ordering': ('status', 'arrival_date', '-created_at'),
            },
        ),
    ]
