from decimal import Decimal

import pytest

from apps.billing import services as billing
from apps.billing.models import Invoice, InvoiceLine, Payment
from apps.core.exceptions import BusinessError
from apps.ledger import reports

from .conftest import D


def _enable_bad_debt_account(env):
    st = billing.gl.settings_for(env.c)
    st.bad_debt_expense_account = env.A["520301"]
    st.save(update_fields=["bad_debt_expense_account"])
    return st


def _post_invoice(env, amount=D(100), move_type="out_invoice", partner=None):
    is_customer = move_type in ("out_invoice", "out_refund")
    inv = Invoice.objects.create(company=env.c, move_type=move_type, partner=partner or (env.customer if is_customer else env.vendor),
                                 date=env.d(6, 1), currency_id="USD", reference="INV-WO")
    InvoiceLine.objects.create(invoice=inv, description="Goods", account=env.A["410101"], quantity=1,
                               unit_price=amount, tax=env.vat0_s if is_customer else env.exempt_p)
    return billing.post_invoice(inv, env.accountant)


def test_write_off_settles_invoice_and_posts_balanced_entry(env):
    _enable_bad_debt_account(env)
    inv = _post_invoice(env, D(100))
    alloc = billing.write_off_invoice(env.c, inv, D(100), env.cfo, reason="customer went bankrupt")
    inv.refresh_from_db()
    assert inv.amount_residual == D(0)
    assert inv.payment_state == "paid"
    assert alloc.write_off_entry_id and alloc.payment_id is None and alloc.credit_note_id is None
    entry = alloc.write_off_entry
    assert entry.state == "posted"
    lines = list(entry.lines.all())
    assert sum(l.debit for l in lines) == sum(l.credit for l in lines)
    st = billing.gl.settings_for(env.c)
    debit_accounts = {l.account_id for l in lines if l.debit}
    assert st.bad_debt_expense_account_id in debit_accounts


def test_write_off_partial_amount(env):
    _enable_bad_debt_account(env)
    inv = _post_invoice(env, D(100))
    billing.write_off_invoice(env.c, inv, D(40), env.cfo)
    inv.refresh_from_db()
    assert inv.amount_residual == D(60)
    assert inv.payment_state == "partial"


def test_write_off_rejects_vendor_bill(env):
    _enable_bad_debt_account(env)
    bill = _post_invoice(env, D(100), move_type="in_invoice", partner=env.vendor)
    with pytest.raises(BusinessError, match="customer invoices"):
        billing.write_off_invoice(env.c, bill, D(100), env.cfo)


def test_write_off_rejects_over_allocation(env):
    _enable_bad_debt_account(env)
    inv = _post_invoice(env, D(100))
    with pytest.raises(BusinessError, match="exceeds"):
        billing.write_off_invoice(env.c, inv, D(200), env.cfo)


def test_write_off_rejects_non_posted_invoice(env):
    _enable_bad_debt_account(env)
    inv = Invoice.objects.create(company=env.c, move_type="out_invoice", partner=env.customer, date=env.d(6, 1),
                                 currency_id="USD", reference="INV-DRAFT")
    with pytest.raises(BusinessError, match="posted"):
        billing.write_off_invoice(env.c, inv, D(10), env.cfo)


def test_write_off_rejects_zero_or_negative_amount(env):
    _enable_bad_debt_account(env)
    inv = _post_invoice(env, D(100))
    with pytest.raises(BusinessError, match="positive"):
        billing.write_off_invoice(env.c, inv, D(0), env.cfo)


def test_write_off_without_configured_account_fails_clearly(env):
    inv = _post_invoice(env, D(100))
    with pytest.raises(BusinessError, match="bad debt expense account"):
        billing.write_off_invoice(env.c, inv, D(100), env.cfo)


def test_aging_reflects_write_off_with_no_aging_code_changes(env):
    _enable_bad_debt_account(env)
    inv = _post_invoice(env, D(100))
    billing.write_off_invoice(env.c, inv, D(100), env.cfo)
    ag = billing.aging(env.c, "receivable", env.d(12, 31))
    assert D(ag["totals"]["total"]) == D(0)
    assert billing.subledger_reconciliation(env.c, env.d(12, 31))["receivable"]["reconciled"]


def test_write_off_api_endpoint_and_permission(env, api):
    _enable_bad_debt_account(env)
    inv = _post_invoice(env, D(100))
    cl = api(env.clerk)
    r = cl.post(f"/api/invoices/{inv.pk}/write-off/", {"amount": "100", "reason": "test"}, format="json")
    assert r.status_code == 403
    cl = api(env.controller)
    r = cl.post(f"/api/invoices/{inv.pk}/write-off/", {"amount": "100", "reason": "test"}, format="json")
    assert r.status_code == 200
    assert r.data["invoice"]["payment_state"] == "paid"


def test_write_off_not_exposed_on_vendor_bills(env, api):
    bill = _post_invoice(env, D(100), move_type="in_invoice", partner=env.vendor)
    cl = api(env.cfo)
    r = cl.post(f"/api/bills/{bill.pk}/write-off/", {"amount": "100"}, format="json")
    assert r.status_code in (403, 404, 405)


def test_ecl_provision_merged_into_ar_aging_report(env, api):
    st = billing.gl.settings_for(env.c)
    st.ecl_rate_current = D(0)
    st.ecl_rate_1_30 = D(0)
    st.ecl_rate_31_60 = D(0)
    st.ecl_rate_61_90 = D(0)
    st.ecl_rate_over_90 = D(50)
    st.save()
    inv = _post_invoice(env, D(200))
    inv.due_date = env.d(1, 1)
    inv.save(update_fields=["due_date"])
    cl = api(env.cfo)
    r = cl.get("/api/reports/ar-aging/", {"as_of": str(env.d(12, 31))})
    assert r.status_code == 200
    row = next(x for x in r.data["rows"] if x["partner_id"] == env.customer.pk)
    assert D(row["ecl_provision"]) == D(100)
    assert D(r.data["totals"]["ecl_provision"]) == D(100)


def test_ecl_provision_absent_from_ap_aging_report(env, api):
    bill = _post_invoice(env, D(100), move_type="in_invoice", partner=env.vendor)
    cl = api(env.cfo)
    r = cl.get("/api/reports/ap-aging/", {"as_of": str(env.d(12, 31))})
    assert r.status_code == 200
    assert "ecl_provision" not in r.data["totals"]
    for row in r.data["rows"]:
        assert "ecl_provision" not in row
