# Item #9 (FC's Section 17 item 4 review continued): closed_period_posting is a brand-new
# DocumentType (maker-checker, CFO/CEO-level approval). As with every DocumentType before it,
# erp_approval_doc_exists() needs a matching CASE/WHEN branch, or the first ApprovalRequest insert
# for it crashes with "ERP-INTEGRITY: unknown document_type ...".
from django.db import migrations

SQL = r"""
CREATE OR REPLACE FUNCTION erp_approval_doc_exists() RETURNS trigger AS $$
DECLARE found boolean;
BEGIN
  CASE NEW.document_type
    WHEN 'sales_order' THEN
      SELECT EXISTS(SELECT 1 FROM sales_salesorder WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'purchase_order' THEN
      SELECT EXISTS(SELECT 1 FROM purchasing_purchaseorder WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'customer_invoice', 'vendor_bill', 'customer_return', 'vendor_return' THEN
      SELECT EXISTS(SELECT 1 FROM billing_invoice WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'payment' THEN
      SELECT EXISTS(SELECT 1 FROM billing_payment WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'journal_entry' THEN
      SELECT EXISTS(SELECT 1 FROM ledger_journalentry WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'inventory_count' THEN
      SELECT EXISTS(SELECT 1 FROM inventory_inventorycount WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'partner_bank_change' THEN
      SELECT EXISTS(SELECT 1 FROM partners_partnerbankchangerequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'tax_rate_change' THEN
      SELECT EXISTS(SELECT 1 FROM ledger_taxratechangerequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'eta_settings_change' THEN
      SELECT EXISTS(SELECT 1 FROM einvoice_etasettingschangerequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'period_reopen' THEN
      SELECT EXISTS(SELECT 1 FROM ledger_periodreopenrequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'company_settings_change' THEN
      SELECT EXISTS(SELECT 1 FROM core_companysettingschangerequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'year_end_close' THEN
      SELECT EXISTS(SELECT 1 FROM ledger_yearendcloserequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'closed_period_posting' THEN
      SELECT EXISTS(SELECT 1 FROM ledger_closedperiodpostingrequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    ELSE
      RAISE EXCEPTION 'ERP-INTEGRITY: unknown document_type %', NEW.document_type;
  END CASE;
  IF NOT found THEN
    RAISE EXCEPTION 'ERP-INTEGRITY: approval request references missing % % (company %)',
      NEW.document_type, NEW.document_id, NEW.company_id;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
"""

REVERSE = r"""
CREATE OR REPLACE FUNCTION erp_approval_doc_exists() RETURNS trigger AS $$
DECLARE found boolean;
BEGIN
  CASE NEW.document_type
    WHEN 'sales_order' THEN
      SELECT EXISTS(SELECT 1 FROM sales_salesorder WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'purchase_order' THEN
      SELECT EXISTS(SELECT 1 FROM purchasing_purchaseorder WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'customer_invoice', 'vendor_bill', 'customer_return', 'vendor_return' THEN
      SELECT EXISTS(SELECT 1 FROM billing_invoice WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'payment' THEN
      SELECT EXISTS(SELECT 1 FROM billing_payment WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'journal_entry' THEN
      SELECT EXISTS(SELECT 1 FROM ledger_journalentry WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'inventory_count' THEN
      SELECT EXISTS(SELECT 1 FROM inventory_inventorycount WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'partner_bank_change' THEN
      SELECT EXISTS(SELECT 1 FROM partners_partnerbankchangerequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'tax_rate_change' THEN
      SELECT EXISTS(SELECT 1 FROM ledger_taxratechangerequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'eta_settings_change' THEN
      SELECT EXISTS(SELECT 1 FROM einvoice_etasettingschangerequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'period_reopen' THEN
      SELECT EXISTS(SELECT 1 FROM ledger_periodreopenrequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'company_settings_change' THEN
      SELECT EXISTS(SELECT 1 FROM core_companysettingschangerequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    WHEN 'year_end_close' THEN
      SELECT EXISTS(SELECT 1 FROM ledger_yearendcloserequest WHERE id = NEW.document_id AND company_id = NEW.company_id) INTO found;
    ELSE
      RAISE EXCEPTION 'ERP-INTEGRITY: unknown document_type %', NEW.document_type;
  END CASE;
  IF NOT found THEN
    RAISE EXCEPTION 'ERP-INTEGRITY: approval request references missing % % (company %)',
      NEW.document_type, NEW.document_id, NEW.company_id;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;
"""


class Migration(migrations.Migration):
    # No dependency on "ledger" needed -- like 0016 before it, this only replaces the
    # erp_approval_doc_exists() function body; the CASE branch only matters once a row actually
    # tries to use this document_type, by which point ledger's own migrations (run independently,
    # same migrate invocation) will already have created the table.
    dependencies = [("approvals", "0017_period_reopen_settings_year_end_rules")]
    operations = [migrations.RunSQL(SQL, REVERSE)]
