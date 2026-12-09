"""Sector: the last missing analytic dimension from the FC's chart-of-accounts comment
("company, sector, branch, project, product, intercompany partner") -- company/branch/product/
intercompany-partner already existed as real columns on JournalLine, and Project was added in an
earlier pass, but nothing let a single company tag a transaction by business segment (distinct
from CompanyType, which is one classification per company, not a per-line dimension). CRUD +
permission parity with Project, and acceptance on journal/invoice lines, mirroring
test_projects.py's pattern exactly. Also covers the two new deferred_income/deferred_tax_asset
account types added alongside it."""
from rest_framework.test import APIClient

from apps.billing.models import InvoiceLine
from apps.core.models import Sector
from apps.ledger import services as gl
from apps.ledger.models import ACCOUNT_TYPES, AccountClass

from .conftest import D, make_user


def client(env, user):
    c = APIClient()
    c.force_authenticate(user)
    c.credentials(HTTP_X_COMPANY=str(env.c.pk))
    return c


def test_sector_api_crud_and_permission(env):
    senior = client(env, env.senior)
    r = senior.get("/api/sectors/")
    assert r.status_code == 200
    results = r.data["results"] if "results" in r.data else r.data
    assert results == []

    r = senior.post("/api/sectors/", {"code": "S1", "name": "Manufacturing"}, format="json")
    assert r.status_code == 201, r.content

    # Clerk lacks core.sector.manage and cannot create a sector, but can still list it, same
    # as cost centers/projects.
    clerk = make_user(env.c, "sector_clerk", "Accounting Clerk")
    cl = client(env, clerk)
    assert cl.get("/api/sectors/").status_code == 200
    assert cl.post("/api/sectors/", {"code": "S2", "name": "Other"}, format="json").status_code == 403


def test_sector_scoped_to_company(env, eg):
    Sector.objects.create(company=env.c, code="S1", name="Local")
    foreign = Sector.objects.create(company=eg.c, code="S1", name="Foreign")
    senior = client(env, env.senior)
    r = senior.get("/api/sectors/")
    codes = {s["code"] for s in (r.data["results"] if "results" in r.data else r.data)}
    assert codes == {"S1"}
    assert foreign.company_id == eg.c.pk


def test_journal_line_can_carry_a_sector(env):
    sector = Sector.objects.create(company=env.c, code="S1", name="Manufacturing")
    e = gl.create_entry(env.c, env.J["GEN"], env.d(3, 1), [
        gl.LineSpec(account=env.A["520201"], debit=D(100), sector=sector),
        gl.LineSpec(account=env.A["110110"], credit=D(100)),
    ], user=env.accountant)
    gl.post_entry(e, env.accountant)
    tagged = e.lines.get(account=env.A["520201"])
    untagged = e.lines.get(account=env.A["110110"])
    assert tagged.sector_id == sector.pk
    assert untagged.sector_id is None


def test_reversal_preserves_the_original_lines_sector(env):
    sector = Sector.objects.create(company=env.c, code="S1", name="Manufacturing")
    e = gl.create_entry(env.c, env.J["GEN"], env.d(3, 1), [
        gl.LineSpec(account=env.A["520201"], debit=D(100), sector=sector),
        gl.LineSpec(account=env.A["110110"], credit=D(100)),
    ], user=env.accountant)
    gl.post_entry(e, env.accountant)
    rev = gl.reverse_entry(e, env.accountant)
    assert rev.lines.get(account=env.A["520201"]).sector_id == sector.pk


def test_invoice_line_can_carry_a_sector_through_to_posting(env):
    from apps.billing import services as billing
    from apps.billing.models import Invoice

    sector = Sector.objects.create(company=env.c, code="S1", name="Manufacturing")
    inv = Invoice.objects.create(company=env.c, move_type="out_invoice", partner=env.customer,
                                 currency_id=env.c.base_currency_id, date=env.d(3, 1), rate=1)
    InvoiceLine.objects.create(invoice=inv, description="Consulting", account=env.A["410102"],
                               quantity=1, unit_price=500, tax=env.vat0_s, sector=sector)
    posted = billing.post_invoice(inv, env.accountant)
    line = posted.journal_entry.lines.get(account=env.A["410102"])
    assert line.sector_id == sector.pk


def test_invoice_line_sector_survives_a_refund(env):
    from apps.billing import services as billing
    from apps.billing.models import Invoice

    sector = Sector.objects.create(company=env.c, code="S1", name="Manufacturing")
    inv = Invoice.objects.create(company=env.c, move_type="out_invoice", partner=env.customer,
                                 currency_id=env.c.base_currency_id, date=env.d(3, 1), rate=1)
    InvoiceLine.objects.create(invoice=inv, description="Consulting", account=env.A["410102"],
                               quantity=1, unit_price=500, tax=env.vat0_s, sector=sector)
    posted = billing.post_invoice(inv, env.accountant)
    refund = billing.create_refund(posted, env.accountant, reason_code="pricing_dispute")
    assert refund.lines.get().sector_id == sector.pk


def test_new_deferred_account_types_registered_in_the_right_class():
    assert ACCOUNT_TYPES["deferred_tax_asset"] == AccountClass.ASSET
    assert ACCOUNT_TYPES["deferred_income"] == AccountClass.LIABILITY


def test_new_companies_are_seeded_with_the_deferred_accounts(env):
    assert env.A["120601"].account_type == "deferred_tax_asset"
    assert env.A["220105"].account_type == "deferred_income"
