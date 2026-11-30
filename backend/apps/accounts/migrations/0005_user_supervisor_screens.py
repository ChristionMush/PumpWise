from django.db import migrations, models


class Migration(migrations.Migration):
    """Site supervisors: a new role, and the screens chosen for each one. Nobody has the role until a business with the
    "site_supervisors" module adds one, so every existing account is unchanged."""

    dependencies = [
        ('accounts', '0004_remove_pesnat_mode'),
    ]

    operations = [
        migrations.AlterField(
            model_name='user',
            name='role',
            field=models.CharField(choices=[('platform_admin', 'Platform admin'), ('owner', 'Owner'), ('manager', 'Manager'),
                                            ('attendant', 'Attendant'), ('supervisor', 'Site supervisor')], max_length=20),
        ),
        migrations.AddField(
            model_name='user',
            name='screens',
            field=models.JSONField(blank=True, default=list),
        ),
    ]
