from django.db import migrations, models


class Migration(migrations.Migration):
    """A new kind of request: start another shift after a short break (choices only, no change in the database)."""

    dependencies = [
        ("operations", "0020_delivery_purchase_rate"),
    ]

    operations = [
        migrations.AlterField(
            model_name="undorequest",
            name="kind",
            field=models.CharField(choices=[("cash", "Change the cash handed in"), ("meters", "Change the end meter numbers"),
                                            ("reopen", "I ended my shift by mistake"), ("restart", "Start another shift after a short break")], max_length=10),
        ),
    ]
