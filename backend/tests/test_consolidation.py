from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.core.exceptions import BusinessError
from apps.core.management.commands.setup_company import ensure_currencies, setup
from apps.core.models import Company
from apps.iam.models import GlobalRole
from apps.ledger import consolidation, services as gl
from apps.ledger.models import JournalEntry

from .conftest import D, YEAR


def client(user, company):
    cl = APIClient()
    cl.force_authenticate(user)
    cl.credentials(HTTP_X_COMPANY=str(company.pk))
    return cl


def grant_global(user, role_name):
    user.global_roles.add(GlobalRole.objects.get(name=role_name))


def post_ic_pair(g, amount, on_date):
    """Simulates an intercompany sale, dual-recorded on each side's ordinary AR/AP control
    account (the real-world mechanism -- see apps.ledger.consolidation's module docstring), tagged
    with the mirrored intercompany partners from the `group` fixture."""
    e1 = gl.create_entry(g.parent, g.J_parent["GEN"], on_date, [
        gl.LineSpec(account=g.A_parent["110201"], debit=D(amount), partner=g.ic_partner_in_parent),
        gl.LineSpec(account=g.A_parent["410101"], credit=D(amount)),
    ], user=g.cfo_parent)
    gl.post_entry(e1, g.cfo_parent, allow_control=True)
    e2 = gl.create_entry(g.sub, g.J_sub["GEN"], on_date, [
        gl.LineSpec(account=g.A_sub["520301"], debit=D(amount)),
        gl.LineSpec(account=g.A_sub["210101"], credit=D(amount), partner=g.ic_partner_in_sub),
    ], user=g.cfo_sub)
    gl.post_entry(e2, g.cfo_sub, allow_control=True)


def test_group_companies_walks_full_method_descendants_only(group):
    g = group
    ensure_currencies()
    grandchild = Company.objects.create(name="Grandchild Co", code="grp-gc", base_currency_id="USD")
    setup(grandchild, Decimal("0"), YEAR)
    grandchild.parent = g.sub
    grandchild.ownership_pct = Decimal("100")
    grandchild.full_clean()
    grandchild.save()
    equity_sub = Company.objects.create(name="Equity Sub Co", code="grp-eq", base_currency_id="USD",
                                        parent=g.parent, ownership_pct=Decimal("30"), consolidation_method="equity")
    setup(equity_sub, Decimal("0"), YEAR)

    companies = consolidation.group_companies(g.parent)
    codes = {c.code for c in companies}
    assert codes == {"grp-parent", "grp-sub", "grp-gc"}
    assert "grp-eq" not in codes


def test_group_companies_rejects_mixed_base_currency(group):
    g = group
    ensure_currencies()
    foreign_sub = Company.objects.create(name="Foreign Sub Co", code="grp-eg", base_currency_id="EGP",
                                         country="EG", parent=g.parent, ownership_pct=Decimal("100"))
    setup(foreign_sub, Decimal("0"), YEAR, egypt=True)
    with pytest.raises(BusinessError) as ex:
        consolidation.group_companies(g.parent)
    assert ex.value.code == "cta_not_supported"


def test_elimination_company_for_is_created_once_and_reused(group):
    g = group
    assert consolidation.elimination_company_for(g.parent) is None
    elim1 = consolidation.elimination_company_for(g.parent, create=True)
    assert elim1 is not None and elim1.is_elimination_ledger
    elim2 = consolidation.elimination_company_for(g.parent, create=True)
    assert elim2.pk == elim1.pk
    assert Company.objects.filter(is_elimination_ledger=True, parent=g.parent).count() == 1


def test_run_intercompany_elimination_zeroes_consolidated_balances(group):
    g = group
    post_ic_pair(g, 1000, g.d(3, 15))
    entry = consolidation.run_intercompany_elimination(g.parent, g.d(1, 1), g.d(12, 31), g.cfo_parent)
    assert entry is not None and entry.state == "posted"
    lines = {ln.account.code: (ln.debit, ln.credit, ln.partner_id) for ln in entry.lines.select_related("account")}
    assert lines["110201"][:2] == (D(0), D(1000))
    assert lines["210101"][:2] == (D(1000), D(0))
    # Reconcilable accounts (ordinary AR/AP) need a partner on the elimination line (post_entry
    # requires one unconditionally) -- the IC-ELIM placeholder, not a real customer/vendor.
    assert lines["110201"][2] is not None and lines["210101"][2] is not None

    elim = consolidation.elimination_company_for(g.parent)
    assert JournalEntry.objects.filter(company=elim, reversal_of=entry).exists()

    from apps.ledger import reports
    companies = consolidation.group_companies(g.parent) + [elim]
    ctb = reports.consolidated_trial_balance(companies, g.d(1, 1), g.d(12, 31))
    rows = {r["code"]: r for r in ctb["consolidated"]["rows"]}
    assert D(rows["110201"]["closing"]) == D(0)
    assert D(rows["210101"]["closing"]) == D(0)


