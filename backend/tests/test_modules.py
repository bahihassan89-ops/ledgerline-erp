"""Cheques, bank reconciliation, fixed assets, FX revaluation, returns, landed costs, budgets,
recurring entries, imports, manufacturing, cash flow and the close checklist."""
from datetime import date, timedelta

import pytest

from apps.assets import services as fa
from apps.assets.models import Asset, AssetCategory
from apps.banking import services as bank
from apps.billing import services as billing
from apps.billing.models import Invoice, InvoiceLine, Payment
from apps.billing.revaluation import revalue
from apps.core.exceptions import BusinessError
from apps.core.models import AuditLog, ExchangeRate
from apps.inventory import services as stock
from apps.inventory.models import LandedCost, MoveType, Product, ProductValuation
from apps.ledger import checklist, reports
from apps.ledger import services as gl
from apps.ledger.models import FiscalYear, JournalEntry
from apps.manufacturing import services as mrp
from apps.manufacturing.models import Bom, BomComponent, BomOperation, ManufacturingOrder, WorkCenter
from apps.partners.models import Partner
from apps.planning.models import Budget, RecurringEntry
from apps.planning.services import budget_vs_actual, run_due, set_budget_lines
from apps.purchasing import services as purchasing
from apps.purchasing.models import PurchaseOrder, PurchaseOrderLine
from apps.sales import services as sales
from apps.sales.models import SalesOrder, SalesOrderLine

from .conftest import D, tb


def cust_invoice(env, amount, currency="EGP", day=(3, 1), rate=None):
    inv = Invoice.objects.create(company=env.c, move_type="out_invoice", partner=env.customer, currency_id=currency,
                                 date=env.d(*day), rate=rate or 1)
    InvoiceLine.objects.create(invoice=inv, product=env.service, description="Service", account=env.A["410102"],
                               quantity=1, unit_price=amount, tax=env.T["VAT0-EXP"])
    return billing.post_invoice(inv, env.accountant)


# ------------------------------------------------------------------ cheques

def test_cheque_received_cleared(eg):
    inv = cust_invoice(eg, 10000)
    p = Payment.objects.create(company=eg.c, direction="inbound", partner=eg.customer, journal=eg.J["BNK"],
                               date=eg.d(3, 5), amount=D(10000), currency_id="EGP", method="cheque",
                               cheque_number="123456", cheque_bank="CIB", cheque_due_date=eg.d(3, 20))
    billing.post_payment(p, eg.accountant, [(Invoice.objects.get(pk=inv.pk), D(10000))])
    t = tb(eg)
    assert t["110205"] == D(10000) and t.get("110201", 0) == 0 and t.get("110110", 0) == 0
    billing.cheque_deposit(p, eg.accountant)
    billing.cheque_clear(p, eg.accountant, eg.d(3, 21))
    t = tb(eg)
    assert t.get("110205", 0) == 0 and t["110110"] == D(10000)


def test_cheque_bounced_reopens_invoice(eg):
    inv = cust_invoice(eg, 8000)
    p = Payment.objects.create(company=eg.c, direction="inbound", partner=eg.customer, journal=eg.J["BNK"],
                               date=eg.d(3, 5), amount=D(8000), currency_id="EGP", method="cheque",
                               cheque_number="777", cheque_due_date=eg.d(3, 20))
    billing.post_payment(p, eg.accountant, [(Invoice.objects.get(pk=inv.pk), D(8000))])
    billing.cheque_bounce(p, eg.accountant, "insufficient funds")
    inv.refresh_from_db()
    p.refresh_from_db()
    assert inv.amount_residual == D(8000) and p.cheque_state == "bounced" and p.state == "cancelled"
    t = tb(eg)
    assert t["110201"] == D(8000) and t.get("110205", 0) == 0
    assert billing.subledger_reconciliation(eg.c, eg.d(12, 31))["receivable"]["reconciled"]


# ------------------------------------------------------------------ bank overdraft (item #16)

def test_overdraft_allow_is_default_and_unenforced(eg):
    """A company that hasn't opted in sees no change at all, however far the account runs below
    zero -- the default policy, and the default overdraft_limit (0), must leave existing behaviour
    untouched."""
    assert eg.c.accounting.overdraft_policy == "allow"
    pay = Payment.objects.create(company=eg.c, direction="outbound", partner=eg.vendor, journal=eg.J["BNK"],
                                 date=eg.d(3, 1), amount=D(5000), currency_id="EGP")
    billing.post_payment(pay, eg.accountant)
    assert gl.account_balance(eg.c, eg.A["110110"], eg.d(3, 1)) == D(-5000)


def test_overdraft_warn_policy_posts_but_logs_a_warning(eg):
    eg.c.accounting.overdraft_policy = "warn"
    eg.c.accounting.save()
    pay = Payment.objects.create(company=eg.c, direction="outbound", partner=eg.vendor, journal=eg.J["BNK"],
                                 date=eg.d(3, 1), amount=D(3000), currency_id="EGP")
    billing.post_payment(pay, eg.accountant)
    assert gl.account_balance(eg.c, eg.A["110110"], eg.d(3, 1)) == D(-3000)
    assert AuditLog.objects.filter(company=eg.c, action="overdraft_warning").exists()


def test_overdraft_block_policy_blocks_clerk_but_senior_can_override(eg):
    eg.c.accounting.overdraft_policy = "block"
    eg.c.accounting.save()
    pay = Payment.objects.create(company=eg.c, direction="outbound", partner=eg.vendor, journal=eg.J["BNK"],
                                 date=eg.d(3, 1), amount=D(4000), currency_id="EGP")
    with pytest.raises(BusinessError) as ei:
        billing.post_payment(pay, eg.accountant)
    assert ei.value.code == "overdraft"
    assert gl.account_balance(eg.c, eg.A["110110"], eg.d(3, 1)) == 0  # nothing posted
    pay.refresh_from_db()
    assert pay.state == "draft"
    # A Financial Controller (level 4+) -- here the CFO, level 5 -- may still post it.
    billing.post_payment(pay, eg.cfo)
    assert gl.account_balance(eg.c, eg.A["110110"], eg.d(3, 1)) == D(-4000)


def test_overdraft_respects_the_accounts_own_facility(eg):
    """A bank account with an agreed facility isn't flagged until it's actually exceeded."""
    eg.c.accounting.overdraft_policy = "block"
    eg.c.accounting.save()
    bank = eg.A["110110"]
    bank.overdraft_limit = D(5000)
    bank.save()
    pay = Payment.objects.create(company=eg.c, direction="outbound", partner=eg.vendor, journal=eg.J["BNK"],
                                 date=eg.d(3, 1), amount=D(4000), currency_id="EGP")
    billing.post_payment(pay, eg.accountant)  # -4000 is within the 5000 facility
    assert gl.account_balance(eg.c, eg.A["110110"], eg.d(3, 1)) == D(-4000)
    pay2 = Payment.objects.create(company=eg.c, direction="outbound", partner=eg.vendor, journal=eg.J["BNK"],
                                  date=eg.d(3, 2), amount=D(2000), currency_id="EGP")
    with pytest.raises(BusinessError):  # would reach -6000, past the 5000 facility
        billing.post_payment(pay2, eg.accountant)


