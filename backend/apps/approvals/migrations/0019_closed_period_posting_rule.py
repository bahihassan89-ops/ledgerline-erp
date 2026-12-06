# Item #9 (FC's Section 17 item 4 review continued): posting into a closed period is now a
# CFO/CEO-level (Level 5) approval gate, unconditional (min_amount=0) like the other compliance
# rules before it (0010, 0014, 0017). setup_company.py seeds the same rule for companies created
# going forward; this migration backfills every company that already exists.
#
# Idempotent: skips any company that already has the rule.
from django.db import migrations


def forwards(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    ApprovalRule = apps.get_model("approvals", "ApprovalRule")

    for company in Company.objects.all():
        if not ApprovalRule.objects.filter(company=company, document_type="closed_period_posting").exists():
            ApprovalRule.objects.create(
                company=company, name="Post into a closed period → CFO", document_type="closed_period_posting",
                min_amount=0, approver_levels=[5])


def backwards(apps, schema_editor):
    # Not reversible in a meaningful way (would re-open the no-approval-gate gap); no-op.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('approvals', '0018_doc_exists_trigger_closed_period_posting'),
        ('core', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
