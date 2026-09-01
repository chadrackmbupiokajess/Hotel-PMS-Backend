from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0020_pos_advanced_service_workflows'),
    ]

    operations = [
        migrations.AddField(
            model_name='roomassignment',
            name='team_name',
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name='roomassignment',
            name='final_validated_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='final_validated_room_assignments', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='roomassignment',
            name='final_validated_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='roomassignment',
            name='final_validation_note',
            field=models.CharField(blank=True, max_length=240),
        ),
        migrations.CreateModel(
            name='HousekeepingChecklistTemplate',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('linen_required', models.BooleanField(default=True)),
                ('bathroom_required', models.BooleanField(default=True)),
                ('minibar_required', models.BooleanField(default=True)),
                ('equipment_required', models.BooleanField(default=True)),
                ('security_required', models.BooleanField(default=True)),
                ('extra_items', models.CharField(blank=True, max_length=360)),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='housekeeping_checklist_templates', to='hotel.establishment')),
                ('room_category', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='housekeeping_checklist_templates', to='hotel.roomcategory')),
            ],
            options={
                'ordering': ('room_category__name', '-created_at'),
            },
        ),
        migrations.CreateModel(
            name='HousekeepingOfflineSync',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('device_label', models.CharField(max_length=120)),
                ('payload', models.JSONField(blank=True, default=dict)),
                ('status', models.CharField(choices=[('pending', 'En attente'), ('synced', 'Synchronise'), ('failed', 'Echec')], default='synced', max_length=20)),
                ('error_message', models.CharField(blank=True, max_length=240)),
                ('synced_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='housekeeping_offline_syncs', to='hotel.establishment')),
                ('synced_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ('-created_at', '-id'),
            },
        ),
        migrations.CreateModel(
            name='HousekeepingPhoto',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('photo_type', models.CharField(choices=[('before', 'Avant'), ('after', 'Apres'), ('incident', 'Incident')], max_length=20)),
                ('file_name', models.CharField(max_length=180)),
                ('storage_reference', models.CharField(blank=True, max_length=260)),
                ('note', models.CharField(blank=True, max_length=240)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('assignment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='photos', to='hotel.roomassignment')),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='housekeeping_photos', to='hotel.establishment')),
                ('room', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='housekeeping_photos', to='hotel.room')),
                ('uploaded_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ('-created_at', '-id'),
            },
        ),
        migrations.CreateModel(
            name='HousekeepingFieldReport',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('report_type', models.CharField(choices=[('linen', 'Linge'), ('lost_item', 'Objet oublie'), ('consumable', 'Consommable'), ('incident', 'Incident')], max_length=24)),
                ('title', models.CharField(max_length=160)),
                ('quantity', models.DecimalField(decimal_places=2, default=0, max_digits=8)),
                ('note', models.CharField(blank=True, max_length=240)),
                ('status', models.CharField(choices=[('open', 'Ouvert'), ('in_progress', 'En cours'), ('resolved', 'Resolu')], default='open', max_length=20)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('resolved_at', models.DateTimeField(blank=True, null=True)),
                ('assignment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='field_reports', to='hotel.roomassignment')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='housekeeping_field_reports', to=settings.AUTH_USER_MODEL)),
                ('establishment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='housekeeping_field_reports', to='hotel.establishment')),
                ('room', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='housekeeping_field_reports', to='hotel.room')),
            ],
            options={
                'ordering': ('status', '-created_at', '-id'),
            },
        ),
    ]
