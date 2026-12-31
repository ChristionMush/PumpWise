from django.db import migrations, models


class Migration(migrations.Migration):
    """A per-business switch (module "second_shift_approval"), off everywhere: a second shift less than 8 hours after
    the last one needs a manager's permission. Off in both Marks, so no saved Mark changes."""

    dependencies = [
        ("tenants", "0025_tenant_fuel_report"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="second_shift_approval",
            field=models.BooleanField(default=False),
        ),
    ]
