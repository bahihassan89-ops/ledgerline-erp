"""Company deactivation: a company admin requests it, three DISTINCT people -- one holding each
of the central GlobalRole seats (Central Financial Controller, Central Accounting Manager, CEO)
-- must independently sign off before Company.active flips False. See apps.core.models
.CompanyDeactivationRequest / apps.core.services.request_deactivation / decide_deactivation."""
import pytest

from apps.core import services as core_services
from apps.core.exceptions import BusinessError
from apps.core.models import CompanyDeactivationRequest
from apps.iam.models import GlobalRole


def _grant(user, role_name):
    user.global_roles.add(GlobalRole.objects.get(name=role_name))


def test_request_requires_core_company_manage_permission(env):
    with pytest.raises(BusinessError, match="core.company.manage") as exc:
        core_services.request_deactivation(env.c, env.clerk, "test cleanup")
    assert exc.value.code == "forbidden"


def test_request_requires_a_reason(env):
    with pytest.raises(BusinessError) as exc:
        core_services.request_deactivation(env.c, env.cfo, "   ")
    assert exc.value.code == "reason_required"


def test_full_three_way_approval_deactivates_company(env):
    _grant(env.controller, "Central Financial Controller")
    _grant(env.senior, "Central Accounting Manager")
    _grant(env.accountant, "CEO")

    req = core_services.request_deactivation(env.c, env.cfo, "demo company, no longer needed")
    assert req.state == CompanyDeactivationRequest.State.PENDING

    core_services.decide_deactivation(req, env.controller, "financial_controller", True)
    req.refresh_from_db()
    assert req.state == CompanyDeactivationRequest.State.PENDING
    env.c.refresh_from_db()
    assert env.c.active

    core_services.decide_deactivation(req, env.senior, "accounting_manager", True)
    core_services.decide_deactivation(req, env.accountant, "ceo", True)
    req.refresh_from_db()
    env.c.refresh_from_db()
    assert req.state == CompanyDeactivationRequest.State.APPROVED
    assert req.decided_at is not None
    assert not env.c.active


def test_rejecting_any_seat_rejects_the_whole_request(env):
    _grant(env.controller, "Central Financial Controller")
    _grant(env.senior, "Central Accounting Manager")
    _grant(env.accountant, "CEO")
    req = core_services.request_deactivation(env.c, env.cfo, "demo company")

    core_services.decide_deactivation(req, env.controller, "financial_controller", True)
    core_services.decide_deactivation(req, env.senior, "accounting_manager", False, comment="not a demo, keep it")
    req.refresh_from_db()
    env.c.refresh_from_db()
    assert req.state == CompanyDeactivationRequest.State.REJECTED
    assert env.c.active

    with pytest.raises(BusinessError, match="no longer pending") as exc:
        core_services.decide_deactivation(req, env.accountant, "ceo", True)
    assert exc.value.code == "not_pending"


def test_rejecting_requires_a_comment(env):
    _grant(env.controller, "Central Financial Controller")
    req = core_services.request_deactivation(env.c, env.cfo, "demo company")
    with pytest.raises(BusinessError) as exc:
        core_services.decide_deactivation(req, env.controller, "financial_controller", False)
    assert exc.value.code == "comment_required"


def test_same_person_cannot_fill_two_seats(env):
    # env.senior holds two of the three GlobalRoles -- should still only ever fill one seat.
    _grant(env.senior, "Central Financial Controller")
    _grant(env.senior, "CEO")
    _grant(env.accountant, "Central Accounting Manager")
    req = core_services.request_deactivation(env.c, env.cfo, "demo company")

    core_services.decide_deactivation(req, env.senior, "financial_controller", True)
    with pytest.raises(BusinessError, match="different person") as exc:
        core_services.decide_deactivation(req, env.senior, "ceo", True)
    assert exc.value.code == "sod_double_approval"
    req.refresh_from_db()
    assert req.state == CompanyDeactivationRequest.State.PENDING


def test_seat_cannot_be_decided_twice(env):
    _grant(env.controller, "Central Financial Controller")
    _grant(env.senior, "Central Financial Controller")  # two people hold the same GlobalRole
    req = core_services.request_deactivation(env.c, env.cfo, "demo company")

    core_services.decide_deactivation(req, env.controller, "financial_controller", True)
    with pytest.raises(BusinessError, match="already been decided") as exc:
        core_services.decide_deactivation(req, env.senior, "financial_controller", True)
    assert exc.value.code == "seat_already_decided"


def test_decide_requires_holding_the_named_role(env):
    _grant(env.controller, "CEO")  # does not hold Central Financial Controller
    req = core_services.request_deactivation(env.c, env.cfo, "demo company")
    with pytest.raises(BusinessError, match="do not hold") as exc:
        core_services.decide_deactivation(req, env.controller, "financial_controller", True)
    assert exc.value.code == "wrong_role"


def test_requester_cannot_decide_their_own_request(env):
    _grant(env.cfo, "Central Financial Controller")
    req = core_services.request_deactivation(env.c, env.cfo, "demo company")
    with pytest.raises(BusinessError, match="yourself requested") as exc:
        core_services.decide_deactivation(req, env.cfo, "financial_controller", True)
    assert exc.value.code == "sod_self_approval"


def test_api_request_and_decide_deactivation(api, env):
    _grant(env.controller, "Central Financial Controller")
    _grant(env.senior, "Central Accounting Manager")
    _grant(env.accountant, "CEO")

    cl = api(env.cfo)
    r = cl.post("/api/company-deactivations/", {"company": env.c.pk, "reason": "demo company"}, format="json")
    assert r.status_code == 201, r.data
    req_id = r.data["id"]

    # The requester (no global company.deactivate permission) cannot list or decide -- BusinessError
    # always maps to 422 in this codebase, same as every other permission-shaped check raised this
    # way (e.g. request_company_settings_change's "Missing permission: core.company.manage").
    r2 = cl.get("/api/company-deactivations/")
    assert r2.status_code == 422

    cl_fc = api(env.controller)
    r3 = cl_fc.get("/api/company-deactivations/")
    assert r3.status_code == 200
    assert any(row["id"] == req_id for row in r3.data["results"])

    r4 = cl_fc.post(f"/api/company-deactivations/{req_id}/decide/",
                    {"role": "financial_controller", "approve": True}, format="json")
    assert r4.status_code == 200, r4.data
    assert r4.data["state"] == "pending"

    cl_am = api(env.senior)
    cl_am.post(f"/api/company-deactivations/{req_id}/decide/",
              {"role": "accounting_manager", "approve": True}, format="json")
    cl_ceo = api(env.accountant)
    r5 = cl_ceo.post(f"/api/company-deactivations/{req_id}/decide/",
                     {"role": "ceo", "approve": True}, format="json")
    assert r5.status_code == 200, r5.data
    assert r5.data["state"] == "approved"
    env.c.refresh_from_db()
    assert not env.c.active
