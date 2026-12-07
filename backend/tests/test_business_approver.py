"""Item #23 -- FC's Ibrahim Aly: "Levels 1 to 5 are accounting roles only. We need a
business-approver role (company CEO or partner) with approval-only rights, set per company; our
payment tiers route through them." A business-approver Role sits outside the 0-5 accounting
ladder (level 6-10), carries only approvals.request.decide/.view, and is excluded from
level_for() so it never also grants the accounting-ladder overrides that method gates (overdraft
block, three-way-match tolerance, VAT-suspension clawback) or role-assignment anti-escalation --
only approval_level_for() (used solely by the approval engine's own step check) sees it."""
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from apps.approvals import services as approvals
from apps.approvals.models import ApprovalRequest, ApprovalRule
from apps.billing.models import Invoice, InvoiceLine
from apps.billing import services as billing
from apps.core.exceptions import BusinessError
from apps.iam.models import Membership, Role, User

PWD = "Str0ng!Password#1"


def make_business_approver(env, username, level=6, limit=None):
    role = Role.objects.create(company=env.c, name=f"Business Approver ({username})", level=level,
                               is_business_approver=True,
                               permissions=["approvals.request.decide", "approvals.request.view"],
                               approval_limit=limit)
    u = User.objects.create_user(username=username, email=f"{username}@t.local", password=PWD)
    m = Membership.objects.create(user=u, company=env.c, is_default=True)
    m.roles.set([role])
    return u, role


# ---------------------------------------------------------------- model-level validation

def test_role_clean_rejects_business_approver_level_in_accounting_band(env):
    role = Role(company=env.c, name="BA bad level", level=4, is_business_approver=True,
               permissions=["approvals.request.decide"])
    with pytest.raises(ValidationError, match="6-10"):
        role.full_clean()


def test_role_clean_rejects_business_approver_level_above_band(env):
    role = Role(company=env.c, name="BA too high", level=11, is_business_approver=True,
               permissions=["approvals.request.decide"])
    with pytest.raises(ValidationError, match="6-10"):
        role.full_clean()


def test_role_clean_accepts_business_approver_in_band(env):
    role = Role(company=env.c, name="BA ok", level=6, is_business_approver=True,
               permissions=["approvals.request.decide", "approvals.request.view"])
    role.full_clean()  # does not raise


def test_role_clean_rejects_business_approver_with_non_approval_permission(env):
    role = Role(company=env.c, name="BA scope creep", level=6, is_business_approver=True,
               permissions=["approvals.request.decide", "ledger.account.manage"])
    with pytest.raises(ValidationError, match="approval-only"):
        role.full_clean()


def test_role_clean_still_caps_ordinary_roles_at_5(env):
    role = Role(company=env.c, name="Ordinary too high", level=6, permissions=[])
    with pytest.raises(ValidationError, match="0-5"):
        role.full_clean()


# ---------------------------------------------------------------- API (create/assign)

def test_api_create_business_approver_role(api, env):
    cl = api(env.cfo)
    r = cl.post("/api/roles/", {"name": "CEO Approver", "level": 6, "is_business_approver": True,
                                "permissions": ["approvals.request.decide", "approvals.request.view"],
                                "approval_limit": "500000"}, format="json")
    assert r.status_code == 201, r.data


def test_api_rejects_business_approver_extra_permission(api, env):
    cl = api(env.cfo)
    r = cl.post("/api/roles/", {"name": "Overreaching Approver", "level": 6, "is_business_approver": True,
                                "permissions": ["approvals.request.decide", "ledger.account.manage"]}, format="json")
    assert r.status_code == 400
    assert "approval-only" in str(r.data)


def test_api_rejects_business_approver_wrong_level(api, env):
    cl = api(env.cfo)
    r = cl.post("/api/roles/", {"name": "Wrong Band", "level": 4, "is_business_approver": True,
                                "permissions": ["approvals.request.decide"]}, format="json")
    assert r.status_code == 400
    assert "6-10" in str(r.data)


def test_controller_can_create_and_assign_business_approver_role(api, env):
    # Controller (level 4) already holds iam.role.manage/iam.user.manage and
    # approvals.request.decide/.view -- they must be able to set this up themselves ("set per
    # company"), even though its level (6) is above their own accounting level.
    cl = api(env.controller)
    r = cl.post("/api/roles/", {"name": "Partner Approver", "level": 7, "is_business_approver": True,
                                "permissions": ["approvals.request.decide", "approvals.request.view"]},
               format="json")
    assert r.status_code == 201, r.data
    role_id = r.data["id"]
    new_user = cl.post("/api/users/", {"username": "partner1", "email": "partner1@t.local",
                                       "first_name": "P", "last_name": "One", "password": PWD,
                                       "role_ids": [role_id]}, format="json")
    assert new_user.status_code == 201, new_user.data


def test_assigning_business_approver_role_not_blocked_by_accounting_level(env):
    # Direct serializer-path regression for the same scenario: a level-4 Controller's own
    # accounting level must not block assigning a level-7 business-approver role (item #23),
    # even though it WOULD block assigning an ordinary level-5 CFO role to someone else.
    from apps.iam.serializers import UserSerializer

    ba_role = Role.objects.create(company=env.c, name="CEO Approver direct", level=7, is_business_approver=True,
                                  permissions=["approvals.request.decide", "approvals.request.view"])
    # Same permission set the Controller already holds, just at a higher ACCOUNTING level --
    # isolates the level check from the (separate) permissions-subset check.
    higher_ordinary_role = Role.objects.create(company=env.c, name="Higher Ordinary Role", level=5,
                                               permissions=sorted(env.controller.permissions_for(env.c.pk)))
    target = User.objects.create_user(username="assignee1", email="assignee1@t.local", password=PWD)
    Membership.objects.create(user=target, company=env.c, is_default=True)

    class Req:
        user = env.controller
    ser = UserSerializer(instance=target, data={"role_ids": [ba_role.pk]}, partial=True,
                         context={"company": env.c, "request": Req()})
    assert ser.is_valid(), ser.errors

    ser2 = UserSerializer(instance=target, data={"role_ids": [higher_ordinary_role.pk]}, partial=True,
                          context={"company": env.c, "request": Req()})
    assert not ser2.is_valid()
    assert "level is above yours" in str(ser2.errors)


