# Item #11: backfill the new "Input VAT -- Unmatched (Pending ETA Match)" account (110405,
# added to apps.core.management.coa.CHART/DEFAULT_ACCOUNTS) for every company that already
# exists -- sync_chart()/sync_settings() only wire this up for companies created from here on,
# so an existing company would otherwise have no account for billing.services.post_invoice to
# route withheld vendor-bill input VAT into.
#
# Idempotent: skips a company that already has account 110405, or that has no "1104" group
# account to hang it off (predates the standard COA template entirely).
from django.db import migrations


def forwards(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    Account = apps.get_model("ledger", "Account")
    AccountingSettings = apps.get_model("ledger", "AccountingSettings")

    for company in Company.objects.all():
        if Account.objects.filter(company=company, code="110405").exists():
            continue
        parent = Account.objects.filter(company=company, code="1104").first()
        if not parent:
            continue
        account = Account.objects.create(
            company=company, code="110405", name="Input VAT — Unmatched (Pending ETA Match)",
            name_ar="ضريبة مدخلات غير مطابقة (في انتظار مطابقة الفاتورة الإلكترونية)",
            parent=parent, account_class=parent.account_class, account_type="tax_input",
            level=parent.level + 1, is_control=True,
        )
        AccountingSettings.objects.filter(company=company, vat_input_unmatched_account__isnull=True).update(
            vat_input_unmatched_account=account)


def backwards(apps, schema_editor):
    # Not reversible in a meaningful way (would re-create the pre-item-#11 withholding gap).
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('ledger', '0021_accountingsettings_vat_input_unmatched_account'),
        ('core', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
