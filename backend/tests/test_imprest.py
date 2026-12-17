"""Item #26 -- imprest / petty-cash controls (FC review, Section 17 item 6): "the handbook has no
imprest or staff-advance concept. Proposed: ceiling EGP 50,000 per company, replenishment weekly
or when half is spent, a cap of EGP 100,000 on a single cash payment, one account per custodian
with a ceiling the system enforces, and mandatory documents for replenishment."

Built on top of the pre-existing Journal.is_imprest/imprest_amount fields (previously "purely
informational for the Petty Cash report", per their old comment) and AccountingSettings. Two
halves:

- Setup-time, always enforced regardless of imprest_policy (JournalSerializer.validate): one
  imprest account per custodian, each on its own GL account, and the company-wide aggregate
  ceiling across every custodian's float.
- Posting-time, gated by the new imprest_policy (allow/warn/block, same shape and default as
  overdraft_policy -- see apps.ledger.services.check_imprest): a cap on any single disbursement
  out of a fund, a cap on any top-up in (the fund's own ceiling), and a mandatory supporting
  document on every top-up. "Replenish weekly or when half spent" is surfaced as an informational
  flag on petty_cash_register, not a hard block.
"""
from decimal import Decimal

import pytest

from apps.billing import services as billing
from apps.billing.models import Payment
from apps.core.exceptions import BusinessError
from apps.core.models import Attachment, AuditLog
from apps.ledger import reports
from apps.ledger import services as gl

D = Decimal


def make_imprest(env, custodian, amount="20000", code="CSH", account_code="110101"):
    j = env.J[code]
    j.is_imprest = True
    j.imprest_amount = D(amount)
    j.custodian = custodian
    j.default_account = env.A[account_code]
    j.save()
    return j


def replenish(env, journal, amount, day=10, attach=False, user=None):
    user = user or env.accountant
    specs = [gl.LineSpec(account=journal.default_account, debit=D(amount)),
             gl.LineSpec(account=env.A["110110"], credit=D(amount))]
    entry = gl.create_entry(env.c, journal, env.d(1, day), specs, user=user)
    if attach:
        Attachment.objects.create(company=env.c, object_type="ledger.journalentry", object_id=entry.pk,
                                  file="x.pdf", original_name="replenish.pdf", content_type="application/pdf",
                                  size=10, sha256="x" * 64, uploaded_by=user)
    return gl.post_entry(entry, user)


def disburse(env, journal, amount, day=10):
    return Payment.objects.create(company=env.c, direction="outbound", partner=env.vendor, journal=journal,
                                  date=env.d(1, day), amount=D(amount), currency_id=env.c.base_currency_id)


# ---------------------------------------------------------------- setup-time (always enforced)

def test_imprest_journal_requires_custodian(api, env):
    cl = api(env.controller)
    r = cl.patch(f"/api/journals/{env.J['CSH'].pk}/", {"is_imprest": True, "imprest_amount": "10000"}, format="json")
    assert r.status_code == 400 and "custodian" in r.data


def test_one_imprest_account_per_custodian(api, env):
    cl = api(env.controller)
    r = cl.patch(f"/api/journals/{env.J['CSH'].pk}/",
                {"is_imprest": True, "imprest_amount": "10000", "custodian": env.clerk.pk}, format="json")
    assert r.status_code == 200, r.data
    r2 = cl.post("/api/journals/", {"code": "CSH2", "name": "Branch Petty Cash", "type": "cash",
                                    "default_account": env.A["110102"].pk, "is_imprest": True,
                                    "imprest_amount": "5000", "custodian": env.clerk.pk}, format="json")
    assert r2.status_code == 400 and "custodian" in r2.data


def test_each_custodian_needs_their_own_account(api, env):
    cl = api(env.controller)
    r = cl.patch(f"/api/journals/{env.J['CSH'].pk}/",
                {"is_imprest": True, "imprest_amount": "10000", "custodian": env.clerk.pk}, format="json")
    assert r.status_code == 200, r.data
    r2 = cl.post("/api/journals/", {"code": "CSH2", "name": "Branch Petty Cash", "type": "cash",
                                    "default_account": env.A["110101"].pk, "is_imprest": True,
                                    "imprest_amount": "5000", "custodian": env.accountant.pk}, format="json")
    assert r2.status_code == 400 and "default_account" in r2.data


def test_company_wide_imprest_ceiling_enforced(api, env):
    assert env.c.accounting.imprest_company_ceiling == D("50000")
    cl = api(env.controller)
    r = cl.patch(f"/api/journals/{env.J['CSH'].pk}/",
                {"is_imprest": True, "imprest_amount": "40000", "custodian": env.clerk.pk}, format="json")
    assert r.status_code == 200, r.data
    over = cl.post("/api/journals/", {"code": "CSH2", "name": "Branch Petty Cash", "type": "cash",
                                      "default_account": env.A["110102"].pk, "is_imprest": True,
                                      "imprest_amount": "20000", "custodian": env.accountant.pk}, format="json")
    assert over.status_code == 400 and "imprest_amount" in over.data  # 40000 + 20000 > 50000
    at_ceiling = cl.post("/api/journals/", {"code": "CSH2", "name": "Branch Petty Cash", "type": "cash",
                                            "default_account": env.A["110102"].pk, "is_imprest": True,
                                            "imprest_amount": "10000", "custodian": env.accountant.pk},
                         format="json")
    assert at_ceiling.status_code == 201, at_ceiling.data  # 40000 + 10000 == 50000, not over


