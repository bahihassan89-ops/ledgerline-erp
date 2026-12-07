"""Item #28 -- FC's Section 21 review ("Known limitations and roadmap"): "Table tax (T2/T3) and
other ETA tax types (stamp tax, entertainment, etc.): only VAT (T1) and withholding (T4) are
calculated."

Scope confirmed with the user: a generic secondary tax field, mirroring the existing
withholding_tax/wht_amount pattern exactly -- InvoiceLine.other_tax/other_tax_amount, a flat
percentage of the line subtotal (same simple mechanics VAT already uses), posted to the Tax code's
own `account` (reusing the per-code account field -- no new shared global account), and reflected
in the ETA submission's taxableItems/tax_totals (generalised to read each code's actual eta_type
instead of the old hardcoded "T1"/"T4" literals, since an "other" tax can be T2 or T3 depending on
configuration). [Verify] this is deliberately NOT real excise-stacking math (e.g. VAT computed on a
table-tax-inclusive base) -- see Tax.Kind.OTHER's comment in apps.ledger.models. The exact taxable
base and stacking order for a specific excise scenario needs the tax advisor's confirmation before
relying on this for real table/entertainment tax use.
"""
import pytest
from rest_framework.test import APIClient

from apps.billing import services as billing
from apps.billing.models import Invoice, InvoiceLine
from apps.core.exceptions import BusinessError
from apps.einvoice import services as eta
from apps.ledger.models import Tax

from .conftest import D, tb


def client(env, user):
    c = APIClient()
    c.force_authenticate(user)
    c.credentials(HTTP_X_COMPANY=str(env.c.pk))
    return c


def make_other_tax(eg, code="TBL10-S", rate=10, scope="sale", eta_type="T2", account_code="210306"):
    return Tax.objects.create(company=eg.c, code=code, name=f"Table tax {rate}%", scope=scope, kind="other",
                              rate=rate, eta_type=eta_type, eta_subtype="TB01", account=eg.A[account_code])


def invoice_with_other_tax(eg, other_tax, qty=1, price=5000):
    inv = Invoice.objects.create(company=eg.c, move_type="out_invoice", partner=eg.customer, currency_id="EGP",
                                 date=eg.d(4, 12))
    InvoiceLine.objects.create(invoice=inv, product=eg.service, description=eg.service.name,
                               account=eg.A["410102"], quantity=qty, unit_price=price, tax=eg.T["VAT14-S"],
                               other_tax=other_tax)
    return billing.post_invoice(inv, eg.accountant)


def test_other_tax_adds_like_vat_and_posts_to_its_own_account(eg):
    table_tax = make_other_tax(eg)
    inv = invoice_with_other_tax(eg, table_tax, qty=1, price=5000)
    # 5000 + 14% VAT (700) + 10% table tax (500) = 6200 due from the customer
    assert inv.amount_tax == D(700) and inv.amount_total == D(5000 + 700 + 500)
    ln = inv.lines.get()
    assert ln.other_tax_amount == D(500)
    t = tb(eg)
    assert t["410102"] == D(-5000) and t["210301"] == D(-700) and t["210306"] == D(-500)
    assert t["110201"] == D(6200)  # AR control: 5000 + 700 VAT + 500 table tax


def test_other_tax_wrong_kind_rejected_on_invoice_line(eg):
    wrong = eg.T["WHT3-SRV-S"]  # a withholding code, not an "other" code
    inv = Invoice.objects.create(company=eg.c, move_type="out_invoice", partner=eg.customer, currency_id="EGP",
                                 date=eg.d(4, 12))
    InvoiceLine.objects.create(invoice=inv, product=eg.service, description=eg.service.name,
                               account=eg.A["410102"], quantity=1, unit_price=5000, tax=eg.T["VAT14-S"],
                               other_tax=wrong)
    with pytest.raises(BusinessError, match="other-tax code"):
        billing.post_invoice(inv, eg.accountant)


