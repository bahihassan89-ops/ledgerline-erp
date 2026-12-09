"""Company CEO (read-only): a per-company role that lets a company's own top executive sign in
and see everything about that one company, with none of the platform-wide GlobalRole "CEO"'s
cross-company reach and no ability to create/post/manage anything. See apps.iam.permissions_catalog
.DEFAULT_ROLES."""
from decimal import Decimal

from django.utils import timezone

from apps.core.management.commands.setup_company import ensure_currencies, setup
from apps.core.models import Company
from apps.iam.models import Membership, Role
from apps.iam.permissions_catalog import AUDITOR, DEFAULT_ROLES

from .conftest import PWD, YEAR, make_user

ROLE_NAME = "Company CEO (read-only)"


def test_default_roles_includes_company_ceo_readonly():
    entry = next((r for r in DEFAULT_ROLES if r[0] == ROLE_NAME), None)
    assert entry is not None
    _, level, perms, limit = entry
    assert level == 5
    assert perms == AUDITOR
    assert limit == "0"
    # Read-only: every .view permission (plus the two pseudo-.view ones already folded into
    # AUDITOR) and the audit log, nothing that creates/posts/manages/decides anything.
    assert "ledger.report.view" in perms
    assert "audit.log.view" in perms
    assert not any(p.endswith((".manage", ".post", ".decide", ".create", ".run")) for p in perms)


def test_new_company_gets_company_ceo_role(db):
    ensure_currencies()
    c = Company.objects.create(name="Fresh Co", code="fresh", base_currency_id="USD")
    setup(c, Decimal("15"), YEAR)
    role = Role.objects.get(company=c, name=ROLE_NAME)
    assert role.level == 5
    assert set(role.permissions) == set(AUDITOR)
    assert role.approval_limit == Decimal("0")


def test_company_ceo_can_view_but_cannot_manage(env):
    user = make_user(env.c, "companyceo", ROLE_NAME)
    perms = user.permissions_for(env.c.pk)
    assert "ledger.report.view" in perms
    assert "sales.order.view" in perms
    assert "audit.log.view" in perms
    assert "sales.order.create" not in perms
    assert "ledger.entry.post" not in perms
    assert "iam.user.manage" not in perms
    assert "approvals.request.decide" not in perms


def test_company_ceo_has_no_visibility_into_other_company(env):
    ensure_currencies()
    other = Company.objects.create(name="Other Co", code="other", base_currency_id="USD")
    setup(other, Decimal("15"), YEAR)
    user = make_user(env.c, "companyceo2", ROLE_NAME)
    assert user.permissions_for(other.pk) == set()
    assert user.membership(other.pk) is None