def test_run_intercompany_elimination_excludes_investment_and_nci_accounts(group):
    g = group
    # A real Investment-in-Subsidiaries balance with no intercompany-trading counterpart anywhere
    # in the group -- must not break the "nets to zero" check (both 120401 and 310101 are flagged
    # is_intercompany=True in the chart, but belong to the deferred investment/NCI elimination).
    e = gl.create_entry(g.parent, g.J_parent["GEN"], g.d(1, 5), [
        gl.LineSpec(account=g.A_parent["120401"], debit=D(5000)),
        gl.LineSpec(account=g.A_parent["110101"], credit=D(5000)),
    ], user=g.cfo_parent)
    gl.post_entry(e, g.cfo_parent, allow_control=True)
    result = consolidation.run_intercompany_elimination(g.parent, g.d(1, 1), g.d(12, 31), g.cfo_parent)
    assert result is None


def test_run_intercompany_elimination_raises_on_genuine_imbalance(group):
    g = group
    # Each entry balances on its own, but the two companies recorded different amounts for what
    # should have been the same intercompany transaction -- a genuine BS-leg reconciliation gap.
    e1 = gl.create_entry(g.parent, g.J_parent["GEN"], g.d(2, 1), [
        gl.LineSpec(account=g.A_parent["110201"], debit=D(1000), partner=g.ic_partner_in_parent),
        gl.LineSpec(account=g.A_parent["410101"], credit=D(1000)),
    ], user=g.cfo_parent)
    gl.post_entry(e1, g.cfo_parent, allow_control=True)
    e2 = gl.create_entry(g.sub, g.J_sub["GEN"], g.d(2, 1), [
        gl.LineSpec(account=g.A_sub["520301"], debit=D(800)),
        gl.LineSpec(account=g.A_sub["210101"], credit=D(800), partner=g.ic_partner_in_sub),
    ], user=g.cfo_sub)
    gl.post_entry(e2, g.cfo_sub, allow_control=True)
    with pytest.raises(BusinessError) as ex:
        consolidation.run_intercompany_elimination(g.parent, g.d(1, 1), g.d(12, 31), g.cfo_parent)
    assert ex.value.code == "ic_unreconciled"


def test_run_intercompany_elimination_idempotency_guard(group):
    g = group
    post_ic_pair(g, 1000, g.d(3, 15))
    consolidation.run_intercompany_elimination(g.parent, g.d(1, 1), g.d(12, 31), g.cfo_parent)
    with pytest.raises(BusinessError) as ex:
        consolidation.run_intercompany_elimination(g.parent, g.d(1, 1), g.d(12, 31), g.cfo_parent)
    assert ex.value.code == "already_eliminated"


def test_run_intercompany_elimination_crosses_fiscal_year_boundary(group):
    g = group
    post_ic_pair(g, 1000, g.d(12, 20))
    dec31 = date(YEAR, 12, 31)
    entry = consolidation.run_intercompany_elimination(g.parent, date(YEAR, 1, 1), dec31, g.cfo_parent)
    assert entry is not None
    elim = consolidation.elimination_company_for(g.parent)
    reversal = JournalEntry.objects.get(company=elim, reversal_of=entry)
    assert reversal.date == date(YEAR + 1, 1, 1) and reversal.state == "posted"


def test_consolidated_report_without_elimination_creates_no_company_and_flags_warning(group):
    g = group
    post_ic_pair(g, 500, g.d(3, 1))
    grant_global(g.cfo_parent, "Central Financial Controller")
    cl = client(g.cfo_parent, g.parent)
    before = Company.objects.filter(is_elimination_ledger=True).count()
    r = cl.get("/api/global-reports/consolidated/", {"root": g.parent.pk, "date_from": "2000-01-01",
                                                      "date_to": f"{YEAR}-12-31"})
    assert r.status_code == 200
    assert r.data["intercompany_eliminated"] is False
    assert Company.objects.filter(is_elimination_ledger=True).count() == before


def test_global_report_requires_root_param(group):
    g = group
    grant_global(g.cfo_parent, "Central Financial Controller")
    cl = client(g.cfo_parent, g.parent)
    r = cl.get("/api/global-reports/consolidated-balance-sheet/")
    assert r.status_code == 400


def test_consolidation_eliminate_endpoint_permission_gating(group):
    g = group
    post_ic_pair(g, 1000, g.d(3, 1))
    grant_global(g.cfo_parent, "Central Accounting Manager")
    cl = client(g.cfo_parent, g.parent)
    body = {"root": g.parent.pk, "date_from": f"{YEAR}-01-01", "date_to": f"{YEAR}-12-31"}
    assert cl.post("/api/consolidation/eliminate/", body, format="json").status_code == 403

    grant_global(g.cfo_parent, "Central Financial Controller")
    r = cl.post("/api/consolidation/eliminate/", body, format="json")
    assert r.status_code == 200 and r.data["posted"] is True
