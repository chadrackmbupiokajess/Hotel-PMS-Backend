from django.db import migrations, models


class Migration(migrations.Migration):
    """Lien d'action sur une notification (ex : fixer le prix d'un plat propose par la Cuisine)."""

    dependencies = [
        ('hotel', '0038_kitchen_dishes'),
    ]

    operations = [
        migrations.AddField(
            model_name='notification',
            name='action_link',
            field=models.CharField(blank=True, max_length=60),
        ),
    ]
