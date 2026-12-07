"""Item #24 -- FC's review: "Keep it manual in phase 1 with a computation worksheet at 22.5%:
tax adjustments, thin capitalisation (2:1), bad-debt rules (Law 151/2026), withholding credits
and the dividend exemption." This worksheet only computes the number; booking corporate income
tax stays a normal manual journal entry against the existing Corporate Income Tax
Expense/Payable accounts -- nothing here posts to the ledger."""
from decimal import Decimal

import pytest

from apps.ledger import services
from apps.ledger.models import CitAdjustmentLine, CitWorksheet

D = Decimal


def make_fy(env):
    return services.create_fiscal_year(env.c, 2031, env.cfo)


def test_worksheet_computes_taxable_income_and_tax_due(env):
    fy = make_fy(env)
    ws = CitWorksheet.objects.create(company=env.c, fiscal_year=fy, accounting_profit=D("1000000"),
                                     thin_cap_disallowed_interest=D("50000"), bad_debt_disallowed=D("20000"),
                                     dividend_exemption=D("100000"), withholding_credits=D("30000"))
    CitAdjustmentLine.objects.create(worksheet=ws, description="Non-deductible entertainment", amount=D("15000"))
    CitAdjustmentLine.objects.create(worksheet=ws, description="Excess tax depreciation", amount=D("-5000"))

    assert ws.adjustments_total == D("10000")
    # 1,000,000 + 10,000 + 50,000 + 20,000 - 100,000 = 980,000
    assert ws.taxable_income == D("980000")
    # 980,000 * 22.5% - 30,000 withholding credits = 220,500 - 30,000
    assert ws.tax_due == D("190500.00")


def test_worksheet_taxable_income_never_taxes_a_loss(env):
    fy = make_fy(env)
    ws = CitWorksheet.objects.create(company=env.c, fiscal_year=fy, accounting_profit=D("-500000"))
    assert ws.taxable_income == D("-500000")
    assert ws.tax_due == D("0.00")  # clamped to zero base, no credits


def test_one_worksheet_per_fiscal_year(env):
    fy = make_fy(env)
    CitWorksheet.objects.create(company=env.c, fiscal_year=fy)
    with pytest.raises(Exception):
        CitWorksheet.objects.create(company=env.c, fiscal_year=fy)


# ---------------------------------------------------------------- API

def test_api_create_worksheet_with_lines(api, env):
    fy = make_fy(env)
    cl = api(env.controller)
    r = cl.post("/api/cit-worksheets/", {
        "fiscal_year": fy.pk, "accounting_profit": "1000000", "thin_cap_disallowed_interest": "50000",
        "bad_debt_disallowed": "0", "dividend_exemption": "0", "withholding_credits": "0",
        "lines": [{"description": "Non-deductible entertainment", "amount": "15000"}]}, format="json")
    assert r.status_code == 201, r.data
    assert D(r.data["adjustments_total"]) == D("15000")
    assert D(r.data["taxable_income"]) == D("1065000")
    assert r.data["state"] == "draft"


def test_accountant_cannot_create_worksheet_but_can_view(api, env):
    fy = make_fy(env)
    ws = CitWorksheet.objects.create(company=env.c, fiscal_year=fy, accounting_profit=D("100000"))
    cl = api(env.accountant)
    r = cl.post("/api/cit-worksheets/", {"fiscal_year": fy.pk, "accounting_profit": "1"}, format="json")
    assert r.status_code == 403
    r2 = cl.get(f"/api/cit-worksheets/{ws.pk}/")
    assert r2.status_code == 200


def test_finalize_locks_editing_and_reopen_unlocks_it(api, env):
    fy = make_fy(env)
    cl = api(env.controller)
    r = cl.post("/api/cit-worksheets/", {"fiscal_year": fy.pk, "accounting_profit": "500000", "lines": []},
               format="json")
    ws_id = r.data["id"]

    fin = cl.post(f"/api/cit-worksheets/{ws_id}/finalize/")
    assert fin.status_code == 200 and fin.data["state"] == "final"

    edit = cl.patch(f"/api/cit-worksheets/{ws_id}/", {"accounting_profit": "999"}, format="json")
    assert edit.status_code == 422

    reopened = cl.post(f"/api/cit-worksheets/{ws_id}/reopen/")
    assert reopened.status_code == 200 and reopened.data["state"] == "draft"

    edit2 = cl.patch(f"/api/cit-worksheets/{ws_id}/", {"accounting_profit": "999"}, format="json")
    assert edit2.status_code == 200
    assert D(edit2.data["accounting_profit"]) == D("999")


def test_cannot_finalize_an_already_final_worksheet(api, env):
    fy = make_fy(env)
    cl = api(env.controller)
    r = cl.post("/api/cit-worksheets/", {"fiscal_year": fy.pk, "accounting_profit": "500000", "lines": []},
               format="json")
    ws_id = r.data["id"]
    cl.post(f"/api/cit-worksheets/{ws_id}/finalize/")
    again = cl.post(f"/api/cit-worksheets/{ws_id}/finalize/")
    assert again.status_code == 422


def test_fiscal_year_from_another_company_rejected(api, env, eg):
    other_fy = services.create_fiscal_year(eg.c, 2031, eg.cfo)
    cl = api(env.controller)
    r = cl.post("/api/cit-worksheets/", {"fiscal_year": other_fy.pk, "accounting_profit": "1"}, format="json")
    assert r.status_code == 400
