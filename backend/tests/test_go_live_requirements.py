"""FC's 2026-12-27 go-live requirements for Julia's 1 January 2027 go-live: shareholder GL
accounts, a widened related-party disclosure, budget-by-sector, dimension filters on the core
reports, agency profitability, and sales-representative tracking/reporting."""
from apps.billing import services as billing
from apps.billing.models import Invoice, Payment
from apps.core.models import CostCenter, Sector
from apps.ledger import reports
from apps.ledger import services as gl
from apps.partners.models import Partner, SalesRep
from apps.planning import services as planning
from apps.planning.models import Budget, BudgetLine
from apps.sales import services as sales
from apps.sales.models import SalesOrder, SalesOrderLine

from .conftest import D
from .test_ledger import entry
from .test_operations import receive


def test_standard_chart_includes_shareholder_accounts(env):
    # Item 2: four new accounts for shareholder current-account / loan / accrued-interest
    # balances that today sit unclassified (~EGP 19.9M + 7.2M per Ibrahim's email).
    assert env.A["110208"].account_type == "current_asset"
    assert env.A["210501"].account_type == "current_liability"
    assert env.A["210502"].account_type == "current_liability"
    assert env.A["210503"].account_type == "current_liability"


def test_related_party_disclosure_covers_non_group_related_parties(env):
    # Item 3: today's flag (Partner.is_intercompany) only covers group companies. A related
    # individual/non-group company must show up too, with its own note as the relationship label,
    # on whatever account it actually has a balance on -- not just the dedicated 110207/210106
    # intercompany control accounts related_party_balances() is restricted to.
    shareholder = Partner.objects.create(company=env.c, code="SH1", name="Shareholder A", is_vendor=True,
                                         is_related_party=True, related_party_note="Shareholder")
    loan_entry = gl.create_entry(env.c, env.J["GEN"], env.d(3, 15), [
        gl.LineSpec(account=env.A["110110"], debit=D(1000)),
        gl.LineSpec(account=env.A["210501"], credit=D(1000), partner=shareholder),
    ], user=env.cfo)
    gl.post_entry(loan_entry, env.cfo)
    gl.post_entry(entry(env, "110207", "110110", 100, partner=env.customer), env.cfo)  # ordinary AR, not related

    data = reports.related_party_disclosure(env.c, env.d(3, 31))
    by_account = {r["account"]: r for r in data["rows"]}
    assert "210501" in by_account
    assert by_account["210501"]["partner"] == shareholder.name
    assert by_account["210501"]["relationship"] == "Shareholder"
    assert D(by_account["210501"]["balance"]) == D(-1000)
    assert "110207" not in by_account  # env.customer isn't flagged related


def test_budget_lines_support_sector_dimension_and_filter(env):
    # Item 5: budget by sector in addition to cost center.
    from apps.ledger.models import FiscalPeriod
    period = FiscalPeriod.objects.get(company=env.c, start_date=env.d(3, 1))
    cc = CostCenter.objects.create(company=env.c, code="CC1", name="Ops")
    sector = Sector.objects.create(company=env.c, code="S1", name="Retail")
    budget = Budget.objects.create(company=env.c, name="FY Budget", fiscal_year=period.fiscal_year)
    planning.set_budget_lines(budget, [
        {"account": env.A["520201"].pk, "cost_center": cc.pk, "sector": sector.pk, "period": period.pk, "amount": "500"},
        {"account": env.A["520201"].pk, "cost_center": None, "sector": None, "period": period.pk, "amount": "200"},
    ])
    line = BudgetLine.objects.get(cost_center=cc)
    assert line.sector == sector

    gl.post_entry(entry(env, "520201", "110110", 300, cost_center=cc, sector=sector), env.cfo)
    gl.post_entry(entry(env, "520201", "110110", 999, on=env.d(3, 20)), env.cfo)  # different dimensions, must not count

    rpt = planning.budget_vs_actual(budget, env.d(3, 1), env.d(3, 31), sector=sector)
    row = next(r for r in rpt["rows"] if r["code"] == "520201")
    assert D(row["budget"]) == D(500)
    assert D(row["actual"]) == D(300)


