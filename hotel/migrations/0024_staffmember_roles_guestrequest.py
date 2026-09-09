import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0023_reservation_guest_access_code_posorder_placed_by_guest'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name='staffmember',
            name='role',
            field=models.CharField(
                max_length=24,
                choices=[
                    ('manager', 'Manager / Directeur'),
                    ('receptionist', 'Receptionniste'),
                    ('server', 'Serveur / Barman'),
                    ('housekeeping', 'Gouvernante'),
                    ('accountant', 'Comptable'),
                    ('kitchen', 'Cuisine'),
                    ('maintenance_staff', 'Maintenance'),
                ],
            ),
        ),
        migrations.CreateModel(
            name='GuestRequest',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('request_type', models.CharField(choices=[
                    ('towels', 'Serviettes / linge'),
                    ('cleaning', 'Nettoyage de la chambre'),
                    ('maintenance', 'Intervention technique'),
                    ('reception', 'Appel reception'),
                    ('other', 'Autre demande'),
                ], max_length=24)),
                ('message', models.CharField(blank=True, max_length=280)),
                ('status', models.CharField(choices=[
                    ('new', 'Nouvelle'),
                    ('acknowledged', 'Prise en compte'),
                    ('in_progress', 'En cours'),
                    ('done', 'Terminee'),
                    ('cancelled', 'Annulee'),
                ], default='new', max_length=20)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('resolved_at', models.DateTimeField(blank=True, null=True)),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='guest_requests', to='hotel.establishment')),
                ('handled_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ('reservation', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='guest_requests', to='hotel.reservation')),
                ('room', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='guest_requests', to='hotel.room')),
            ],
            options={
                'ordering': ('status', '-created_at'),
            },
        ),
    ]