# ---------------------------------------------------------------- posting-time (imprest_policy)

def test_imprest_allow_is_default_and_unenforced(env):
    assert env.c.accounting.imprest_policy == "allow"
    j = make_imprest(env, env.clerk, amount="20000")
    replenish(env, j, "30000")  # would blow the 20000 ceiling, and has no attachment -- both ignored
    assert gl.account_balance(env.c, j.default_account, env.d(1, 10)) == D("30000")


def test_imprest_warn_policy_posts_but_logs_warnings(env):
    env.c.accounting.imprest_policy = "warn"
    env.c.accounting.save()
    j = make_imprest(env, env.clerk, amount="20000")
    replenish(env, j, "30000")
    assert gl.account_balance(env.c, j.default_account, env.d(1, 10)) == D("30000")
    assert AuditLog.objects.filter(company=env.c, action="imprest_ceiling_warning").exists()
    assert AuditLog.objects.filter(company=env.c, action="imprest_missing_document_warning").exists()


def test_imprest_block_policy_blocks_ceiling_breach_but_controller_can_override(env):
    env.c.accounting.imprest_policy = "block"
    env.c.accounting.save()
    j = make_imprest(env, env.clerk, amount="20000")
    with pytest.raises(BusinessError) as ei:
        replenish(env, j, "30000", attach=True)  # attached, but still breaches the ceiling
    assert ei.value.code == "imprest_ceiling"
    assert gl.account_balance(env.c, j.default_account, env.d(1, 10)) == 0  # nothing posted

    specs = [gl.LineSpec(account=j.default_account, debit=D("30000")),
             gl.LineSpec(account=env.A["110110"], credit=D("30000"))]
    entry = gl.create_entry(env.c, j, env.d(1, 10), specs, user=env.accountant)
    Attachment.objects.create(company=env.c, object_type="ledger.journalentry", object_id=entry.pk, file="x.pdf",
                              original_name="replenish.pdf", content_type="application/pdf", size=10,
                              sha256="y" * 64, uploaded_by=env.accountant)
    gl.post_entry(entry, env.controller)  # Financial Controller (level 4+) can still post it
    assert gl.account_balance(env.c, j.default_account, env.d(1, 10)) == D("30000")


def test_imprest_block_policy_requires_a_document_to_replenish(env):
    env.c.accounting.imprest_policy = "block"
    env.c.accounting.save()
    j = make_imprest(env, env.clerk, amount="20000")
    with pytest.raises(BusinessError) as ei:
        replenish(env, j, "5000")  # within the ceiling, but no document attached
    assert ei.value.code == "imprest_missing_document"
    assert gl.account_balance(env.c, j.default_account, env.d(1, 10)) == 0

    replenish(env, j, "5000", attach=True)
    assert gl.account_balance(env.c, j.default_account, env.d(1, 10)) == D("5000")


def test_imprest_single_payment_cap(env):
    assert env.c.accounting.imprest_single_payment_cap == D("100000")
    # Lowered, and kept well under the pre-existing "Payment above threshold" approval rule
    # (100,000 in this USD test company -- see setup_company) so this test exercises the imprest
    # cap in isolation, not the separate approvals gate.
    env.c.accounting.imprest_policy = "block"
    env.c.accounting.imprest_single_payment_cap = D("50000")
    env.c.accounting.save()
    j = make_imprest(env, env.clerk, amount="200000")  # float set high so the cap, not the ceiling, is hit
    over = disburse(env, j, "60000")
    with pytest.raises(BusinessError) as ei:
        billing.post_payment(over, env.accountant)
    assert ei.value.code == "imprest_payment_cap"
    assert gl.account_balance(env.c, j.default_account, env.d(1, 10)) == 0

    within = disburse(env, j, "40000")
    billing.post_payment(within, env.accountant)
    assert gl.account_balance(env.c, j.default_account, env.d(1, 10)) == D("-40000")


def test_imprest_ordinary_journals_are_unaffected(env):
    """A journal that was never marked is_imprest is never inspected by check_imprest, whatever
    imprest_policy is set to."""
    env.c.accounting.imprest_policy = "block"
    env.c.accounting.save()
    # Kept under the "Large manual journal -> Controller" approval rule's 100,000 threshold (see
    # setup_company.py) so this posts outright, same as the other amounts in this file.
    specs = [gl.LineSpec(account=env.A["110110"], debit=D("40000")), gl.LineSpec(account=env.A["320102"],
                                                                                  credit=D("40000"))]
    entry = gl.create_entry(env.c, env.J["GEN"], env.d(1, 10), specs, user=env.accountant)
    gl.post_entry(entry, env.accountant)  # no imprest journal involved -- no error, even unattached
    assert gl.account_balance(env.c, env.A["110110"], env.d(1, 10)) == D("40000")


def test_petty_cash_register_reports_custodian_and_replenish_trigger(env):
    j = make_imprest(env, env.clerk, amount="10000")
    replenish(env, j, "10000", day=1, attach=True)
    disburse_pay = disburse(env, j, "6000", day=5)
    billing.post_payment(disburse_pay, env.accountant)

    rows = reports.petty_cash_register(env.c, env.d(1, 20))["rows"]
    row = next(r for r in rows if r["code"] == "CSH")
    assert row["custodian"] == "clerk"
    assert D(row["balance"]) == D("4000")
    assert row["due_for_topup"] is True
    assert row["due_for_replenish"] is True  # 4000 <= half of the 10000 float