def test_reports_support_cost_center_sector_project_filters(env):
    # Section 3 (Ibrahim's stated top priority): Income Statement / Trial Balance / General
    # Ledger must be filterable (and splittable) by cost center, sector and project -- the lines
    # already carry these dimensions, but until this change no report could filter by them.
    from apps.core.models import Project
    cc = CostCenter.objects.create(company=env.c, code="CC2", name="Agency 2")
    sector = Sector.objects.create(company=env.c, code="S2", name="Wholesale")
    project = Project.objects.create(company=env.c, code="P1", name="Expansion")
    gl.post_entry(entry(env, "520201", "110110", 70, cost_center=cc, sector=sector, project=project), env.cfo)
    gl.post_entry(entry(env, "520201", "110110", 999, on=env.d(3, 20)), env.cfo)  # no dimensions -- must be excluded

    tb = {r["code"]: D(r["closing"]) for r in reports.trial_balance(env.c, env.d(1, 1), env.d(12, 31), cost_center=cc)["rows"]}
    assert tb["520201"] == D(70)
    tb_sector = {r["code"]: D(r["closing"]) for r in reports.trial_balance(env.c, env.d(1, 1), env.d(12, 31), sector=sector)["rows"]}
    assert tb_sector["520201"] == D(70)

    inc = reports.income_statement(env.c, env.d(1, 1), env.d(12, 31), project=project)
    assert D(inc["total_expense"]) == D(70)

    gl_rows = reports.general_ledger(env.c, env.A["520201"], env.d(1, 1), env.d(12, 31), cost_center=cc)
    assert len(gl_rows["rows"]) == 1
    assert D(gl_rows["rows"][0]["debit"]) == D(70)


def test_agency_profitability_by_cost_center(env):
    cc = CostCenter.objects.create(company=env.c, code="AG1", name="Agency One")
    revenue_entry = gl.create_entry(env.c, env.J["GEN"], env.d(3, 15), [
        gl.LineSpec(account=env.A["110110"], debit=D(1000)),
        gl.LineSpec(account=env.A["410101"], credit=D(1000), cost_center=cc),
    ], user=env.cfo)
    gl.post_entry(revenue_entry, env.cfo)
    gl.post_entry(entry(env, "520201", "110110", 400, cost_center=cc), env.cfo)

    data = reports.agency_profitability(env.c, env.d(1, 1), env.d(12, 31))
    row = next(r for r in data["rows"] if r["cost_center_id"] == cc.pk)
    assert D(row["revenue"]) == D(1000)
    assert D(row["net_profit"]) == D(600)
    assert row["margin_pct"] == "60.0"
    assert "consolidated" in data


def test_sales_rep_recorded_and_reported(env):
    # Item 1: sales-rep field on sales order/invoice/payment + reports by rep.
    receive(env, env.fifo_prod, 10, 40, 1)
    rep = SalesRep.objects.create(company=env.c, code="REP1", name="Mona")
    so = SalesOrder.objects.create(company=env.c, partner=env.customer, date=env.d(6, 1), currency_id="USD",
                                   warehouse=env.wh, created_by=env.clerk, sales_rep=rep)
    SalesOrderLine.objects.create(order=so, product=env.fifo_prod, quantity=2, unit_price=100, tax=env.vat0_s)
    sales.confirm(so, env.accountant)
    sales.deliver(so, env.accountant, on_date=env.d(6, 1))
    inv = sales.create_invoice(so, env.accountant, env.d(6, 1))
    assert inv.sales_rep_id == rep.pk
    inv = billing.post_invoice(inv, env.accountant)

    pay = Payment.objects.create(company=env.c, direction="inbound", partner=env.customer, journal=env.J["BNK"],
                                 date=env.d(6, 5), amount=D(200), currency_id="USD", sales_rep=rep)
    billing.post_payment(pay, env.accountant, [(Invoice.objects.get(pk=inv.pk), D(200))])

    rpt = billing.sales_by_rep(env.c, env.d(6, 1), env.d(6, 30))
    row = next(r for r in rpt["rows"] if r["sales_rep_id"] == rep.pk)
    assert D(row["sales"]) == D(200)
    assert D(row["collections"]) == D(200)

    ag = billing.aging(env.c, "receivable", env.d(6, 30), sales_rep=rep)
    assert ag["rows"] == []  # fully paid -- nothing open

    other_so = SalesOrder.objects.create(company=env.c, partner=env.customer, date=env.d(6, 2), currency_id="USD",
                                         warehouse=env.wh, created_by=env.clerk)  # no rep
    SalesOrderLine.objects.create(order=other_so, product=env.fifo_prod, quantity=1, unit_price=50, tax=env.vat0_s)
    sales.confirm(other_so, env.accountant)
    sales.deliver(other_so, env.accountant, on_date=env.d(6, 2))
    billing.post_invoice(sales.create_invoice(other_so, env.accountant, env.d(6, 2)), env.accountant)
    ag_unassigned = billing.aging(env.c, "receivable", env.d(6, 30))
    assert any(r["sales_rep_id"] is None for r in ag_unassigned["rows"])
    ag_rep_only = billing.aging(env.c, "receivable", env.d(6, 30), sales_rep=rep)
    assert all(r["sales_rep_id"] == rep.pk for r in ag_rep_only["rows"])