def test_overdraft_checked_again_when_a_cheque_clears(eg):
    """post_payment for a cheque posts to the cheques-payable account (not bank/cash), so the
    overdraft check there is a no-op -- the real bank balance only moves, and so is only checked,
    when the cheque clears."""
    eg.c.accounting.overdraft_policy = "block"
    eg.c.accounting.save()
    pay = Payment.objects.create(company=eg.c, direction="outbound", partner=eg.vendor, journal=eg.J["BNK"],
                                 date=eg.d(3, 5), amount=D(4000), currency_id="EGP", method="cheque",
                                 cheque_number="555", cheque_due_date=eg.d(3, 20))
    billing.post_payment(pay, eg.accountant)  # bank untouched -- no overdraft check triggered yet
    assert gl.account_balance(eg.c, eg.A["110110"], eg.d(3, 5)) == 0
    with pytest.raises(BusinessError) as ei:
        billing.cheque_clear(pay, eg.accountant, eg.d(3, 21))
    assert ei.value.code == "overdraft"
    pay.refresh_from_db()
    assert pay.cheque_state == "issued"
    billing.cheque_clear(pay, eg.cfo, eg.d(3, 21))
    assert gl.account_balance(eg.c, eg.A["110110"], eg.d(3, 21)) == D(-4000)


# ------------------------------------------------------------------ bank reconciliation

def test_bank_reconciliation(eg):
    e = gl.create_entry(eg.c, eg.J["GEN"], eg.d(2, 28), [
        gl.LineSpec(account=eg.A["110110"], debit=D(50000)), gl.LineSpec(account=eg.A["310101"], credit=D(50000))],
        user=eg.cfo)
    gl.post_entry(e, eg.cfo)
    inv = cust_invoice(eg, 10000)
    p = Payment.objects.create(company=eg.c, direction="inbound", partner=eg.customer, journal=eg.J["BNK"],
                               date=eg.d(3, 3), amount=D(10000), currency_id="EGP", reference="TRF-9")
    billing.post_payment(p, eg.accountant, [(Invoice.objects.get(pk=inv.pk), D(10000))])
    out = Payment.objects.create(company=eg.c, direction="outbound", partner=eg.vendor, journal=eg.J["BNK"],
                                 date=eg.d(3, 30), amount=D(2000), currency_id="EGP")
    billing.post_payment(out, eg.accountant)  # not yet on the statement → outstanding payment
    csv = "Date,Description,Reference,Debit,Credit\n03/03/{y},Transfer from Cairo Retail TRF-9,TRF-9,,10000\n" \
          "31/03/{y},Bank charges,,25,\n".format(y=eg.d(1, 1).year)
    st = bank.import_csv(eg.c, eg.J["BNK"], csv, D(50000), D(59975), eg.accountant)
    assert bank.auto_match(st) == 1
    fee = st.lines.get(matched_line__isnull=True)
    bank.create_entry_for_line(fee, eg.A["520306"], eg.accountant)
    bank.close_statement(st)
    r = bank.reconciliation_report(eg.c, eg.J["BNK"], eg.d(3, 31))
    assert r["reconciled"] and D(r["outstanding_payments_total"]) == D(2000)
    assert D(r["balance_per_bank"]) == D(59975) and D(r["balance_per_books"]) == D(57975)


def test_candidates_scoped_to_statement_period(eg):
    """The `candidates` action must only offer unmatched GL bank lines within ±10 days of the
    statement's own date_from/date_to (matching auto_match's tolerance) -- not just the 200 most
    recently posted unmatched lines account-wide, which could crowd out an older statement's actual
    candidates entirely once the books had moved on."""
    from rest_framework.test import APIClient

    from apps.banking.models import BankStatement

    def bank_line(day, amount):
        e = gl.create_entry(eg.c, eg.J["GEN"], eg.d(*day), [
            gl.LineSpec(account=eg.A["110110"], debit=D(amount)),
            gl.LineSpec(account=eg.A["310101"], credit=D(amount))], user=eg.cfo)
        gl.post_entry(e, eg.cfo)

    bank_line((2, 15), 500)  # 14 days before date_from -> outside the ±10 day window
    bank_line((3, 5), 700)  # inside the statement period
    bank_line((4, 15), 900)  # 15 days after date_to -> outside the ±10 day window

    st = BankStatement.objects.create(company=eg.c, journal=eg.J["BNK"], date_from=eg.d(3, 1), date_to=eg.d(3, 31),
                                      opening_balance=D(0), closing_balance=D(0))

    cl = APIClient()
    cl.force_authenticate(eg.cfo)
    cl.credentials(HTTP_X_COMPANY=str(eg.c.pk))
    r = cl.get(f"/api/bank-statements/{st.pk}/candidates/")
    assert r.status_code == 200, r.content
    assert len(r.data) == 1
    assert D(r.data[0]["amount"]) == D(700)


def test_statement_must_add_up(eg):
    with pytest.raises(BusinessError, match="does not add up"):
        bank.import_csv(eg.c, eg.J["BNK"], "date,amount\n2026-03-01,100\n", D(0), D(90), eg.accountant)


# ------------------------------------------------------------------ fixed assets

