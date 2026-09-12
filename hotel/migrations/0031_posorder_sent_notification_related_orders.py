import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0030_posorder_assigned_housekeeper'),
    ]

    operations = [
        migrations.AlterField(
            model_name='posorder',
            name='status',
            field=models.CharField(
                choices=[
                    ('open', 'Ouverte'),
                    ('held', 'En attente'),
                    ('sent', 'Envoyee'),
                    ('received', 'Recue'),
                    ('preparing', 'En preparation'),
                    ('ready', 'Prete'),
                    ('served', 'Servie'),
                    ('guest_received', 'Recue par le client'),
                    ('paid', 'Paye'),
                    ('room_charged', 'Transfere sur chambre'),
                    ('refunded', 'Remboursee'),
                    ('void', 'Annule'),
                ],
                max_length=24,
            ),
        ),
        migrations.AddField(
            model_name='notification',
            name='related_order_ids',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AlterModelOptions(
            name='guestrequest',
            options={'ordering': ('-created_at',)},
        ),
    ]
