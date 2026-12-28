from django.db import migrations, models


class Migration(migrations.Migration):
    """Where a tank's Fuel Report starts: the first month and what the fuel in it then cost. Blank on every tank."""

    dependencies = [
        ("stations", "0008_nozzle_also_draws_from"),
    ]

    operations = [
        migrations.AddField(
            model_name="tank",
            name="cost_start_month",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="tank",
            name="cost_start_rate",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True),
        ),
        migrations.AddConstraint(
            model_name="tank",
            constraint=models.CheckConstraint(
                condition=models.Q(("cost_start_rate__isnull", True), ("cost_start_rate__gt", 0), _connector="OR"), name="tank_cost_start_rate_positive"
            ),
        ),
    ]