def test_asset_depreciation_disposal_and_register(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Computers & IT")
    a = Asset.objects.create(company=eg.c, code="FA1", name="Server", category=cat, acquisition_date=eg.d(1, 10),
                             in_service_date=eg.d(1, 10), cost=D(36000), useful_life_months=36,
                             method="straight_line")
    e = gl.create_entry(eg.c, eg.J["GEN"], eg.d(1, 10), [
        gl.LineSpec(account=eg.A["120106"], debit=D(36000)), gl.LineSpec(account=eg.A["110110"], credit=D(36000))],
        user=eg.cfo)
    gl.post_entry(e, eg.cfo)
    fa.confirm(a, eg.cfo)
    assert a.lines.count() == 36 and sum(l.amount for l in a.lines.all()) == D(36000)
    fa.run_depreciation(eg.c, eg.d(6, 30), eg.cfo)
    assert tb(eg)["520501"] == D(6000)  # Jan–Jun at 1,000/month
    reg = fa.register(eg.c, eg.d(6, 30))
    assert reg["reconciled"] and D(reg["total_nbv"]) == D(30000)
    fa.dispose(a, eg.d(7, 31), D(32000), eg.A["110110"], eg.cfo)
    t = tb(eg)
    assert t["520501"] == D(7000) and t["420103"] == D(-3000)  # NBV 29,000 sold for 32,000
    assert t.get("120106", 0) == 0 and t.get("120206", 0) == 0


def test_asset_disposal_with_customer_invoice_charges_output_vat(eg):
    # Item #15 -- selling (not scrapping) a fixed asset has to go through a normal customer
    # invoice so the sale carries output VAT and an e-invoice, like any other sale, instead of a
    # bare cash-proceeds journal line with no VAT at all. Same figures as
    # test_asset_depreciation_disposal_and_register (NBV 29,000 sold for 32,000, gain 3,000) so
    # the disposal-side gain/loss result can be checked unchanged against the cash case.
    cat = AssetCategory.objects.get(company=eg.c, name="Computers & IT")
    a = Asset.objects.create(company=eg.c, code="FA9", name="Server", category=cat, acquisition_date=eg.d(1, 10),
                             in_service_date=eg.d(1, 10), cost=D(36000), useful_life_months=36,
                             method="straight_line")
    e = gl.create_entry(eg.c, eg.J["GEN"], eg.d(1, 10), [
        gl.LineSpec(account=eg.A["120106"], debit=D(36000)), gl.LineSpec(account=eg.A["110110"], credit=D(36000))],
        user=eg.cfo)
    gl.post_entry(e, eg.cfo)
    fa.confirm(a, eg.cfo)
    fa.run_depreciation(eg.c, eg.d(7, 31), eg.cfo)  # Jan-Jul = 7,000 accumulated -> NBV 29,000

    inv = fa.create_disposal_invoice(a, eg.d(7, 31), eg.customer, eg.service, eg.T["VAT14-S"], D(32000), eg.cfo)
    assert inv.move_type == "out_invoice" and inv.state == "draft"
    a.refresh_from_db()
    assert a.sale_invoice_id == inv.pk and a.state == "running"  # still in service -- not disposed yet

    with pytest.raises(BusinessError, match="must be posted"):
        fa.dispose(a, eg.d(7, 31), D(32000), None, eg.cfo)

    inv = billing.post_invoice(inv, eg.cfo)
    assert inv.state == "posted" and inv.amount_total == D("36480")  # 32,000 + 14% VAT
    line = inv.lines.get()
    assert line.account == eg.A["120106"] and line.subtotal == D(32000)

    a = fa.dispose(a, eg.d(7, 31), D(32000), None, eg.cfo)
    assert a.state == "disposed" and a.disposal_proceeds == D(32000)
    t = tb(eg)
    assert t["520501"] == D(7000) and t["420103"] == D(-3000)  # same gain as the cash-sale case
    assert t.get("120106", 0) == 0 and t.get("120206", 0) == 0
    assert t["110201"] == D(36480)  # AR debited by the invoice for proceeds + VAT
    assert t["210301"] == D(-4480)  # output VAT payable, 14% of 32,000
    assert billing.subledger_reconciliation(eg.c, eg.d(12, 31))["receivable"]["reconciled"]


def test_asset_disposal_invoice_rejects_second_invoice_and_proceeds_mismatch(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Computers & IT")
    a = Asset.objects.create(company=eg.c, code="FA10", name="Server", category=cat, acquisition_date=eg.d(1, 10),
                             in_service_date=eg.d(1, 10), cost=D(36000), useful_life_months=36,
                             method="straight_line")
    fa.confirm(a, eg.cfo)
    fa.create_disposal_invoice(a, eg.d(7, 31), eg.customer, eg.service, eg.T["VAT14-S"], D(32000), eg.cfo)
    with pytest.raises(BusinessError, match="already has a disposal invoice"):
        fa.create_disposal_invoice(a, eg.d(7, 31), eg.customer, eg.service, eg.T["VAT14-S"], D(1000), eg.cfo)
    a.refresh_from_db()
    inv = billing.post_invoice(a.sale_invoice, eg.cfo)
    assert inv.state == "posted"
    with pytest.raises(BusinessError, match="must match"):
        fa.dispose(a, eg.d(7, 31), D(99999), None, eg.cfo)  # doesn't match the posted invoice's line


# ------------------------------------------------------------------ VAT suspension clawback (item #18, Law 149/2026)

def test_vat_suspension_blocks_early_disposal_unless_controller_overrides(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Computers & IT")
    a = Asset.objects.create(company=eg.c, code="FA20", name="CNC Machine", category=cat, acquisition_date=eg.d(1, 10),
                             in_service_date=eg.d(1, 10), cost=D(100000), useful_life_months=60, method="straight_line",
                             vat_suspended_amount=D(5000), vat_suspension_date=eg.d(1, 10))
    fa.confirm(a, eg.cfo)
    with pytest.raises(BusinessError) as ei:
        fa.dispose(a, eg.d(6, 30), D(90000), eg.A["110110"], eg.accountant)
    assert ei.value.code == "vat_suspension_clawback"
    a.refresh_from_db()
    assert a.state == "running"
    fa.dispose(a, eg.d(6, 30), D(90000), eg.A["110110"], eg.cfo)
    a.refresh_from_db()
    assert a.state == "disposed"


def test_vat_suspension_clawback_does_not_apply_after_five_years(eg):
    # acquisition_date is set years before in_service_date/depreciation (this system's one fiscal
    # year only covers "this year") precisely so the five-year clock has already run out by a
    # disposal date still inside it -- a go-live asset bought long ago is a realistic case of this.
    cat = AssetCategory.objects.get(company=eg.c, name="Computers & IT")
    a = Asset.objects.create(company=eg.c, code="FA21", name="Press", category=cat,
                             acquisition_date=eg.d(1, 10).replace(year=eg.d(1, 10).year - 6),
                             in_service_date=eg.d(1, 10), cost=D(60000), useful_life_months=60, method="straight_line",
                             vat_suspended_amount=D(3000), vat_suspension_date=eg.d(1, 10))
    fa.confirm(a, eg.cfo)
    fa.dispose(a, eg.d(6, 30), D(0), None, eg.accountant)  # no override needed -- the five years have passed
    a.refresh_from_db()
    assert a.state == "disposed"


def test_vat_suspension_extension_capped_at_three_years(eg):
    from apps.assets.api import AssetSerializer
    cat = AssetCategory.objects.get(company=eg.c, name="Computers & IT")
    a = Asset.objects.create(company=eg.c, code="FA22", name="Lathe", category=cat, acquisition_date=eg.d(1, 10),
                             in_service_date=eg.d(1, 10), cost=D(50000), useful_life_months=60, method="straight_line")
    susp_date = eg.d(1, 10)
    s = AssetSerializer(a, data={"vat_suspended_amount": "2500", "vat_suspension_date": str(susp_date),
                                 "vat_suspension_expiry": str(susp_date.replace(year=susp_date.year + 4))},
                        partial=True, context={})
    assert not s.is_valid()
    assert "vat_suspension_expiry" in s.errors
    s2 = AssetSerializer(a, data={"vat_suspended_amount": "2500", "vat_suspension_date": str(susp_date),
                                  "vat_suspension_expiry": str(susp_date.replace(year=susp_date.year + 2))},
                         partial=True, context={})
    assert s2.is_valid(), s2.errors
    s3 = AssetSerializer(a, data={"vat_suspended_amount": "2500"}, partial=True, context={})
    assert not s3.is_valid()
    assert "vat_suspension_date" in s3.errors


def test_declining_balance_reaches_salvage(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Motor Vehicles")
    a = Asset.objects.create(company=eg.c, code="FA2", name="Truck", category=cat, acquisition_date=eg.d(1, 1),
                             in_service_date=eg.d(1, 1), cost=D(100000), salvage_value=D(10000),
                             useful_life_months=24, method="declining_balance", declining_rate=D(40))
    fa.confirm(a, eg.cfo)
    total = sum(l.amount for l in a.lines.all())
    assert total == D(90000)
    first = a.lines.first().amount
    assert first == D("3333.33")  # 100,000 × 40% / 12


def test_straight_line_small_remainder_long_life_reaches_full_term(eg):
    """Regression for a rounding bug: the old schedule used a constant rounded monthly amount plus a
    final plug (depreciable - monthly * (remaining - 1)). Whenever rounding pushed the monthly amount
    even a cent high, that excess compounded over many months and the final plug went negative, so it
    was silently dropped (only `amt > 0` lines were kept) -- under-running the schedule by a period and
    over-stating every prior month. Most visible on a small balance spread over a long life, which is
    exactly a 10-year (120-month) furniture/fixtures asset nearing full depreciation. Before the fix this
    produced 119 lines totalling 1.19 (19% over-depreciated) and stopped at 2035-11-30; it must now
    telescope to exactly the depreciable base and reach December of the final year."""
    cat = AssetCategory.objects.get(company=eg.c, name="Furniture & Fixtures")
    a = Asset.objects.create(company=eg.c, code="FAX", name="Tiny remainder item", category=cat,
                             acquisition_date=eg.d(1, 1), in_service_date=eg.d(1, 1), cost=D("1.00"),
                             useful_life_months=120, method="straight_line")
    fa.confirm(a, eg.cfo)
    lines = list(a.lines.order_by("date"))
    assert sum(l.amount for l in lines) == D("1.00")
    assert all(l.amount > 0 for l in lines)
    # 120 months from a January in-service date lands the final period in December, 9 years later.
    assert lines[-1].date == date(a.in_service_date.year + 9, 12, 31)


def test_tax_depreciation_pool(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Computers & IT")
    a = Asset.objects.create(company=eg.c, code="FA3", name="Laptops", category=cat, acquisition_date=eg.d(1, 1),
                             in_service_date=eg.d(1, 1), cost=D(20000), useful_life_months=36,
                             method="straight_line")
    fa.confirm(a, eg.cfo)
    rep = fa.tax_depreciation(eg.c, eg.d(1, 1).year)
    row = next(r for r in rep["rows"] if r["category"] == "Computers & IT")
    assert D(row["tax_depreciation"]) == D(10000) and D(row["closing_tax_basis"]) == D(10000)  # 50% of basis


def test_capex_from_bill(eg):
    b = Invoice.objects.create(company=eg.c, move_type="in_invoice", partner=eg.vendor, currency_id="EGP",
                               date=eg.d(2, 1), reference="FA-BILL")
    InvoiceLine.objects.create(invoice=b, description="Forklift", account=eg.A["120103"], quantity=1,
                               unit_price=150000, tax=eg.T["VAT14-P"])
    b = billing.post_invoice(b, eg.cfo)
    assert fa.unregistered_capex(eg.c).count() == 1
    a = fa.create_from_bill_line(b.lines.first(), eg.cfo)
    assert a.cost == D(150000) and a.category.name == "Machinery & Equipment"
    assert fa.unregistered_capex(eg.c).count() == 0


# ------------------------------------------------------------------ FX revaluation

def test_fx_revaluation_auto_reverses(eg):
    ExchangeRate.objects.create(company=eg.c, currency_id="USD", date=eg.d(1, 1), rate=D(48))
    ExchangeRate.objects.create(company=eg.c, currency_id="USD", date=eg.d(3, 31), rate=D(50))
    inv = cust_invoice(eg, 1000, currency="USD", day=(3, 10))  # booked 48,000 EGP
    entries = revalue(eg.c, eg.d(3, 31), eg.cfo)
    assert len(entries) == 1
    on_31 = {r["code"]: D(r["closing"]) for r in reports.trial_balance(eg.c, eg.d(1, 1), eg.d(3, 31))["rows"]}
    assert on_31["110201"] == D(50000) and on_31["420104"] == D(-2000)
    after = tb(eg)
    assert after["110201"] == D(48000) and after.get("420104", 0) == 0  # reversed on 1 April
    assert billing.subledger_reconciliation(eg.c, eg.d(3, 31))["receivable"]["reconciled"]
    with pytest.raises(BusinessError, match="already revalued"):
        revalue(eg.c, eg.d(3, 31), eg.cfo)


# ------------------------------------------------------------------ returns & landed cost

def _receive(eg, prod, qty, cost, day):
    return stock.receive(eg.c, prod, eg.wh, qty, cost, eg.d(*day), eg.cfo, counter_account=eg.A["320102"],
                         move_type=MoveType.OPENING)


def test_customer_return_to_stock(eg):
    _receive(eg, eg.item, 10, 400, (2, 1))
    so = SalesOrder.objects.create(company=eg.c, partner=eg.customer, date=eg.d(2, 5), currency_id="EGP",
                                   warehouse=eg.wh)
    SalesOrderLine.objects.create(order=so, product=eg.item, quantity=5, unit_price=1000, tax=eg.T["VAT14-S"])
    sales.confirm(so, eg.accountant)
    sales.deliver(so, eg.accountant, on_date=eg.d(2, 6))
    inv = billing.post_invoice(sales.create_invoice(so, eg.accountant, eg.d(2, 6)), eg.accountant)
    cn = billing.create_refund(inv, eg.cfo, reason_code="excess_quantity", reason="2 units returned", return_to_stock=True)
    ln = cn.lines.first()
    ln.quantity = 2
    ln.save()
    billing.post_invoice(cn, eg.cfo)
    assert ProductValuation.objects.get(product=eg.item).quantity == D(7)
    t = tb(eg)
    assert t["510101"] == D(1200) and t["110301"] == D(2800)  # COGS 3 × 400 remains


def test_editing_draft_return_keeps_order_line_link(eg):
    """A credit note is drafted with sales_line set by create_refund(); editing it (as the UI does to
    set the actual returned quantity) must not null that FK out, or the post-time partial-return check
    in _process_return() rejects it as having no originating order line."""
    from rest_framework.test import APIClient
    _receive(eg, eg.item, 10, 400, (2, 1))
    so = SalesOrder.objects.create(company=eg.c, partner=eg.customer, date=eg.d(2, 5), currency_id="EGP",
                                   warehouse=eg.wh)
    SalesOrderLine.objects.create(order=so, product=eg.item, quantity=5, unit_price=1000, tax=eg.T["VAT14-S"])
    sales.confirm(so, eg.accountant)
    sales.deliver(so, eg.accountant, on_date=eg.d(2, 6))
    inv = billing.post_invoice(sales.create_invoice(so, eg.accountant, eg.d(2, 6)), eg.accountant)
    cn = billing.create_refund(inv, eg.cfo, reason_code="excess_quantity", reason="units returned", return_to_stock=True)
    ln = cn.lines.first()
    assert ln.sales_line_id is not None

    cl = APIClient()
    cl.force_authenticate(eg.cfo)
    cl.credentials(HTTP_X_COMPANY=str(eg.c.pk))
    payload = {"lines": [{"id": ln.pk, "product": ln.product_id, "description": ln.description,
                          "account": ln.account_id, "quantity": "2", "unit_price": str(ln.unit_price),
                          "tax": ln.tax_id}]}
    r = cl.patch(f"/api/invoices/{cn.pk}/", payload, format="json")
    assert r.status_code == 200, r.content

    # _write_lines() deletes and recreates the line row (even when preserving FKs onto it), so re-fetch
    # rather than refresh_from_db() on the now-deleted original row.
    new_ln = cn.lines.get()
    assert new_ln.sales_line_id is not None  # not dropped by the edit
    assert new_ln.quantity == D(2)
    billing.post_invoice(cn, eg.cfo)  # would raise return_without_order before the fix
    assert ProductValuation.objects.get(product=eg.item).quantity == D(7)


def test_vendor_return_to_stock(eg):
    po = PurchaseOrder.objects.create(company=eg.c, partner=eg.vendor, date=eg.d(2, 1), currency_id="EGP",
                                      warehouse=eg.wh)
    PurchaseOrderLine.objects.create(order=po, product=eg.item, quantity=10, unit_price=500, tax=eg.T["VAT14-P"])
    purchasing.confirm(po, eg.cfo)
    purchasing.receive(po, eg.cfo, on_date=eg.d(2, 2))
    b = purchasing.create_bill(po, eg.cfo, eg.d(2, 3), "V-77")
    for ln in b.lines.all():
        ln.withholding_tax = None
        ln.save()
    b = billing.post_invoice(b, eg.cfo)
    dn = billing.create_refund(b, eg.cfo, reason_code="defective", reason="3 defective", return_to_stock=True)
    ln = dn.lines.first()
    ln.quantity = 3
    ln.save()
    billing.post_invoice(dn, eg.cfo)
    t = tb(eg)
    assert ProductValuation.objects.get(product=eg.item).quantity == D(7)
    assert t["110301"] == D(3500) and t.get("210102", 0) == 0
    assert t["210101"] == D(-(5700 - 1710))


def test_landed_cost_split_between_stock_and_cogs(eg):
    m = _receive(eg, eg.item, 10, 100, (2, 1))
    stock.issue(eg.c, eg.item, eg.wh, 4, eg.d(2, 3), eg.cfo, counter_account=eg.A["510101"])
    lc = LandedCost.objects.create(company=eg.c, date=eg.d(2, 5), description="Customs duty", amount=D(500))
    lc.moves.set([m])
    stock.post_landed_cost(lc, eg.cfo)
    t = tb(eg)
    assert t["110301"] == D(600 + 300) and t["510101"] == D(400 + 200) and t["210104"] == D(-500)
    v = stock.valuation_report(eg.c)
    assert D(v["total_value"]) == t["110301"]
    nxt = stock.issue(eg.c, eg.item, eg.wh, 6, eg.d(2, 6), eg.cfo, counter_account=eg.A["510101"])
    assert nxt.value == D(900)  # 6 units now carry 150 each


# ------------------------------------------------------------------ planning

def test_budget_vs_actual(eg):
    fy = FiscalYear.objects.get(company=eg.c)
    b = Budget.objects.create(company=eg.c, name="Budget 1", fiscal_year=fy)
    periods = list(fy.periods.order_by("number"))
    set_budget_lines(b, [{"account": eg.A["520201"].pk, "period": p.pk, "amount": "10000"} for p in periods])
    e = gl.create_entry(eg.c, eg.J["GEN"], eg.d(1, 31), [
        gl.LineSpec(account=eg.A["520201"], debit=D(12000)), gl.LineSpec(account=eg.A["110110"], credit=D(12000))],
        user=eg.cfo)
    gl.post_entry(e, eg.cfo)
    r = budget_vs_actual(b, eg.d(1, 1), eg.d(1, 31))
    row = next(x for x in r["rows"] if x["code"] == "520201")
    assert D(row["budget"]) == D(10000) and D(row["actual"]) == D(12000) and row["favourable"] is False


def test_reports_catalogue_works_without_any_budget(eg):
    """Item #20 -- FC review (Section 16, Reports catalogue): "Most of our companies do not have a
    complete budget, so reporting must not depend on budgets." The `eg` fixture never creates a
    Budget (only the demo-seed company does -- see seed_demo_eg.py), so every other test in this
    file already exercises this incidentally; this one makes the guarantee explicit so a future
    change that quietly couples some report to Budget data fails loudly here instead."""
    assert not Budget.objects.filter(company=eg.c).exists()
    period = FiscalYear.objects.get(company=eg.c).periods.first()
    reports.trial_balance(eg.c, eg.d(1, 1), eg.d(12, 31))
    reports.balance_sheet(eg.c, eg.d(12, 31))
    reports.income_statement(eg.c, eg.d(1, 1), eg.d(12, 31))
    reports.cash_flow(eg.c, eg.d(1, 1), eg.d(12, 31))
    reports.liquidity_view(eg.c, eg.d(12, 31))
    reports.petty_cash_register(eg.c, eg.d(12, 31))
    billing.vat_return(eg.c, eg.d(1, 1), eg.d(1, 31))
    billing.withholding_report(eg.c, eg.d(1, 1), eg.d(12, 31), "purchase")
    billing.subledger_reconciliation(eg.c, eg.d(12, 31))
    billing.ecl_aged_receivables(eg.c, eg.d(12, 31))
    stock.valuation_report(eg.c)
    checklist.run(eg.c, period)


def test_recurring_with_auto_reversal(eg):
    rec = RecurringEntry.objects.create(
        company=eg.c, name="Rent accrual", journal=eg.J["GEN"], frequency="monthly", next_date=eg.d(1, 31),
        end_date=eg.d(3, 31), auto_post=True, auto_reverse_days=1, created_by=eg.cfo,
        lines=[{"account": eg.A["520201"].pk, "debit": "5000"}, {"account": eg.A["210202"].pk, "credit": "5000"}])
    created = run_due(eg.c, eg.d(3, 31))
    assert len(created) == 3
    assert all(JournalEntry.objects.filter(reversal_of=e).exists() for e in created)
    rec.refresh_from_db()
    assert rec.active is False


def test_recurring_anchor_day_prevents_permanent_drift(eg):
    # Item #25: before anchor_day existed, next_date.day got permanently clamped the first time a
    # short month forced it down (e.g. 31 Jan -> 28 Feb), and every later month inherited that
    # clamped day forever -- even months with 31 days, which should have let the schedule recover.
    # anchor_day preserves the user's real intent (the day the template was first set up for) so the
    # schedule actually recovers once a long-enough month comes around again.
    rec = RecurringEntry.objects.create(
        company=eg.c, name="Month-end accrual", journal=eg.J["GEN"], frequency="monthly",
        next_date=eg.d(1, 31), end_date=eg.d(12, 31), auto_post=False, created_by=eg.cfo,
        lines=[{"account": eg.A["520201"].pk, "debit": "1000"}, {"account": eg.A["210202"].pk, "credit": "1000"}])
    assert rec.anchor_day == 31  # auto-derived at creation time (apps.planning.models.RecurringEntry.save)
    created = run_due(eg.c, eg.d(12, 31))
    # Days in each month this year: Jan31 Feb28 Mar31 Apr30 May31 Jun30 Jul31 Aug31 Sep30 Oct31 Nov30 Dec31.
    # The clamp should only ever bite on the short months -- every 31-day month must land back on the 31st.
    assert [e.date.day for e in created] == [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    rec.refresh_from_db()
    assert rec.active is False  # next_date rolled past end_date after the Dec 31 occurrence


def test_recurring_auto_post_returns_posted_entry_with_number(eg):
    # Item #25: run_due() used to discard gl.post_entry()'s return value (post_entry() fetches and
    # returns a fresh JournalEntry rather than mutating the one passed in), so the stale `entry` it
    # appended to `created` -- and therefore RecurringViewSet.run_due's API response -- kept reporting
    # state="draft" with no `number` even for entries that really were auto-posted.
    rec = RecurringEntry.objects.create(
        company=eg.c, name="Auto-posted rent", journal=eg.J["GEN"], frequency="monthly",
        next_date=eg.d(6, 1), auto_post=True, created_by=eg.cfo,
        lines=[{"account": eg.A["520201"].pk, "debit": "2000"}, {"account": eg.A["210202"].pk, "credit": "2000"}])
    created = run_due(eg.c, eg.d(6, 1))
    assert len(created) == 1
    assert created[0].state == "posted"
    assert created[0].number  # a real posted number, not the "draft #<pk>" fallback


def test_recurring_entry_above_a_configured_limit_waits_for_approval(eg):
    # FC's 2026-12-20 transaction-test report, round 4, "Approval rules": the Office Rent template
    # (EGP 40,000, auto_post=True) posted automatically with no approval at all -- recurring
    # entries need their own, separately-configurable threshold, distinct from the generic
    # manual-journal one (which this amount never came close to).
    from apps.approvals.models import ApprovalRequest, ApprovalRule
    ApprovalRule.objects.create(company=eg.c, name="Recurring entry limit", document_type="recurring_entry",
                               min_amount=30000, approver_levels=[4])
    rec = RecurringEntry.objects.create(
        company=eg.c, name="Office rent", journal=eg.J["GEN"], frequency="monthly",
        next_date=eg.d(6, 1), auto_post=True, created_by=eg.cfo,
        lines=[{"account": eg.A["520201"].pk, "debit": "40000"}, {"account": eg.A["210202"].pk, "credit": "40000"}])
    created = run_due(eg.c, eg.d(6, 1))
    assert len(created) == 1
    assert created[0].state == "to_approve"
    assert not created[0].number
    assert ApprovalRequest.objects.filter(document_type="recurring_entry", document_id=created[0].pk).exists()


def test_recurring_entry_below_the_limit_still_auto_posts(eg):
    from apps.approvals.models import ApprovalRule
    ApprovalRule.objects.create(company=eg.c, name="Recurring entry limit", document_type="recurring_entry",
                               min_amount=30000, approver_levels=[4])
    rec = RecurringEntry.objects.create(
        company=eg.c, name="Small subscription", journal=eg.J["GEN"], frequency="monthly",
        next_date=eg.d(6, 1), auto_post=True, created_by=eg.cfo,
        lines=[{"account": eg.A["520201"].pk, "debit": "5000"}, {"account": eg.A["210202"].pk, "credit": "5000"}])
    created = run_due(eg.c, eg.d(6, 1))
    assert len(created) == 1
    assert created[0].state == "posted"
    assert created[0].number


def test_recurring_serializer_resyncs_anchor_day_on_explicit_date_edit(eg):
    # Item #25: anchor_day must track deliberate schedule changes made through the API, but must never
    # be corrupted by the frontend simply echoing back a previously-fetched next_date unchanged. It's
    # read_only in RecurringSerializer precisely so a client can't send a stale value for it directly;
    # validate() derives it instead, based on whether next_date actually changed.
    from apps.planning.api import RecurringSerializer
    rec = RecurringEntry.objects.create(
        company=eg.c, name="Rent", journal=eg.J["GEN"], frequency="monthly", next_date=eg.d(1, 31),
        created_by=eg.cfo, lines=[{"account": eg.A["520201"].pk, "debit": "100"},
                                  {"account": eg.A["210202"].pk, "credit": "100"}])
    assert rec.anchor_day == 31
    ser = RecurringSerializer(rec, data={"narration": "Monthly office rent"}, partial=True,
                              context={"company": eg.c})
    assert ser.is_valid(), ser.errors
    ser.save()
    rec.refresh_from_db()
    assert rec.anchor_day == 31  # untouched -- next_date wasn't part of this edit
    ser = RecurringSerializer(rec, data={"next_date": str(eg.d(2, 15))}, partial=True,
                              context={"company": eg.c})
    assert ser.is_valid(), ser.errors
    ser.save()
    rec.refresh_from_db()
    assert rec.next_date == eg.d(2, 15) and rec.anchor_day == 15  # real intent change -- anchor follows


# ------------------------------------------------------------------ go-live imports

def test_go_live_imports_clear_opening_equity(eg):
    from apps.ledger.imports import open_items, opening_trial_balance
    with pytest.raises(BusinessError) as ex:
        opening_trial_balance(eg.c, eg.d(1, 1), [{"account_code": "110201", "debit": "100"}], eg.cfo)
    assert "open customer items" in str(ex.value.details)
    # bank 100,000 + receivables 30,000 + stock 5,000 = capital 120,000 + payables 15,000
    opening_trial_balance(eg.c, eg.d(1, 1), [
        {"account_code": "110110", "debit": "100000"}, {"account_code": "310101", "credit": "120000"}], eg.cfo)
    open_items(eg.c, "receivable", [{"partner_code": "C1", "number": "OLD-9", "date": str(eg.d(1, 1)),
                                     "due_date": str(eg.d(1, 31)), "amount": "30000"}], eg.cfo)
    open_items(eg.c, "payable", [{"partner_code": "V1", "number": "VB-3", "date": str(eg.d(1, 1)),
                                  "amount": "15000"}], eg.cfo)
    stock.receive(eg.c, eg.item, eg.wh, 10, 500, eg.d(1, 1), eg.cfo, counter_account=eg.A["320102"],
                  move_type=MoveType.OPENING)
    t = tb(eg)
    assert t.get("320102", 0) == 0
    ag = billing.aging(eg.c, "receivable", eg.d(3, 1))
    assert D(ag["totals"]["1_30"]) == D(30000)  # due 31 Jan, 29 days overdue


# ------------------------------------------------------------------ payroll import (Item #17)


def test_payroll_import_computes_employer_share_and_posts_balanced_draft(eg):
    from apps.ledger.imports import payroll_journal
    eg.c.accounting.employer_social_insurance_pct = D("18.75")
    eg.c.accounting.save()
    rows = [{"employee_code": "E001", "name": "Employee 1", "gross": "60000", "employee_si": "6600",
            "income_tax": "5100"},
           {"employee_code": "E002", "name": "Employee 2", "gross": "40000", "employee_si": "4400",
            "income_tax": "3400"}]
    r = payroll_journal(eg.c, eg.J["GEN"], eg.d(1, 31), "January payroll", rows, eg.cfo)
    assert r["gross"] == "100000" and r["employee_social_insurance"] == "11000"
    assert r["income_tax"] == "8500" and r["net_pay"] == "80500"
    assert r["employer_social_insurance"] == "18750.00"  # 18.75% of 100,000

    entry = JournalEntry.objects.get(pk=r["entry_id"])
    assert entry.state == "draft"  # for review, same as the generic journal_csv import
    lines = {l.account_id: l for l in entry.lines.all()}
    assert lines[eg.A["520101"].pk].debit == D(100000)  # gross salaries expense
    assert lines[eg.A["520103"].pk].debit == D(18750)  # employer's own SI share, computed not entered
    assert lines[eg.A["210305"].pk].credit == D(8500)  # payroll income tax payable
    assert lines[eg.A["210203"].pk].credit == D(29750)  # SI payable: 11,000 employee + 18,750 employer
    assert lines[eg.A["210201"].pk].credit == D(80500)  # net salaries payable
    assert sum(l.debit for l in entry.lines.all()) == sum(l.credit for l in entry.lines.all())


def test_payroll_import_validates_a_stated_net_pay_column(eg):
    """The actual "HR reconciliation" this item asks for: a mismatched net column from the payroll
    provider's own export is rejected rather than silently trusted."""
    from apps.ledger.imports import payroll_journal
    rows = [{"gross": "10000", "employee_si": "1100", "income_tax": "900", "net": "7999"}]  # should be 8000
    with pytest.raises(BusinessError) as ei:
        payroll_journal(eg.c, eg.J["GEN"], eg.d(1, 31), "Payroll", rows, eg.cfo)
    assert ei.value.code == "import_errors"
    assert "does not match" in str(ei.value.details)
    rows[0]["net"] = "8000"  # corrected -- now reconciles
    r = payroll_journal(eg.c, eg.J["GEN"], eg.d(1, 31), "Payroll", rows, eg.cfo)
    assert r["net_pay"] == "8000"


def test_payroll_import_rejects_deductions_exceeding_gross(eg):
    from apps.ledger.imports import payroll_journal
    rows = [{"gross": "1000", "employee_si": "600", "income_tax": "600"}]
    with pytest.raises(BusinessError) as ei:
        payroll_journal(eg.c, eg.J["GEN"], eg.d(1, 31), "Payroll", rows, eg.cfo)
    assert ei.value.code == "import_errors"
    assert "exceed gross pay" in str(ei.value.details)


def test_payroll_import_rejects_empty_batch(eg):
    from apps.ledger.imports import payroll_journal
    with pytest.raises(BusinessError) as ei:
        payroll_journal(eg.c, eg.J["GEN"], eg.d(1, 31), "Payroll", [], eg.cfo)
    assert ei.value.code == "empty_import"


def test_payroll_import_with_no_employer_si_configured_omits_that_line(eg):
    """employer_social_insurance_pct defaults to 0 -- no line is posted for an amount that's
    genuinely zero, same convention as the Decimal zero-omission elsewhere in this app's postings."""
    from apps.ledger.imports import payroll_journal
    rows = [{"gross": "10000", "employee_si": "1000", "income_tax": "500"}]
    r = payroll_journal(eg.c, eg.J["GEN"], eg.d(1, 31), "Payroll", rows, eg.cfo)
    assert r["employer_social_insurance"] == "0.00"
    entry = JournalEntry.objects.get(pk=r["entry_id"])
    assert eg.A["520103"].pk not in {l.account_id for l in entry.lines.all()}


def test_payroll_import_api_requires_import_run_permission(eg):
    from .conftest import make_user
    clerk = make_user(eg.c, "eg_payroll_clerk", "Accounting Clerk")
    controller = make_user(eg.c, "eg_payroll_ctrl", "Financial Controller")
    from rest_framework.test import APIClient

    def client(user):
        c = APIClient()
        c.force_authenticate(user)
        c.credentials(HTTP_X_COMPANY=str(eg.c.pk))
        return c
    body = {"rows": [{"gross": "10000", "employee_si": "1000", "income_tax": "500"}],
           "date": str(eg.d(1, 31)), "journal": eg.J["GEN"].pk, "narration": "Payroll"}
    assert client(clerk).post("/api/imports/payroll/", body, format="json").status_code == 403
    r = client(controller).post("/api/imports/payroll/", body, format="json")
    assert r.status_code == 201, r.content


# ------------------------------------------------------------------ manufacturing

def test_manufacturing_actual_costing(eg):
    steel = Product.objects.create(company=eg.c, sku="RM-STEEL", name="Steel sheet", category=eg.raw)
    paint = Product.objects.create(company=eg.c, sku="RM-PAINT", name="Paint (L)", category=eg.raw)
    cabinet = Product.objects.create(company=eg.c, sku="FG-CAB", name="Cabinet", category=eg.fifo)
    stock.receive(eg.c, steel, eg.wh, 100, 200, eg.d(3, 1), eg.cfo, counter_account=eg.A["320102"],
                  move_type=MoveType.OPENING)
    stock.receive(eg.c, paint, eg.wh, 50, 80, eg.d(3, 1), eg.cfo, counter_account=eg.A["320102"],
                  move_type=MoveType.OPENING)
    wc = WorkCenter.objects.create(company=eg.c, code="ASM", name="Assembly", labour_rate=D(120),
                                   overhead_rate=D(60))
    bom = Bom.objects.create(company=eg.c, code="BOM-CAB", product=cabinet, quantity=1)
    BomComponent.objects.create(bom=bom, product=steel, quantity=D(2))
    BomComponent.objects.create(bom=bom, product=paint, quantity=D("0.5"))
    BomOperation.objects.create(bom=bom, name="Assemble & paint", work_center=wc, minutes=D(30))
    mo = ManufacturingOrder.objects.create(company=eg.c, product=cabinet, bom=bom, quantity=D(10),
                                           warehouse=eg.wh, planned_date=eg.d(3, 5))
    mrp.confirm(mo, eg.cfo)
    assert mrp.planned_cost(bom, 10)["total"] == D(4000 + 400 + 900)
    mrp.consume(mo, eg.cfo, on_date=eg.d(3, 5))
    op = mo.operations.first()
    mrp.record_operations(mo, eg.cfo, {op.pk: 330}, on_date=eg.d(3, 6))  # 5.5 hours actually worked
    mrp.produce(mo, eg.cfo, 9, scrap_qty=1, on_date=eg.d(3, 7), finish=True)
    mo.refresh_from_db()
    # material 4,000 + 400; conversion 5.5h × (120 + 60) = 990 → 5,390 total, 1/10 scrapped
    assert mo.material_cost == D(4400) and mo.labour_cost + mo.overhead_cost == D(990)
    assert mo.output_value == D(4851) and mo.scrap_value == D(539) and mo.wip_balance == 0
    t = tb(eg)
    assert t.get("110304", 0) == 0 and t["510203"] == D(-660) and t["510204"] == D(-330) and t["510205"] == D(539)
    v = stock.valuation_report(eg.c)
    inv_gl = t.get("110301", 0) + t.get("110302", 0)
    assert D(v["total_value"]) == inv_gl
    assert mrp.wip_report(eg.c)["reconciled"]


# ------------------------------------------------------------------ statements & checklist

def test_cash_flow_reconciles(eg):
    e = gl.create_entry(eg.c, eg.J["GEN"], eg.d(1, 2), [
        gl.LineSpec(account=eg.A["110110"], debit=D(100000)), gl.LineSpec(account=eg.A["310101"], credit=D(100000))],
        user=eg.cfo)
    gl.post_entry(e, eg.cfo)
    inv = cust_invoice(eg, 20000)
    p = Payment.objects.create(company=eg.c, direction="inbound", partner=eg.customer, journal=eg.J["BNK"],
                               date=eg.d(3, 3), amount=D(15000), currency_id="EGP")
    billing.post_payment(p, eg.accountant, [(Invoice.objects.get(pk=inv.pk), D(15000))])
    e = gl.create_entry(eg.c, eg.J["GEN"], eg.d(3, 4), [
        gl.LineSpec(account=eg.A["120105"], debit=D(30000)), gl.LineSpec(account=eg.A["110110"], credit=D(30000))],
        user=eg.cfo)
    gl.post_entry(e, eg.cfo)
    cf = reports.cash_flow(eg.c, eg.d(1, 1), eg.d(12, 31))
    assert cf["reconciled"] and D(cf["net_change"]) == D(85000)
    assert D(cf["net_profit"]) == D(20000) and D(cf["investing"]["total"]) == D(-30000)
    assert D(cf["financing"]["total"]) == D(100000)


def test_cash_flow_short_term_borrowing_is_financing(eg):
    """Regression: 210402 Short-Term Borrowings is account_type current_liability, which has no
    CF_DEFAULT entry, so before the fix it silently fell through to the generic "operating" default
    (same bucket as ordinary accruals/payables) instead of financing."""
    e = gl.create_entry(eg.c, eg.J["GEN"], eg.d(2, 1), [
        gl.LineSpec(account=eg.A["110110"], debit=D(50000)), gl.LineSpec(account=eg.A["210402"], credit=D(50000))],
        user=eg.cfo)
    gl.post_entry(e, eg.cfo)
    cf = reports.cash_flow(eg.c, eg.d(1, 1), eg.d(12, 31))
    assert cf["reconciled"] and D(cf["net_change"]) == D(50000)
    assert D(cf["financing"]["total"]) == D(50000) and D(cf["operating"]["total"]) == D(0)
    fin_rows = {r["label"]: D(r["amount"]) for r in cf["financing"]["rows"]}
    assert fin_rows["Proceeds / (repayment) of short-term borrowings"] == D(50000)
    op_rows = {r["label"]: D(r["amount"]) for r in cf["operating"]["rows"]}
    assert "Increase / (decrease) in accruals and other payables" not in op_rows


def test_cash_flow_disposal_proceeds_to_investing(eg):
    """Regression: a disposal's gross-cost credit and accumulated-depreciation debit used to be
    classified independently (full cost into investing, accumulated depreciation and the gain/loss
    into operating as if routine) instead of showing actual sale proceeds as a single investing line.
    The grand total happened to reconcile either way (double-entry), but the section split was wrong."""
    cat = AssetCategory.objects.get(company=eg.c, name="Computers & IT")
    a = Asset.objects.create(company=eg.c, code="FAD1", name="Server", category=cat, acquisition_date=eg.d(1, 10),
                             in_service_date=eg.d(1, 10), cost=D(36000), useful_life_months=36,
                             method="straight_line")
    e = gl.create_entry(eg.c, eg.J["GEN"], eg.d(1, 10), [
        gl.LineSpec(account=eg.A["120106"], debit=D(36000)), gl.LineSpec(account=eg.A["110110"], credit=D(36000))],
        user=eg.cfo)
    gl.post_entry(e, eg.cfo)
    fa.confirm(a, eg.cfo)
    fa.run_depreciation(eg.c, eg.d(6, 30), eg.cfo)
    fa.dispose(a, eg.d(7, 31), D(32000), eg.A["110110"], eg.cfo)  # NBV 29,000 sold for 32,000 -> gain 3,000
    cf = reports.cash_flow(eg.c, eg.d(1, 1), eg.d(12, 31))
    assert cf["reconciled"] and D(cf["net_change"]) == D(-4000)  # 36,000 out, 32,000 back in
    inv_rows = {r["label"]: D(r["amount"]) for r in cf["investing"]["rows"]}
    assert inv_rows["Proceeds from disposal of fixed assets"] == D(32000)
    assert inv_rows["Purchase / disposal of property, plant and equipment"] == D(-36000)
    assert D(cf["investing"]["total"]) == D(-4000)
    op_rows = {r["label"]: D(r["amount"]) for r in cf["operating"]["rows"]}
    assert op_rows["Depreciation and amortisation"] == D(7000)  # Jan-Jul, none double-counted via disposal
    assert op_rows["(Gain) / loss on disposal of fixed assets"] == D(-3000)  # backed out of operating
    assert D(cf["net_profit"]) == D(-4000) and D(cf["operating"]["total"]) == D(0)


def test_close_checklist(eg):
    from apps.ledger.checklist import run
    from apps.ledger.models import FiscalPeriod
    gl.create_entry(eg.c, eg.J["GEN"], eg.d(1, 15), [
        gl.LineSpec(account=eg.A["520201"], debit=D(1)), gl.LineSpec(account=eg.A["110110"], credit=D(1))],
        user=eg.cfo)
    res = run(eg.c, FiscalPeriod.objects.get(company=eg.c, number=1))
    items = {i["key"]: i for i in res["items"]}
    assert items["drafts"]["status"] == "fail" and not res["ready_to_close"]
    assert items["tb"]["status"] == "ok" and items["subledger"]["status"] == "ok"


def test_close_checklist_warns_on_negative_fx_bank_balance(eg):
    # Item #19: a foreign-currency bank/cash account that is genuinely overdrawn in its OWN currency
    # (not merely negative in EGP after closing-rate revaluation) should surface as a non-blocking
    # "warn" -- per the FC's "consider a warning" guidance (same source comment as item #18).
    from apps.ledger.checklist import run
    from apps.ledger.models import FiscalPeriod
    ExchangeRate.objects.create(company=eg.c, currency_id="USD", date=eg.d(1, 1), rate=D(50))
    bank = eg.A["110111"]
    bank.currency_id = "USD"
    bank.save()
    e = gl.create_entry(eg.c, eg.J["GEN"], eg.d(1, 15), [
        gl.LineSpec(account=eg.A["520201"], debit=D(50000)),
        gl.LineSpec(account=bank, credit=D(50000), amount_currency=D(-1000)),
    ], user=eg.cfo, currency="USD")
    gl.post_entry(e, eg.cfo)
    res = run(eg.c, FiscalPeriod.objects.get(company=eg.c, number=1))
    items = {i["key"]: i for i in res["items"]}
    assert items["fx_balances"]["status"] == "warn"
    assert "110111" in items["fx_balances"]["detail"] and "USD" in items["fx_balances"]["detail"]
    assert items["fx_balances"]["count"] == 1
    assert res["ready_to_close"]  # warn never blocks the close


def test_close_checklist_fx_balances_ok_when_no_negative_fx(eg):
    from apps.ledger.checklist import run
    from apps.ledger.models import FiscalPeriod
    res = run(eg.c, FiscalPeriod.objects.get(company=eg.c, number=1))
    items = {i["key"]: i for i in res["items"]}
    assert items["fx_balances"]["status"] == "ok" and items["fx_balances"]["count"] == 0


def test_close_checklist_warns_on_foreign_vendor_bill_without_withholding(eg):
    # Item #23: a non-resident vendor may be subject to withholding (Income Tax Law 91/2005 art. 56),
    # but we deliberately don't know the confirmed rate/ETA code (see setup_company.py EGYPT_TAXES),
    # so this is a non-blocking reminder rather than an automatic withholding or a hard block.
    from apps.ledger.checklist import run
    from apps.ledger.models import FiscalPeriod
    foreign = Partner.objects.create(company=eg.c, code="FV1", name="Gulf Consulting LLC", is_vendor=True,
                                     country="AE")
    b = Invoice.objects.create(company=eg.c, move_type="in_invoice", partner=foreign, currency_id="EGP",
                               date=eg.d(1, 10), reference="FB-1")
    InvoiceLine.objects.create(invoice=b, description="Consulting", account=eg.A["520203"], quantity=1,
                               unit_price=D(1000), tax=eg.T["VAT14-P"])
    billing.post_invoice(b, eg.accountant)
    res = run(eg.c, FiscalPeriod.objects.get(company=eg.c, number=1))
    items = {i["key"]: i for i in res["items"]}
    assert items["nonresident_wht"]["status"] == "warn" and items["nonresident_wht"]["count"] == 1
    assert res["ready_to_close"]  # warn never blocks the close


def test_close_checklist_nonresident_wht_ok_when_withheld_or_domestic(eg):
    from apps.ledger.checklist import run
    from apps.ledger.models import FiscalPeriod
    # Foreign vendor, but withholding was applied on the bill -> not flagged.
    foreign = Partner.objects.create(company=eg.c, code="FV2", name="Levant Supplies", is_vendor=True,
                                     country="LB")
    b1 = Invoice.objects.create(company=eg.c, move_type="in_invoice", partner=foreign, currency_id="EGP",
                                date=eg.d(1, 10), reference="FB-2")
    InvoiceLine.objects.create(invoice=b1, description="Supplies", account=eg.A["520203"], quantity=1,
                               unit_price=D(1000), tax=eg.T["VAT14-P"], withholding_tax=eg.T["WHT1-SUP-P"])
    billing.post_invoice(b1, eg.accountant)
    # Domestic (Egyptian) vendor with no withholding -> not flagged (this check is about residency,
    # not about the EGP 300 threshold already covered by test_withholding_threshold).
    bill_egypt = Invoice.objects.create(company=eg.c, move_type="in_invoice", partner=eg.vendor,
                                        currency_id="EGP", date=eg.d(1, 11), reference="FB-3")
    InvoiceLine.objects.create(invoice=bill_egypt, description="Local services", account=eg.A["520203"],
                               quantity=1, unit_price=D(1000), tax=eg.T["VAT14-P"])
    billing.post_invoice(bill_egypt, eg.accountant)
    res = run(eg.c, FiscalPeriod.objects.get(company=eg.c, number=1))
    items = {i["key"]: i for i in res["items"]}
    assert items["nonresident_wht"]["status"] == "ok" and items["nonresident_wht"]["count"] == 0


def test_close_checklist_form41_warns_only_in_a_deadline_month(eg):
    # The FC's own review comment states the rule directly (quarterly, due end of April/July/
    # October/January) -- no tax-advisor confirmation needed, unlike the non-resident WHT rate.
    from apps.ledger.checklist import run
    from apps.ledger.models import FiscalPeriod
    jan = run(eg.c, FiscalPeriod.objects.get(company=eg.c, number=1))
    feb = run(eg.c, FiscalPeriod.objects.get(company=eg.c, number=2))
    jan_items = {i["key"]: i for i in jan["items"]}
    feb_items = {i["key"]: i for i in feb["items"]}
    assert jan_items["form41"]["status"] == "warn" and jan_items["form41"]["count"] == 1
    assert feb_items["form41"]["status"] == "ok" and feb_items["form41"]["count"] == 0
    assert jan["ready_to_close"]  # warn never blocks the close


def test_form41_deadlines_in_matches_fc_quarterly_rule(eg):
    from apps.billing.services import form41_deadlines_in
    start, end = eg.d(1, 1), eg.d(12, 31)
    deadlines = form41_deadlines_in(start, end)
    assert [d.month for d in deadlines] == [1, 4, 7, 10]
    assert all(d == eg.d(d.month, d.day) and d.day in (28, 29, 30, 31) for d in deadlines)
    assert form41_deadlines_in(eg.d(2, 1), eg.d(2, 28)) == []
