from django.db import migrations, models


class Migration(migrations.Migration):
    """A per-business switch (module "site_supervisors"), off everywhere: the owner and managers can add site
    supervisors who see only the screens chosen for them. Off in both Marks, so no saved Mark changes."""

    dependencies = [
        ('tenants', '0023_mark_2_low_stock_every_tank'),
    ]

    operations = [
        migrations.AddField(
            model_name='tenant',
            name='site_supervisors',
            field=models.BooleanField(default=False),
        ),
    ]
