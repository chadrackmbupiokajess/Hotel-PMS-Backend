import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """Plats cuisines geres par la Cuisine (disponible / termine, prix fixe par le Manager),
    zone de stock « Cuisine (ingredients) » et heure « Prete » des commandes."""

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('hotel', '0037_lifetime_license'),
    ]

    operations = [
        migrations.AlterField(
            model_name='stockproduct',
            name='zone',
            field=models.CharField(
                choices=[
                    ('restaurant', 'Restaurant'),
                    ('bar', 'Bar'),
                    ('laundry', 'Blanchisserie'),
                    ('housekeeping', 'Housekeeping'),
                    ('maintenance', 'Maintenance'),
                    ('kitchen', 'Cuisine (ingredients)'),
                ],
                max_length=24,
            ),
        ),
        migrations.AddField(
            model_name='stockproduct',
            name='is_prepared_dish',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='stockproduct',
            name='price_pending',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='stockproduct',
            name='description',
            field=models.CharField(blank=True, max_length=240),
        ),
        migrations.AddField(
            model_name='stockproduct',
            name='proposed_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='proposed_dishes',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='posorder',
            name='kitchen_ready_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
