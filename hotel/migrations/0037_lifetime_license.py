from django.db import migrations, models


class Migration(migrations.Migration):
    """Licence a vie : paiement unique, plus aucune echeance."""

    dependencies = [
        ('hotel', '0036_subscriptionplan_billing_type'),
    ]

    operations = [
        migrations.AlterField(
            model_name='subscriptionplan',
            name='billing_type',
            field=models.CharField(
                choices=[('monthly', 'Par mois'), ('fixed', 'Forfait'), ('lifetime', 'A vie')],
                default='monthly',
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name='establishment',
            name='lifetime_license',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='subscriptionpayment',
            name='is_lifetime',
            field=models.BooleanField(default=False),
        ),
        migrations.AlterField(
            model_name='subscriptionpayment',
            name='period_end',
            field=models.DateField(blank=True, null=True),
        ),
    ]
