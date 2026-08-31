# Generated for Digit.Hotels by Chrismaz foundation.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name='Establishment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=160)),
                ('slug', models.SlugField(max_length=180, unique=True)),
                ('city', models.CharField(blank=True, max_length=120)),
                ('phone', models.CharField(blank=True, max_length=40)),
                ('email', models.EmailField(blank=True, max_length=254)),
                ('default_currency', models.CharField(default='USD', max_length=3)),
                ('local_currency', models.CharField(default='CDF', max_length=3)),
                ('tax_rate', models.DecimalField(decimal_places=2, default=16, max_digits=5)),
                ('subscription_status', models.CharField(choices=[('trial', 'Essai'), ('active', 'Actif'), ('suspended', 'Suspendu')], default='trial', max_length=20)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.CreateModel(
            name='Guest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('full_name', models.CharField(max_length=160)),
                ('phone', models.CharField(blank=True, max_length=40)),
                ('email', models.EmailField(blank=True, max_length=254)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='guests', to='hotel.establishment')),
            ],
            options={'ordering': ('full_name',)},
        ),
        migrations.CreateModel(
            name='RoomCategory',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=80)),
                ('nightly_rate', models.DecimalField(decimal_places=2, max_digits=10)),
                ('currency', models.CharField(default='USD', max_length=3)),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='room_categories', to='hotel.establishment')),
            ],
            options={
                'ordering': ('nightly_rate', 'name'),
                'unique_together': {('establishment', 'name')},
            },
        ),
        migrations.CreateModel(
            name='Room',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('number', models.CharField(max_length=12)),
                ('status', models.CharField(choices=[('available', 'Libre'), ('occupied', 'Occupée'), ('cleaning', 'En nettoyage'), ('out_of_service', 'Hors service')], default='available', max_length=24)),
                ('housekeeping_status', models.CharField(choices=[('dirty', 'Sale'), ('in_progress', 'En cours'), ('clean', 'Propre'), ('inspected', 'Inspectée')], default='inspected', max_length=24)),
                ('category', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='rooms', to='hotel.roomcategory')),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rooms', to='hotel.establishment')),
            ],
            options={
                'ordering': ('number',),
                'unique_together': {('establishment', 'number')},
            },
        ),
        migrations.CreateModel(
            name='Reservation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('arrival_date', models.DateField()),
                ('departure_date', models.DateField()),
                ('nightly_rate', models.DecimalField(decimal_places=2, max_digits=10)),
                ('deposit', models.DecimalField(decimal_places=2, default=0, max_digits=10)),
                ('currency', models.CharField(default='USD', max_length=3)),
                ('source', models.CharField(choices=[('walk_in', 'Walk-in'), ('phone', 'Téléphone'), ('email', 'Email'), ('website', 'Site web'), ('ota', 'Agence en ligne')], default='walk_in', max_length=20)),
                ('status', models.CharField(choices=[('pending', 'En attente'), ('confirmed', 'Confirmée'), ('checked_in', 'Check-in'), ('checked_out', 'Check-out'), ('canceled', 'Annulée')], default='pending', max_length=20)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='reservations', to='hotel.establishment')),
                ('guest', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='reservations', to='hotel.guest')),
                ('room', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='reservations', to='hotel.room')),
            ],
            options={'ordering': ('arrival_date', 'room__number')},
        ),
    ]
