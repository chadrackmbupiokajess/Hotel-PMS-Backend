from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('hotel', '0042_public_site_content'),
    ]

    operations = [
        migrations.AddField(
            model_name='staffmember',
            name='must_change_password',
            field=models.BooleanField(default=False),
        ),
    ]
