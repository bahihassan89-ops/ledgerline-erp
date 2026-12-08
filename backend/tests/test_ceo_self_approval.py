"""CEO self-approval exception for Company Settings Change (raised 2026-12-08: the "UACC - DEMO"
company rename got stuck because admin -- the only level-5 user in the company -- both requested
and was blocked from approving their own request). Scoped narrowly in apps/approvals/services.py
decide(): only DocumentType.COMPANY_SETTINGS_CHANGE, only for is_superuser or the global CEO
("company.activate") permission -- every other document type keeps the unconditional SoD rule."""
from decimal import Decimal

import pytest

from apps.approvals import services as approvals
from apps.approvals.models import ApprovalRequest, ApprovalRule, DocumentType
from apps.billing.models import Invoice, InvoiceLine
from apps.billing import services as billing
from apps.core import services as core_services
from apps.core.exceptions import BusinessError
from apps.iam.models import GlobalRole


def _settings_change_rule(env):
    return ApprovalRule.objects.create(company=env.c, name="company settings sign-off",
                                       document_type=DocumentType.COMPANY_SETTINGS_CHANGE,
                                       min_amount=0, approver_levels=[5])


def test_ceo_can_approve_own_company_settings_change(env):
    _settings_change_rule(env)
    env.cfo.global_roles.add(GlobalRole.objects.get(name="CEO"))

    req = core_services.request_company_settings_change(env.c, env.cfo, changes={"name": "UACC - DEMO"})
    areq = ApprovalRequest.objects.get(document_id=req.pk, document_type=DocumentType.COMPANY_SETTINGS_CHANGE)
    assert areq.requested_by_id == env.cfo.pk

    approvals.decide(areq, env.cfo, True)
    areq.refresh_from_db()
    req.refresh_from_db()
    assert areq.state == ApprovalRequest.State.APPROVED
    assert req.state == "approved"


def test_non_ceo_still_blocked_from_self_approving_settings_change(env):
    _settings_change_rule(env)
    # No global CEO role granted -- env.cfo is only company-level level 5 here.
    req = core_services.request_company_settings_change(env.c, env.cfo, changes={"name": "UACC - DEMO"})
    areq = ApprovalRequest.objects.get(document_id=req.pk, document_type=DocumentType.COMPANY_SETTINGS_CHANGE)

    with pytest.raises(BusinessError, match="Segregation of duties") as exc:
        approvals.decide(areq, env.cfo, True)
    assert exc.value.code == "sod_self_approval"


def test_ceo_self_approval_exception_not_extended_to_other_document_types(env):
    # A CEO still cannot self-approve a vendor bill they themselves submitted -- the exception is
    # scoped to company_settings_change only.
    ApprovalRule.objects.create(company=env.c, name="business sign-off", document_type="vendor_bill",
                               min_amount=0, approver_levels=[5])
    env.cfo.global_roles.add(GlobalRole.objects.get(name="CEO"))

    bill = Invoice.objects.create(company=env.c, move_type="in_invoice", partner=env.vendor, currency_id="USD",
                                  date=env.d(6, 1), created_by=env.cfo)
    InvoiceLine.objects.create(invoice=bill, description="x", account=env.A["520303"], quantity=1,
                               unit_price=Decimal("1000"), tax=env.exempt_p)
    bill = billing.post_invoice(bill, env.cfo)
    areq = ApprovalRequest.objects.get(document_id=bill.pk, document_type="vendor_bill")

    with pytest.raises(BusinessError, match="Segregation of duties") as exc:
        approvals.decide(areq, env.cfo, True)
    assert exc.value.code == "sod_self_approval"


def test_ceo_sees_own_settings_change_request_in_mine_filter(api, env):
    _settings_change_rule(env)
    env.cfo.global_roles.add(GlobalRole.objects.get(name="CEO"))

    req = core_services.request_company_settings_change(env.c, env.cfo, changes={"name": "UACC - DEMO"})
    areq = ApprovalRequest.objects.get(document_id=req.pk, document_type=DocumentType.COMPANY_SETTINGS_CHANGE)

    cl = api(env.cfo)
    r = cl.get("/api/approval-requests/?mine=1")
    assert r.status_code == 200
    assert any(row["id"] == areq.pk for row in r.data["results"])

    r2 = cl.post(f"/api/approval-requests/{areq.pk}/approve/", {}, format="json")
    assert r2.status_code == 200, r2.data


def test_non_ceo_does_not_see_own_settings_change_request_in_mine_filter(api, env):
    _settings_change_rule(env)
    req = core_services.request_company_settings_change(env.c, env.cfo, changes={"name": "UACC - DEMO"})
    areq = ApprovalRequest.objects.get(document_id=req.pk, document_type=DocumentType.COMPANY_SETTINGS_CHANGE)

    cl = api(env.cfo)
    r = cl.get("/api/approval-requests/?mine=1")
    assert r.status_code == 200
    assert not any(row["id"] == areq.pk for row in r.data["results"])
