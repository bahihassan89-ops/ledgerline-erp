"""Company provisioning workflow: draft -> pending_approval -> active (or rejected).

A Controller configures a new company (chart of accounts, journals, taxes, roles, modules,
initial team) while it's a draft, then submits it; the CEO gives final approval before it
becomes usable. `Company.active` is the pre-existing gate that resolve_company()/
User.membership() already filter on, so a draft/pending company is automatically unusable by
every existing endpoint with no change to access resolution -- only approve() ever sets it True.
"""
from decimal import Decimal

from django.utils import timezone

from apps.core.exceptions import BusinessError
from apps.core.management.commands.setup_company import ensure_currencies, setup
from apps.core.modules import DEFAULT_MODULES_BY_TYPE, MODULE_REGISTRY

from . import audit, notify
from .models import (B2CEreceiptStatus, Company, CompanyDeactivationDecision, CompanyDeactivationRequest,
                     CompanyModule, CompanyState, Currency)


def create_draft_company(user, *, name, code, company_type, country="", currency=None, vat=None,
                         name_ar="", fy_start_month=1, year=None):
    if Company.objects.filter(code=code).exists():
        raise BusinessError("A company with this code already exists.", "duplicate_code")
    ensure_currencies()
    egypt = country.upper() == "EG"
    currency = currency or ("EGP" if egypt else "USD")
    if not Currency.objects.filter(code=currency).exists():
        raise BusinessError(f"Unknown currency {currency}.", "unknown_currency")
    company = Company.objects.create(
        name=name, name_ar=name_ar, legal_name=name, code=code, base_currency_id=currency,
        country=country.upper(), fiscal_year_start_month=fy_start_month, active=False,
        state=CompanyState.DRAFT, company_type=company_type, created_by=user,
    )
    vat = Decimal(str(vat)) if vat is not None else Decimal("14" if egypt else "15")
    setup(company, vat, year or timezone.localdate().year, egypt=egypt)
    set_modules(company, DEFAULT_MODULES_BY_TYPE.get(company_type, list(MODULE_REGISTRY)))
    audit.record("company_draft_created", company, company_id=company.pk)
    return company


def set_modules(company, module_codes):
    unknown = set(module_codes) - set(MODULE_REGISTRY)
    if unknown:
        raise BusinessError(f"Unknown module(s): {', '.join(sorted(unknown))}.", "unknown_module")
    wanted = set(module_codes)
    existing = {m.module_code: m for m in CompanyModule.objects.filter(company=company)}
    for code in wanted:
        if code in existing:
            if not existing[code].enabled:
                existing[code].enabled = True
                existing[code].save(update_fields=["enabled"])
        else:
            CompanyModule.objects.create(company=company, module_code=code, enabled=True)
    for code, m in existing.items():
        if code not in wanted and m.enabled:
            m.enabled = False
            m.save(update_fields=["enabled"])


def _require_state(company, *allowed):
    if company.state not in allowed:
        raise BusinessError(f"Company is '{company.state}'; expected one of {', '.join(allowed)}.",
                            "wrong_state")


def _users_with_global_perm(perm):
    from apps.iam.models import User
    return [u for u in User.objects.filter(global_roles__active=True).distinct().prefetch_related("global_roles")
            if u.has_global_perm(perm)]


def submit_company(company, user):
    _require_state(company, CompanyState.DRAFT, CompanyState.REJECTED)
    company.state = CompanyState.PENDING_APPROVAL
    company.submitted_by = user
    company.submitted_at = timezone.now()
    company.rejected_reason = ""
    company.save(update_fields=["state", "submitted_by", "submitted_at", "rejected_reason"])
    audit.record("company_submitted", company, company_id=company.pk)
    notify.send_many(_users_with_global_perm("company.activate"), f"Company awaiting approval: {company.name}",
                     url=f"/company-approvals?company={company.pk}", category="company")
    return company


def _grant_submitter_membership(company):
    """The Controller/Accounting Manager who drafted and submitted this company needs a real
    Membership to actually work in it day to day (company switcher, approvals, postings) --
    holding a *global* role (company.create/submit, membership.grant_any_company) only lets them
    provision companies and manage any company's team, it doesn't give them standing inside a
    company themselves, since that's governed entirely by Membership/Role like everyone else.
    Land them on the company-scoped Role whose level matches their highest global role, so e.g.
    a Central Financial Controller becomes that company's Financial Controller."""
    from apps.iam.models import Membership, Role

    user = company.submitted_by
    if user is None:
        return
    level = max((r.level for r in user.global_roles.filter(active=True)), default=None)
    if level is None:
        return
    role = (Role.objects.filter(company=company, level=level).first()
            or Role.objects.filter(company=company, level__lte=level).order_by("-level").first())
    if not role:
        return
    membership, _ = Membership.objects.get_or_create(user=user, company=company)
    membership.roles.add(role)
    if not membership.active:
        membership.active = True
        membership.save(update_fields=["active"])


