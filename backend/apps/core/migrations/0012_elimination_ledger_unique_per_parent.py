from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0011_project'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='company',
            constraint=models.UniqueConstraint(condition=models.Q(('is_elimination_ledger', True)), fields=('parent',), name='one_elimination_ledger_per_parent'),
        ),
    ]
