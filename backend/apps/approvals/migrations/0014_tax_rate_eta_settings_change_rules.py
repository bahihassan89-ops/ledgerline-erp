# Item #3 (Ibrahim Aly / Financial Controller review, §17 item 5): Level 4 (Financial Controller)
# still owns the day-to-day tax/ETA connection (ledger.tax.manage, einvoice.settings.manage), but
# *changing* a tax rate or an ETA setting is compliance-sensitive enough to need a separate,
# CFO-level (Level 5) approval -- same rationale as the bank-detail-change rule (0010), and like
# that one this always matches (min_amount=0): these are not size-of-transaction risks. Mirrors the
# per-company backfill pattern from 0010_partner_bank_change_rule.py; new companies get the same
# rules going forward from setup_company.py.
#
# Idempotent: skips any company that already has the relevant rule.
from django.db import migrations


def forwards(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    ApprovalRule = apps.get_model("approvals", "ApprovalRule")

    for company in Company.objects.all():
        if not ApprovalRule.objects.filter(company=company, document_type="tax_rate_change").exists():
            ApprovalRule.objects.create(
                company=company, name="Tax rate change → CFO",
                document_type="tax_rate_change", min_amount=0, approver_levels=[5])
        if not ApprovalRule.objects.filter(company=company, document_type="eta_settings_change").exists():
            ApprovalRule.objects.create(
                company=company, name="ETA settings change → CFO",
                document_type="eta_settings_change", min_amount=0, approver_levels=[5])


def backwards(apps, schema_editor):
    # Not reversible in a meaningful way (would re-open the no-approval-gate gap); no-op.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('approvals', '0013_doc_exists_trigger_tax_rate_eta_settings'),
        ('core', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