def test_other_tax_wrong_scope_rejected(eg):
    purchase_side = make_other_tax(eg, code="TBL10-P", scope="purchase", account_code="210306")
    inv = Invoice.objects.create(company=eg.c, move_type="out_invoice", partner=eg.customer, currency_id="EGP",
                                 date=eg.d(4, 12))
    InvoiceLine.objects.create(invoice=inv, product=eg.service, description=eg.service.name,
                               account=eg.A["410102"], quantity=1, unit_price=5000, tax=eg.T["VAT14-S"],
                               other_tax=purchase_side)
    with pytest.raises(BusinessError, match="other-tax code"):
        billing.post_invoice(inv, eg.accountant)


def test_credit_note_copies_other_tax(eg):
    table_tax = make_other_tax(eg)
    inv = invoice_with_other_tax(eg, table_tax)
    cn = billing.create_refund(inv, eg.cfo, reason_code="pricing_dispute", reason="price adjustment")
    assert cn.lines.get().other_tax_id == table_tax.pk


def test_eta_build_document_includes_other_tax_and_aggregates_by_its_real_eta_type(eg):
    """Two distinct "other" tax types (T2 table tax, T3 entertainment tax) on the same document must
    total up separately in tax_totals, keyed by each code's actual eta_type -- not a hardcoded
    literal, since einvoice.services previously only ever emitted "T1"/"T4"."""
    eg.eta.enabled = True
    eg.eta.save()
    table_tax = make_other_tax(eg, code="TBL10-S", rate=10, eta_type="T2")
    entertainment_tax = make_other_tax(eg, code="ENT5-S", rate=5, eta_type="T3", account_code="210306")
    inv = Invoice.objects.create(company=eg.c, move_type="out_invoice", partner=eg.customer, currency_id="EGP",
                                 date=eg.d(4, 12))
    InvoiceLine.objects.create(invoice=inv, product=eg.service, description=eg.service.name,
                               account=eg.A["410102"], quantity=1, unit_price=5000, tax=eg.T["VAT14-S"],
                               other_tax=table_tax)
    InvoiceLine.objects.create(invoice=inv, product=eg.service, description="Other line", account=eg.A["410102"],
                               quantity=1, unit_price=2000, tax=eg.T["VAT14-S"], other_tax=entertainment_tax)
    inv = billing.post_invoice(inv, eg.accountant)
    d = eta.build_document(inv, eg.eta)
    totals = {t["taxType"]: t["amount"] for t in d["taxTotals"]}
    assert totals["T1"] == 980  # 14% of (5000 + 2000)
    assert totals["T2"] == 500  # 10% of 5000
    assert totals["T3"] == 100  # 5% of 2000
    assert "T4" not in totals  # no withholding on this document
    ln1, ln2 = d["invoiceLines"]
    assert {x["taxType"]: x["amount"] for x in ln1["taxableItems"]} == {"T1": 700, "T2": 500}
    assert {x["taxType"]: x["amount"] for x in ln2["taxableItems"]} == {"T1": 280, "T3": 100}
    assert d["totalAmount"] == float(inv.amount_total) == 5000 + 2000 + 980 + 500 + 100


def test_tax_serializer_requires_the_matching_other_tax_account_type(eg):
    cl = client(eg, eg.cfo)
    # 210301 is tax_output (VAT), not other_tax_output -- must be rejected for an "other" sale code.
    r = cl.post("/api/taxes/", {"code": "TBL-BAD", "name": "Bad table tax", "scope": "sale", "kind": "other",
                                "rate": "10", "account": eg.A["210301"].pk}, format="json")
    assert r.status_code == 400 and "other_tax_output" in str(r.data)
    r = cl.post("/api/taxes/", {"code": "TBL-OK", "name": "Table tax", "scope": "sale", "kind": "other",
                                "rate": "10", "account": eg.A["210306"].pk}, format="json")
    assert r.status_code == 201, r.content[:300]


def test_other_tax_cannot_be_price_inclusive(eg):
    cl = client(eg, eg.cfo)
    r = cl.post("/api/taxes/", {"code": "TBL-INC", "name": "Table tax", "scope": "sale", "kind": "other",
                                "rate": "10", "account": eg.A["210306"].pk, "price_include": True}, format="json")
    assert r.status_code == 400 and "price-inclusive" in str(r.data)
