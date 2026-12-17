from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ledger', '0032_accountingsettings_consignment_out_account_and_more'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='journalentry',
            name='posted_has_number',
        ),
        migrations.AddConstraint(
            model_name='journalentry',
            constraint=models.CheckConstraint(
                condition=models.Q(('state__in', ('draft', 'to_approve', 'approved')))
                | models.Q(('state', 'cancelled'))
                | ~models.Q(('number', '')),
                name='posted_has_number',
            ),
        ),
    ]
