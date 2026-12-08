"""Re-apply the current GLOBAL_DEFAULT_ROLES bundles onto the already-seeded GlobalRole rows.

Adds report.consolidated_eliminate (running the intercompany elimination entry for a consolidation
group) to Central Financial Controller and CEO only -- not Central Accounting Manager, since
posting a group elimination entry is more sensitive than viewing a report. Same resync pattern as
0004/0005."""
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
        ("iam", "0008_role_is_business_approver"),
    ]
    operations = [
        migrations.RunPython(resync_global_roles, noop),
    ]
