from django.db import migrations, models


class Migration(migrations.Migration):
    """Formules d'abonnement : par mois ou forfait (prix unique pour une duree en mois)."""

    dependencies = [
        ('hotel', '0035_subscription_billing'),
    ]

    operations = [
        migrations.AddField(
            model_name='subscriptionplan',
            name='billing_type',
            field=models.CharField(
                choices=[('monthly', 'Par mois'), ('fixed', 'Forfait')],
                default='monthly',
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name='subscriptionplan',
            name='duration_months',
            field=models.PositiveSmallIntegerField(default=1),
        ),
    ]
