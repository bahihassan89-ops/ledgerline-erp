# Generated manually to match Django's migration format for the AccountingSettings.future_date_policy
# field added for item #36 (future-dated document control).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ledger', '0016_alter_account_account_type_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='accountingsettings',
            name='future_date_policy',
            field=models.CharField(choices=[('allow', 'Allow'), ('warn', 'Warn'), ('block', 'Block')],
                                   default='allow', max_length=10),
        ),
    ]
