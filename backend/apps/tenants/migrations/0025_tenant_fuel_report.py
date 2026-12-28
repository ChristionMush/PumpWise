from django.db import migrations, models


class Migration(migrations.Migration):
    """A per-business switch (module "fuel_report"), off everywhere: purchase rates on deliveries and the owner's Fuel
    Report. Off in both Marks, so no saved Mark changes."""

    dependencies = [
        ("tenants", "0024_tenant_site_supervisors"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="fuel_report",
            field=models.BooleanField(default=False),
        ),
    ]
