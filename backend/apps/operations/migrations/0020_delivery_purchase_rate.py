from django.db import migrations, models


class Migration(migrations.Migration):
    """What a delivery cost per litre (module "fuel_report"). Blank on every delivery recorded so far: those with an
    invoice total get their rate from it when it is read (Delivery.rate), so nothing needs filling in here."""

    dependencies = [
        ("operations", "0019_delivery_value"),
    ]

    operations = [
        migrations.AddField(
            model_name="delivery",
            name="purchase_rate",
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True),
        ),
        migrations.AddConstraint(
            model_name="delivery",
            constraint=models.CheckConstraint(
                condition=models.Q(("purchase_rate__isnull", True), ("purchase_rate__gt", 0), _connector="OR"), name="delivery_purchase_rate_positive"
            ),
        ),
    ]
