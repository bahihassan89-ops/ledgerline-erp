# Item #8 (FC's Section 3 and Section 17 item 4 review): reopening a locked period, changing
# company settings, and running year-end close are now all CFO/CEO-level (Level 5) approval
# gates, unconditional (min_amount=0) like the bank-detail-change (0010) and
# tax-rate/ETA-settings-change (0014) rules before them -- these are not size-of-transaction
# risks. setup_company.py seeds the same rules for companies created going forward; this
# migration backfills every company that already exists.
#
# Idempotent: skips any company that already has the relevant rule.
from django.db import migrations

RULES = [
    ("period_reopen", "Reopen a locked period → CFO"),
    ("company_settings_change", "Company settings change → CFO"),
    ("year_end_close", "Year-end close → CFO"),
]


def forwards(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    ApprovalRule = apps.get_model("approvals", "ApprovalRule")

    for company in Company.objects.all():
        for doc_type, name in RULES:
            if not ApprovalRule.objects.filter(company=company, document_type=doc_type).exists():
                ApprovalRule.objects.create(
                    company=company, name=name, document_type=doc_type, min_amount=0, approver_levels=[5])


def backwards(apps, schema_editor):
    # Not reversible in a meaningful way (would re-open the no-approval-gate gap); no-op.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('approvals', '0016_doc_exists_trigger_period_reopen_etc'),
        ('core', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
