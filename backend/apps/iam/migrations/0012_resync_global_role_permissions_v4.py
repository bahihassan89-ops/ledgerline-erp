"""Re-apply the current GLOBAL_DEFAULT_ROLES bundles onto the already-seeded GlobalRole rows.

Adds company.deactivate (see/decide a company-deactivation request -- one of the three required
sign-offs) to Central Financial Controller, Central Accounting Manager, and CEO. Same resync
pattern as 0004/0005/0009."""
from django.db import migrations

from apps.iam.permissions_catalog import GLOBAL_DEFAULT_ROLES


def resync_global_roles(apps, schema_editor):
    GlobalRole = apps.get_model("iam", "GlobalRole")
    for name, level, permissions in GLOBAL_DEFAULT_ROLES:
        GlobalRole.objects.update_or_create(
            name=name, defaults={"level": level, "permissions": sorted(permissions)})


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("iam", "0011_backfill_company_ceo_role"),
    ]
    operations = [
        migrations.RunPython(resync_global_roles, noop),
    ]
