from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hotel', '0025_foliocharge_created_by'),
    ]

    operations = [
        migrations.AlterField(
            model_name='foliocharge',
            name='service',
            field=models.CharField(
                choices=[
                    ('accommodation', 'Hebergement'),
                    ('restaurant', 'Restaurant'),
                    ('bar', 'Bar'),
                    ('laundry', 'Blanchisserie'),
                    ('deposit', 'Acompte'),
                    ('payment', 'Paiement'),
                    ('refund', 'Remboursement'),
                ],
                max_length=24,
            ),
        ),
    ]
