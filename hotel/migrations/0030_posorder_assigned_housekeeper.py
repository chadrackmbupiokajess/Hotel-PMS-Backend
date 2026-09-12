import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0029_housekeepingclosure'),
    ]

    operations = [
        migrations.AddField(
            model_name='posorder',
            name='assigned_housekeeper',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='pos_orders_to_deliver',
                to='hotel.staffmember',
            ),
        ),
        migrations.AlterField(
            model_name='posorder',
            name='status',
            field=models.CharField(
                choices=[
                    ('open', 'Ouverte'),
                    ('held', 'En attente'),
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
    ]