def set_b2c_ereceipt_status(company, user, *, status, note=""):
    """Record an explicit determination of whether this company's B2C e-receipt obligation
    (منظومة الإيصال الإلكتروني, a separate ETA mandate from e-invoicing -- see
    ACCOUNTING_DESIGN.md §13.7) applies, instead of leaving it an unaddressed assumption.
    Called from the provisioning flow (Controller, before go-live) and from company settings
    (CFO, if ETA's taxpayer lists change later)."""
    if status not in B2CEreceiptStatus.values:
        raise BusinessError(f"Unknown status '{status}'.", "unknown_status")
    if status == B2CEreceiptStatus.APPLICABLE and not note.strip():
        raise BusinessError(
            "A note is required when the company is on an ETA e-receipt taxpayer list -- explain how B2C "
            "e-receipts are issued (a separate POS/ETA integration, or an accepted manual/paper-receipt gap) "
            "while this system does not yet support them.", "note_required")
    company.b2c_ereceipt_status = status
    company.b2c_ereceipt_note = note
    company.b2c_ereceipt_checked_by = user
    company.b2c_ereceipt_checked_at = timezone.now()
    company.save(update_fields=["b2c_ereceipt_status", "b2c_ereceipt_note", "b2c_ereceipt_checked_by",
                                "b2c_ereceipt_checked_at"])
    audit.record("b2c_ereceipt_status_set", company, {"status": status}, company_id=company.pk)
    return company


def approve_company(company, user):
    _require_state(company, CompanyState.PENDING_APPROVAL)
    if company.b2c_ereceipt_status == B2CEreceiptStatus.UNKNOWN:
        raise BusinessError(
            "B2C e-receipt applicability has not been checked for this company -- confirm whether its tax "
            "registration number is on an ETA e-receipt taxpayer list (see ACCOUNTING_DESIGN.md §13.7) "
            "before approving.", "b2c_ereceipt_unknown")
    company.state = CompanyState.ACTIVE
    company.active = True
    company.approved_by = user
    company.approved_at = timezone.now()
    company.save(update_fields=["state", "active", "approved_by", "approved_at"])
    _grant_submitter_membership(company)
    audit.record("company_approved", company, company_id=company.pk)
    notify.send(company.submitted_by, f"Company approved: {company.name}", category="company",
               url=f"/company?company={company.pk}", company_id=company.pk)
    return company


def reject_company(company, user, reason):
    _require_state(company, CompanyState.PENDING_APPROVAL)
    company.state = CompanyState.REJECTED
    company.rejected_reason = reason
    company.approved_by = user
    company.approved_at = timezone.now()
    company.save(update_fields=["state", "rejected_reason", "approved_by", "approved_at"])
    audit.record("company_rejected", company, {"reason": reason}, company_id=company.pk)
    notify.send(company.submitted_by, f"Company rejected: {company.name}", body=reason, category="company",
               url=f"/company-provisioning?company={company.pk}")
    return company


def request_company_settings_change(company, user, *, changes: dict, reason=""):
    """Open a maker-checker request to PATCH Company settings (item #8, FC's Section 3 and
    Section 17 item 4 review -- deliberately covers every field, not just lock_date, since
    gating the whole settings screen through mandatory approval is strictly stricter than the
    old lock_date-only special case). `changes` must already be the raw JSON-safe request body
    exactly as received by CompanyViewSetCurrent.current, validated once here, and re-validated
    again at apply time via CompanySerializer (settings can't drift between request and apply)."""
    from apps.approvals.models import DocumentType
    from apps.approvals.services import ensure_approved

    from .models import CompanySettingsChangeRequest
    from .serializers import CompanySerializer

    if not changes:
        raise BusinessError("No changes submitted.", "no_changes")
    if "core.company.manage" not in user.permissions_for(company.pk):
        raise BusinessError("Missing permission: core.company.manage", "forbidden")
    s = CompanySerializer(company, data=changes, partial=True)
    s.is_valid(raise_exception=True)
    req = CompanySettingsChangeRequest.objects.create(
        company=company, changes=changes, reason=reason, created_by=user)
    audit.record("company_settings_change_requested", req, {"changes": changes}, company_id=company.pk)
    if ensure_approved(company, DocumentType.COMPANY_SETTINGS_CHANGE, req, 0, user):
        req.state = "approved"
        req.save(update_fields=["state"])
    return req


def apply_company_settings_change(req, user):
    """Apply a CompanySettingsChangeRequest once it has cleared approval. Kept separate from the
    approval decision itself (which always goes through the generic ApprovalRequestViewSet.approve/
    reject) so any qualifying user can click Apply, not just the maker or the approver."""
    from .serializers import CompanySerializer

    if req.state != "approved":
        raise BusinessError("This settings change must be approved before it can be applied.", "not_approved")
    company = req.company
    s = CompanySerializer(company, data=req.changes, partial=True)
    s.is_valid(raise_exception=True)
    s.save()
    req.state = "done"
    req.save(update_fields=["state"])
    audit.record("company_settings_change_applied", company, {"request": req.pk, "changes": req.changes},
                 company_id=company.pk)
    return company