# ---------------------------------------------------------------- level_for / approval_level_for split

def test_level_for_excludes_business_approver_role(env):
    u, _role = make_business_approver(env, "ba1", level=8)
    assert u.level_for(env.c.pk) == 0
    assert u.approval_level_for(env.c.pk) == 8
    assert u.permissions_for(env.c.pk) == {"approvals.request.decide", "approvals.request.view"}


def test_level_for_unaffected_when_user_also_holds_accounting_role(env):
    # A user holding BOTH an accounting role and a business-approver role keeps their accounting
    # level for level_for() (unaffected by the business-approver role) while approval_level_for()
    # sees the higher of the two.
    ba_role = Role.objects.create(company=env.c, name="Dual-hat approver", level=9, is_business_approver=True,
                                  permissions=["approvals.request.decide"])
    u = User.objects.create_user(username="dualhat", email="dualhat@t.local", password=PWD)
    m = Membership.objects.create(user=u, company=env.c, is_default=True)
    m.roles.set([ba_role, Role.objects.get(company=env.c, name="Senior Accountant")])
    assert u.level_for(env.c.pk) == 3          # Senior Accountant only
    assert u.approval_level_for(env.c.pk) == 9  # business-approver counted too


# ---------------------------------------------------------------- approval engine itself

def test_business_approver_can_decide_a_step_requiring_their_level(env):
    ApprovalRule.objects.create(company=env.c, name="business sign-off", document_type="vendor_bill",
                               min_amount=0, approver_levels=[8])
    ba, _role = make_business_approver(env, "ba2", level=8)

    bill = Invoice.objects.create(company=env.c, move_type="in_invoice", partner=env.vendor, currency_id="USD",
                                  date=env.d(6, 1), created_by=env.clerk)
    InvoiceLine.objects.create(invoice=bill, description="x", account=env.A["520303"], quantity=1, unit_price=20000,
                               tax=env.exempt_p)
    bill = billing.post_invoice(bill, env.clerk)
    req = ApprovalRequest.objects.get(document_id=bill.pk, document_type="vendor_bill")

    # The CFO (level 5, accounting-only) cannot clear a level-8 business-approver step.
    with pytest.raises(BusinessError, match="level 8"):
        approvals.decide(req, env.cfo, True)

    approvals.decide(req, ba, True)
    bill.refresh_from_db()
    assert bill.state == "approved"


def test_business_approver_limit_tiers_ceo_vs_partner(env):
    # FC: "company CEO up to EGP 500,000 and a partner above" -- modeled as two roles at the
    # SAME business-approver level with different approval_limit, reusing decide()'s existing
    # per-person limit check rather than inventing a second level.
    ApprovalRule.objects.create(company=env.c, name="business sign-off", document_type="vendor_bill",
                               min_amount=0, approver_levels=[8])
    ceo, _ = make_business_approver(env, "ceo_approver", level=8, limit=Decimal("500000"))
    partner, _ = make_business_approver(env, "partner_approver", level=8, limit=None)

    bill = Invoice.objects.create(company=env.c, move_type="in_invoice", partner=env.vendor, currency_id="USD",
                                  date=env.d(6, 1), created_by=env.clerk)
    InvoiceLine.objects.create(invoice=bill, description="x", account=env.A["520303"], quantity=1,
                               unit_price=600000, tax=env.exempt_p)
    bill = billing.post_invoice(bill, env.clerk)
    req = ApprovalRequest.objects.get(document_id=bill.pk, document_type="vendor_bill")

    with pytest.raises(BusinessError, match="approval limit"):
        approvals.decide(req, ceo, True)  # 600,000 > CEO's 500,000 limit
    approvals.decide(req, partner, True)  # unlimited
    bill.refresh_from_db()
    assert bill.state == "approved"


def test_business_approver_sees_own_pending_request_in_mine_filter(api, env):
    ApprovalRule.objects.create(company=env.c, name="business sign-off", document_type="vendor_bill",
                               min_amount=0, approver_levels=[8])
    ba, _role = make_business_approver(env, "ba3", level=8)

    bill = Invoice.objects.create(company=env.c, move_type="in_invoice", partner=env.vendor, currency_id="USD",
                                  date=env.d(6, 1), created_by=env.clerk)
    InvoiceLine.objects.create(invoice=bill, description="x", account=env.A["520303"], quantity=1, unit_price=20000,
                               tax=env.exempt_p)
    billing.post_invoice(bill, env.clerk)

    cl = api(ba)
    r = cl.get("/api/approval-requests/?mine=1")
    assert r.status_code == 200
    assert any(row["document_id"] == bill.pk for row in r.data["results"])

    r2 = cl.post(f"/api/approval-requests/{r.data['results'][0]['id']}/approve/", {}, format="json")
    assert r2.status_code == 200, r2.data


def test_business_approver_role_excluded_from_approval_matrix_accounting_overrides(env):
    # Sanity check that the three level_for()-gated accounting overrides (overdraft block,
    # three-way-match tolerance, VAT-suspension clawback) still see 0 for a pure business
    # approver -- level_for() must stay accounting-only.
    ba, _role = make_business_approver(env, "ba4", level=10)
    assert ba.level_for(env.c.pk) < 4  # below every override's ">= 4" gate
