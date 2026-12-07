"""Project: the analytic dimension requested by the FC alongside cost centre (item #21) --
company/branch/product/intercompany-partner already existed as real columns on JournalLine,
company-type already serves as the group "sector" classification, but project tracking did not
exist as its own dimension distinct from CostCenter. CRUD + permission parity with CostCenter,
and acceptance on journal/invoice lines, mirroring test_branches.py's pattern for Branch."""
from rest_framework.test import APIClient

from apps.billing.models import InvoiceLine
from apps.core.models import Project
from apps.ledger import services as gl

from .conftest import D, make_user


def client(env, user):
    c = APIClient()
    c.force_authenticate(user)
    c.credentials(HTTP_X_COMPANY=str(env.c.pk))
    return c


def test_project_api_crud_and_permission(env):
    senior = client(env, env.senior)
    r = senior.get("/api/projects/")
    assert r.status_code == 200
    results = r.data["results"] if "results" in r.data else r.data
    assert results == []

    r = senior.post("/api/projects/", {"code": "P1", "name": "New Warehouse Build"}, format="json")
    assert r.status_code == 201, r.content

    # Clerk lacks core.project.manage and cannot create a project, but can still list it, same
    # as cost centers.
    clerk = make_user(env.c, "proj_clerk", "Accounting Clerk")
    cl = client(env, clerk)
    assert cl.get("/api/projects/").status_code == 200
    assert cl.post("/api/projects/", {"code": "P2", "name": "Other"}, format="json").status_code == 403


def test_project_scoped_to_company(env, eg):
    Project.objects.create(company=env.c, code="P1", name="Local")
    foreign = Project.objects.create(company=eg.c, code="P1", name="Foreign")
    senior = client(env, env.senior)
    r = senior.get("/api/projects/")
    codes = {p["code"] for p in (r.data["results"] if "results" in r.data else r.data)}
    assert codes == {"P1"}
    assert foreign.company_id == eg.c.pk


def test_journal_line_can_carry_a_project(env):
    proj = Project.objects.create(company=env.c, code="P1", name="New Warehouse Build")
    e = gl.create_entry(env.c, env.J["GEN"], env.d(3, 1), [
        gl.LineSpec(account=env.A["520201"], debit=D(100), project=proj),
        gl.LineSpec(account=env.A["110110"], credit=D(100)),
    ], user=env.accountant)
    gl.post_entry(e, env.accountant)
    tagged = e.lines.get(account=env.A["520201"])
    untagged = e.lines.get(account=env.A["110110"])
    assert tagged.project_id == proj.pk
    assert untagged.project_id is None


def test_reversal_preserves_the_original_lines_project(env):
    proj = Project.objects.create(company=env.c, code="P1", name="New Warehouse Build")
    e = gl.create_entry(env.c, env.J["GEN"], env.d(3, 1), [
        gl.LineSpec(account=env.A["520201"], debit=D(100), project=proj),
        gl.LineSpec(account=env.A["110110"], credit=D(100)),
    ], user=env.accountant)
    gl.post_entry(e, env.accountant)
    rev = gl.reverse_entry(e, env.accountant)
    assert rev.lines.get(account=env.A["520201"]).project_id == proj.pk


def test_invoice_line_can_carry_a_project_through_to_posting(env):
    from apps.billing import services as billing
    from apps.billing.models import Invoice

    proj = Project.objects.create(company=env.c, code="P1", name="New Warehouse Build")
    inv = Invoice.objects.create(company=env.c, move_type="out_invoice", partner=env.customer,
                                 currency_id=env.c.base_currency_id, date=env.d(3, 1), rate=1)
    InvoiceLine.objects.create(invoice=inv, description="Consulting", account=env.A["410102"],
                               quantity=1, unit_price=500, tax=env.vat0_s, project=proj)
    posted = billing.post_invoice(inv, env.accountant)
    line = posted.journal_entry.lines.get(account=env.A["410102"])
    assert line.project_id == proj.pk