def request_deactivation(company, user, reason):
    """Open a company-deactivation request, cleared by unanimous sign-off from the three central
    GlobalRole seats (see CompanyDeactivationRequest). Any earlier pending request for the same
    company is superseded, mirroring ensure_approved()'s "cancel the old pending request" rule."""
    if not reason.strip():
        raise BusinessError("A reason is required.", "reason_required")
    if "core.company.manage" not in user.permissions_for(company.pk):
        raise BusinessError("Missing permission: core.company.manage", "forbidden")
    if not company.active:
        raise BusinessError("This company is already inactive.", "already_inactive")
    CompanyDeactivationRequest.objects.filter(
        company=company, state=CompanyDeactivationRequest.State.PENDING
    ).update(state=CompanyDeactivationRequest.State.CANCELLED)
    req = CompanyDeactivationRequest.objects.create(company=company, reason=reason, created_by=user)
    audit.record("company_deactivation_requested", req, {"reason": reason}, company_id=company.pk)
    notify.send_many(_users_with_global_perm("company.deactivate"),
                     f"Deactivation requested: {company.name}", body=reason,
                     url=f"/company-deactivations?request={req.pk}", category="company")
    return req


def decide_deactivation(req, user, role, approve, comment=""):
    """Record one of the three required sign-offs on a CompanyDeactivationRequest. `role` is
    which seat (financial_controller/accounting_manager/ceo) the user is acting under --
    required explicitly rather than inferred, because a user may hold more than one of the three
    GlobalRoles, and the whole point of this gate is three DISTINCT people, not three decisions:
    once a user has decided any seat on this request, they can't decide a different seat on the
    same request, even if they'd otherwise qualify for it (checked below). The requester is
    blocked from deciding their own request with no exception (unlike the narrower CEO
    self-approval carve-out for CompanySettingsChangeRequest -- see apps.approvals.services
    .decide) -- deactivation is far more consequential and, by design, has no undo, so the bar
    here is stricter, not more lenient."""
    if req.state != CompanyDeactivationRequest.State.PENDING:
        raise BusinessError("This request is no longer pending.", "not_pending")
    if role not in CompanyDeactivationRequest.REQUIRED_ROLES:
        raise BusinessError(f"Unknown role '{role}'.", "unknown_role")
    role_name = CompanyDeactivationRequest.ROLE_NAMES[role]
    if not user.global_roles.filter(name=role_name, active=True).exists():
        raise BusinessError(f"You do not hold the '{role_name}' global role.", "wrong_role")
    if req.created_by_id == user.pk:
        raise BusinessError("You cannot decide a deactivation request you yourself requested.",
                            "sod_self_approval")
    if req.decisions.filter(role=role).exists():
        raise BusinessError("This seat has already been decided.", "seat_already_decided")
    if req.decisions.filter(user=user).exists():
        raise BusinessError(
            "You already decided a different seat on this request -- a second seat needs a different person.",
            "sod_double_approval")
    if not approve and not comment:
        raise BusinessError("Please give a reason for rejecting.", "comment_required")
    CompanyDeactivationDecision.objects.create(request=req, role=role, user=user, approved=approve, comment=comment)
    if not approve:
        req.state = CompanyDeactivationRequest.State.REJECTED
        req.decided_at = timezone.now()
        req.save(update_fields=["state", "decided_at"])
        audit.record("company_deactivation_rejected", req, {"role": role, "comment": comment},
                     company_id=req.company_id)
        notify.send(req.created_by, f"Deactivation rejected: {req.company.name}", body=comment,
                   url=f"/company-deactivations?request={req.pk}", category="company")
        return req
    if req.decisions.count() >= len(CompanyDeactivationRequest.REQUIRED_ROLES):
        deactivate_company(req)
    else:
        notify.send_many(
            [u for u in _users_with_global_perm("company.deactivate") if not req.decisions.filter(user=u).exists()],
            f"Deactivation needs your sign-off: {req.company.name}", body=req.reason,
            url=f"/company-deactivations?request={req.pk}", category="company")
    return req


def deactivate_company(req):
    """Flip Company.active False once a CompanyDeactivationRequest has all three required
    sign-offs. Deliberately irreversible from inside the app -- there is no reactivate_company()
    -- this is for a company that turns out to be a mistake (a demo/test company, a duplicate),
    not a day-to-day on/off switch, so bringing one back is a judgment call for someone with
    direct database access, not a button. The Company row itself is never deleted: every
    business table references it with on_delete=PROTECT (CompanyScoped.company), so a company
    with any real usage can't be deleted without manually clearing every related row first --
    deactivating just makes it inert. resolve_company()/User.membership() already refuse an
    inactive company exactly as they refuse a draft/pending one, so no other code needs to change."""
    company = req.company
    company.active = False
    company.save(update_fields=["active"])
    req.state = CompanyDeactivationRequest.State.APPROVED
    req.decided_at = timezone.now()
    req.save(update_fields=["state", "decided_at"])
    audit.record("company_deactivated", company, {"request": req.pk}, company_id=company.pk)
    notify.send(req.created_by, f"Deactivated: {company.name}",
               url=f"/company-deactivations?request={req.pk}", category="company")
    return company
