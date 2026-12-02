"""Monthly job: python manage.py send_ceo_digest -- item #8 (FC's Section 3 and Section 17 item
4 review): "report to CEO monthly" on the three Level-5 approval gates added by this item (reopen
a locked period, change company settings, run year-end close). Meant to run in the same hourly
scheduler loop as run_recurring (see docker-compose.yml) -- idempotent per (company, calendar
month) via CeoDigestLog, so running it more than once a day is harmless; it only actually sends
once the first time it's invoked after a given month has fully elapsed.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.approvals.models import ApprovalRequest, DocumentType
from apps.core.models import CeoDigestLog, Company
from apps.core.services import _users_with_global_perm

DIGEST_DOC_TYPES = [DocumentType.PERIOD_REOPEN, DocumentType.COMPANY_SETTINGS_CHANGE, DocumentType.YEAR_END_CLOSE]


def _eligible_level5(company_id):
    """Company-scoped Level-5 users (e.g. a local CFO) -- separate from the global CEO, who may
    hold no Membership in this company at all (see apps.iam.models User's cross-company
    auto-elevation)."""
    from apps.iam.models import Membership
    users, seen = [], set()
    for m in (Membership.objects.filter(company_id=company_id, active=True)
             .select_related("user").prefetch_related("roles")):
        if m.user_id in seen:
            continue
        for r in m.roles.all():
            if r.active and r.level >= 5:
                users.append(m.user)
                seen.add(m.user_id)
                break
    return users


def digest_period(today):
    """The last fully-completed calendar month as of `today` -- always safe to compute (even on
    the 1st), since it never refers to the still-in-progress current month."""
    first_of_this_month = today.replace(day=1)
    last_day_prev_month = first_of_this_month - timedelta(days=1)
    return last_day_prev_month.replace(day=1), first_of_this_month


def send_for_company(company, period, period_end):
    if CeoDigestLog.objects.filter(company=company, period=period).exists():
        return False
    requests = list(ApprovalRequest.objects.filter(
        company=company, document_type__in=DIGEST_DOC_TYPES,
        created_at__date__gte=period, created_at__date__lt=period_end,
    ).select_related("requested_by").order_by("document_type", "created_at"))
    recipients = _users_with_global_perm("company.activate") + _eligible_level5(company.pk)
    if requests:
        lines = [f"- {DocumentType(r.document_type).label}: {r.document_label} "
                f"({r.state}, requested by {r.requested_by.username if r.requested_by else 'unknown'})"
                for r in requests]
        body = f"{len(requests)} level-5 approval action(s) in {period:%B %Y}:\n" + "\n".join(lines)
    else:
        body = f"No period-reopen, company-settings-change, or year-end-close actions in {period:%B %Y}."
    from apps.core import notify
    notify.send_many(recipients, f"Monthly oversight digest: {company.name} ({period:%B %Y})", body=body,
                     url="/approvals", category="company", company_id=company.pk)
    CeoDigestLog.objects.create(company=company, period=period)
    return True


class Command(BaseCommand):
    def handle(self, *a, **o):
        today = timezone.localdate()
        period, period_end = digest_period(today)
        sent = 0
        for company in Company.objects.filter(active=True):
            if send_for_company(company, period, period_end):
                sent += 1
        self.stdout.write(f"CEO digest for {period:%B %Y}: sent for {sent} company(ies)")
