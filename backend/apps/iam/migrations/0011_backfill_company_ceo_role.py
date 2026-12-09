"""Backfill the new "Company CEO (read-only)" role (lets a company's own top executive sign in
and see everything about that one company -- same permission set as Auditor, nothing that
creates/posts/manages/decides anything, no cross-company reach) onto every already-existing
company. New companies get it for free from DEFAULT_ROLES in setup_company.setup(); this
migration only catches up companies that existed before this role did. Same backfill pattern as
0007_backfill_department_roles."""
from decimal import Decimal

from django.db import migrations

from apps.iam.permissions_catalog import DEFAULT_ROLES

ROLE_NAME = "Company CEO (read-only)"


def forwards(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    Role = apps.get_model("iam", "Role")
    level, perms, limit = next((lv, p, lim) for name, lv, p, lim in DEFAULT_ROLES if name == ROLE_NAME)
    for company in Company.objects.all():
        if not Role.objects.filter(company=company, name=ROLE_NAME).exists():
            Role.objects.create(company=company, name=ROLE_NAME, level=level, permissions=sorted(set(perms)),
                                approval_limit=Decimal(limit) if limit is not None else None)


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("iam", "0010_user_notify_email_enabled"),
    ]

    operations = [
        migrations.RunPython(forwards, noop),
    ]
