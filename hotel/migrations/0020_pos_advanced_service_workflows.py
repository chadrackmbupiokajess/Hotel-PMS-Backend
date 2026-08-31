from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('hotel', '0019_reception_documents_occupants_messages_handover_cash'),
    ]

    operations = [
        migrations.AddField(
            model_name='stockproduct',
            name='is_available',
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name='stockproduct',
            name='variants',
            field=models.CharField(blank=True, max_length=240),
        ),
        migrations.AddField(
            model_name='stockproduct',
            name='supplements',
            field=models.CharField(blank=True, max_length=240),
        ),
        migrations.CreateModel(
            name='PosTable',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=80)),
                ('area', models.CharField(blank=True, max_length=80)),
                ('seats', models.PositiveIntegerField(default=2)),
                ('status', models.CharField(choices=[('free', 'Libre'), ('occupied', 'Occupee'), ('reserved', 'Reservee')], default='free', max_length=20)),
                ('position_x', models.PositiveIntegerField(default=0)),
                ('position_y', models.PositiveIntegerField(default=0)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('assigned_server', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='assigned_pos_tables', to='hotel.staffmember')),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='pos_tables', to='hotel.establishment')),
            ],
            options={'ordering': ('area', 'name'), 'unique_together': {('establishment', 'name')}},
        ),
        migrations.AlterField(
            model_name='posorder',
            name='status',
            field=models.CharField(choices=[('open', 'Ouverte'), ('held', 'En attente'), ('received', 'Recue'), ('preparing', 'En preparation'), ('ready', 'Prete'), ('served', 'Servie'), ('paid', 'Paye'), ('room_charged', 'Transfere sur chambre'), ('refunded', 'Remboursee'), ('void', 'Annule')], max_length=24),
        ),
        migrations.AddField(
            model_name='posorder',
            name='assigned_server',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='pos_orders_served', to='hotel.staffmember'),
        ),
        migrations.AddField(
            model_name='posorder',
            name='discount_amount',
            field=models.DecimalField(decimal_places=2, default=0, max_digits=10),
        ),
        migrations.AddField(
            model_name='posorder',
            name='duplicate_prints',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='posorder',
            name='kitchen_printed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='posorder',
            name='manager_approval',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='pos_orders', to='hotel.managerapproval'),
        ),
        migrations.AddField(
            model_name='posorder',
            name='refunded_amount',
            field=models.DecimalField(decimal_places=2, default=0, max_digits=10),
        ),
        migrations.AddField(
            model_name='posorder',
            name='split_payments',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='posorder',
            name='table',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='orders', to='hotel.postable'),
        ),
        migrations.AddField(
            model_name='posorder',
            name='tip_amount',
            field=models.DecimalField(decimal_places=2, default=0, max_digits=10),
        ),
        migrations.AddField(
            model_name='posorderitem',
            name='options',
            field=models.CharField(blank=True, max_length=180),
        ),
        migrations.AddField(
            model_name='posorderitem',
            name='preparation_note',
            field=models.CharField(blank=True, max_length=180),
        ),
        migrations.AddField(
            model_name='posorderitem',
            name='supplement_amount',
            field=models.DecimalField(decimal_places=2, default=0, max_digits=10),
        ),
        migrations.CreateModel(
            name='PosCashSession',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('service', models.CharField(choices=[('restaurant', 'Restaurant'), ('bar', 'Bar'), ('laundry', 'Blanchisserie')], max_length=24)),
                ('station_name', models.CharField(max_length=120)),
                ('opening_float', models.DecimalField(decimal_places=2, default=0, max_digits=10)),
                ('closing_amount', models.DecimalField(decimal_places=2, default=0, max_digits=10)),
                ('currency', models.CharField(default='USD', max_length=3)),
                ('status', models.CharField(choices=[('open', 'Ouverte'), ('closed', 'Fermee')], default='open', max_length=20)),
                ('opened_at', models.DateTimeField(auto_now_add=True)),
                ('closed_at', models.DateTimeField(blank=True, null=True)),
                ('closed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='closed_pos_cash_sessions', to=settings.AUTH_USER_MODEL)),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='pos_cash_sessions', to='hotel.establishment')),
                ('opened_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='opened_pos_cash_sessions', to=settings.AUTH_USER_MODEL)),
                ('server', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='pos_cash_sessions', to='hotel.staffmember')),
            ],
            options={'ordering': ('status', '-opened_at', 'station_name')},
        ),
    ]
