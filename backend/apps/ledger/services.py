"""General-ledger posting engine.

Every financial event in the system (manual entry, invoice, payment, stock move) ends up as a
JournalEntry created and posted through this module. It is the single place where the
double-entry, period and account rules are enforced in Python (the DB triggers are the backstop).
"""
import calendar
from dataclasses import dataclass, field
from datetime import date as date_cls
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.approvals.models import DocumentType
from apps.approvals.services import ensure_approved
from apps.core import audit
from apps.core.exceptions import BusinessError
from apps.core.models import Attachment, Branch, ExchangeRate, Sequence
from apps.core.money import ZERO, D, round_to

from .models import (PL_CLASSES, Account, AccountClass, AccountingSettings, CitWorksheetState,
                     ClosedPeriodPostingRequest, EntryState, FiscalPeriod, FiscalYear, Journal, JournalEntry,
                     JournalLine, PeriodReopenRequest, PeriodState, Tax, TaxRateChangeRequest, YearEndCloseRequest)

# Tax control accounts (output/input VAT, WHT payable/receivable): per the FC review, these must only
# be posted by tax codes (sub-ledger invoices/bills -- always allow_control=True already) or by a
# manual entry in the dedicated "TAX" (Tax Settlements) journal -- never a free-form general entry.
TAX_CONTROL_TYPES = {"tax_output", "tax_input", "wht_payable", "wht_receivable"}


@dataclass
class LineSpec:
    """One journal line. `debit`/`credit` are in company BASE currency.
    `amount_currency` is the signed amount in the entry currency (defaults to debit - credit)."""
    account: Account
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    amount_currency: Decimal | None = None
    partner: object = None
    description: str = ""
    cost_center: object = None
    project: object = None
    sector: object = None
    tax: object = None
    tax_base: Decimal = ZERO
    product: object = None
    quantity: Decimal = ZERO
    due_date: date_cls | None = None
    extra: dict = field(default_factory=dict)


def default_branch(company) -> Branch:
    """Every entry needs a branch; callers that don't operate multiple branches don't have to
    think about it. Raises if setup_company hasn't run (every company is seeded with exactly
    one `is_main` branch -- see Branch.Meta's one_main_branch_per_company constraint)."""
    branch = Branch.objects.filter(company=company, is_main=True).first()
    if not branch:
        raise BusinessError("Company has no main branch. Run setup_company first.", "no_main_branch")
    return branch


def base_decimals(company) -> int:
    return company.base_currency.decimals


def to_base(company, amount, rate) -> Decimal:
    return round_to(D(amount) * D(rate), base_decimals(company))


def resolve_rate(company, currency_code, on_date, rate=None) -> Decimal:
    if currency_code == company.base_currency_id:
        return Decimal("1")
    if rate:
        rate = D(rate)
        if rate <= 0:
            raise BusinessError("Exchange rate must be positive.", "invalid_rate")
        return rate
    return ExchangeRate.rate_for(company, currency_code, on_date)


def lines_from_document_amounts(company, rate, rows):
    """Convert rows of (LineSpec with debit/credit in DOCUMENT currency) into base currency,
    keeping amount_currency, and push any conversion rounding difference onto the largest line
    so the entry balances exactly in base currency."""
    doc_diff = sum((D(s.debit) - D(s.credit) for s in rows), ZERO)
    if doc_diff:
        raise BusinessError(f"Entry is not balanced in document currency (difference {doc_diff}).", "unbalanced")
    out = []
    for spec in rows:
        doc_amount = D(spec.debit) - D(spec.credit)
        base = to_base(company, abs(doc_amount), rate)
        spec.amount_currency = doc_amount
        spec.debit, spec.credit = (base, ZERO) if doc_amount > 0 else (ZERO, base)
        out.append(spec)
    diff = sum((s.debit - s.credit for s in out), ZERO)
    if diff:
        # Put the rounding cent on the side that has more lines (it accumulated the rounding),
        # so a single bank/control line keeps its exact converted amount.
        debits = [s for s in out if s.debit]
        credits = [s for s in out if s.credit]
        side = debits if len(debits) >= len(credits) else credits
        biggest = max(side, key=lambda s: s.debit + s.credit)
        if biggest.debit:
            biggest.debit -= diff
        else:
            biggest.credit += diff
    return out


# --------------------------------------------------------------------------- periods

def find_period(company, on_date) -> FiscalPeriod:
    period = (FiscalPeriod.objects.select_related("fiscal_year")
              .filter(company=company, start_date__lte=on_date, end_date__gte=on_date)
              .order_by("number").first())
    if not period:
        raise BusinessError(f"No fiscal period covers {on_date}. Create the fiscal year first.", "no_period")
    return period


def check_posting_date(company, on_date, user, *, closing=False, entry=None, dry_run=False) -> FiscalPeriod:
    """`dry_run=True` validates everything (including whether an approved closed-period override
    exists) without consuming that override or recording the future-date audit warning -- used by
    post_entry() to check an entry's posting date *before* sending it for approval (FC screen-
    review item #2, 2026-12-16 transaction-test report), so the override is only ever actually
    consumed by a real post."""
    if company.lock_date and on_date <= company.lock_date:
        raise BusinessError(f"Books are locked up to {company.lock_date}.", "lock_date")
    period = find_period(company, on_date)
    if period.state == PeriodState.LOCKED:
        raise BusinessError(f"Period {period.name} is locked.", "period_locked")
    if period.fiscal_year.closed and not closing:
        raise BusinessError(f"Fiscal year {period.fiscal_year.name} is closed.", "year_closed")
    if period.state == PeriodState.CLOSED and not closing:
        if "ledger.period.post_closed" not in user.permissions_for(company.pk):
            raise BusinessError(f"Period {period.name} is closed. Only authorised users may post into it.",
                                "period_closed")
        # Item #9 (FC's Section 17 item 4 review continued): holding ledger.period.post_closed is
        # no longer enough by itself -- a second, CFO/CEO-level approver must also have cleared a
        # ClosedPeriodPostingRequest for this period first (see request_closed_period_posting).
        # Each approved request authorises exactly one posting; it's consumed here (unless dry_run).
        override = (ClosedPeriodPostingRequest.objects.select_for_update()
                   .filter(company=company, period=period, state="approved").order_by("created_at").first())
        if not override:
            raise BusinessError(
                f"Period {period.name} is closed. Submit a posting-override request with a reason first -- "
                "it needs a second, CFO/CEO-level approval before anything can post into it.",
                "period_closed_needs_approval")
        if not dry_run:
            override.state = "done"
            override.consumed_by = user
            override.consumed_at = timezone.now()
            # FC screen-review item #6 (2026-12-13): record which entry this override actually
            # authorised, so reports.post_close_entries() can list real postings, not just requests.
            override.entry = entry
            override.save(update_fields=["state", "consumed_by", "consumed_at", "entry"])
            audit.record("consume_closed_period_posting", override, {"period": period.pk}, company_id=company.pk)
    # Item #36 -- future-dated document control, opt-in per company (default "allow" leaves prior
    # behaviour untouched). Checked after the existing lock/period rules so those take precedence.
    settings = getattr(company, "accounting", None)
    policy = getattr(settings, "future_date_policy", "allow") if settings else "allow"
    if policy != "allow" and on_date > timezone.localdate():
        if policy == "block":
            raise BusinessError(f"Document dated {on_date} is in the future; future-dated postings are "
                                "blocked by company policy.", "future_dated")
        if not dry_run:
            audit.record("future_dated_posting_warning", None, {"date": str(on_date)}, company_id=company.pk,
                         object_type="ledger.journalentry")
    return period


def account_balance(company, account, as_of) -> Decimal:
    """Posted balance of `account` as of (inclusive) `as_of`, debit-normal sign, in base
    currency -- the same Sum(debit)-Sum(credit) aggregate every other balance consumer in this
    codebase already uses (apps.banking.services.reconciliation_report, apps.ledger.reports.
    petty_cash_register/liquidity_view); there is no maintained running-balance field anywhere."""
    agg = JournalLine.objects.filter(company=company, account=account, posted=True,
                                     date__lte=as_of).aggregate(d=Sum("debit"), c=Sum("credit"))
    return (agg["d"] or ZERO) - (agg["c"] or ZERO)


def check_overdraft(company, account, as_of, delta, user):
    """Item #16 -- warn (or block) a posting that would run a bank/cash account further below
    zero than its agreed overdraft facility (Account.overdraft_limit). Same allow/warn/block
    shape, and the same precedence (checked last, after the harder lock/period rules), as
    check_posting_date's future_date_policy check above. `delta` is the net base-currency change
    this posting applies to `account` (positive increases its balance); only ever meaningful for
    account_type "bank"/"cash" -- anything else is a no-op."""
    if account.account_type not in ("bank", "cash"):
        return
    settings = getattr(company, "accounting", None)
    policy = getattr(settings, "overdraft_policy", "allow") if settings else "allow"
    if policy == "allow":
        return
    resulting = account_balance(company, account, as_of) + D(delta)
    if resulting >= -account.overdraft_limit:
        return
    if policy == "block" and user.level_for(company.pk) < 4:
        raise BusinessError(
            f"Posting this would overdraw {account.code} {account.name} to {resulting:,.2f} "
            f"(facility {account.overdraft_limit:,.2f} below zero). A Financial Controller "
            "(level 4+) must post this.", "overdraft")
    audit.record("overdraft_warning", account, {"resulting_balance": str(resulting),
                                                 "overdraft_limit": str(account.overdraft_limit)},
                 company_id=company.pk)


def check_imprest(entry, lines, user):
    """Item #26 -- imprest / petty-cash controls (FC review, Section 17 item 6). Applies to every
    line of every entry that moves an imprest journal's own cash account, however it got posted
    (an ordinary Payment disbursement or a manual replenishment entry -- there is no separate
    "transfer" document in this system) -- so this is checked once here, in post_entry, rather
    than duplicated in apps.billing.services.post_payment. Same allow/warn/block shape and the
    same Financial Controller (level 4+) override valve as check_overdraft above; same default
    ("allow", so existing companies/tests are unaffected until a company opts in)."""
    company = entry.company
    imprest_accounts = {j.default_account_id: j for j in
                        Journal.objects.filter(company=company, is_imprest=True, default_account__isnull=False)}
    if not imprest_accounts:
        return
    settings_ = getattr(company, "accounting", None)
    policy = getattr(settings_, "imprest_policy", "allow") if settings_ else "allow"
    if policy == "allow":
        return

    def _violate(journal, message, code):
        if policy == "block" and user.level_for(company.pk) < 4:
            raise BusinessError(message, code)
        audit.record(f"{code}_warning", journal, {"message": message}, company_id=company.pk)

    for ln in lines:
        j = imprest_accounts.get(ln.account_id)
        if not j:
            continue
        net = ln.debit - ln.credit
        if net > 0:  # a top-up into the fund
            resulting = account_balance(company, j.default_account, entry.date) + net
            if resulting > j.imprest_amount:
                _violate(j, f"Replenishing {j.code} to {resulting:,.2f} would exceed its "
                           f"{j.imprest_amount:,.2f} ceiling.", "imprest_ceiling")
            if not Attachment.objects.filter(company=company, object_type="ledger.journalentry",
                                             object_id=entry.pk).exists():
                _violate(j, f"Replenishing {j.code} needs a supporting document attached to this "
                           "entry first.", "imprest_missing_document")
        elif net < 0:  # a disbursement out of the fund
            cap = settings_.imprest_single_payment_cap
            if -net > cap:
                _violate(j, f"This payment of {-net:,.2f} from {j.code} exceeds the {cap:,.2f} "
                           "single-payment cap for imprest funds.", "imprest_payment_cap")


def create_fiscal_year(company, start_year: int, user=None) -> FiscalYear:
    m = company.fiscal_year_start_month
    start = date_cls(start_year, m, 1)
    end_month = (m - 2) % 12 + 1
    end_year = start_year if m == 1 else start_year + 1
    end = date_cls(end_year, end_month, calendar.monthrange(end_year, end_month)[1])
    if FiscalYear.objects.filter(company=company, start_date__lte=end, end_date__gte=start).exists():
        raise BusinessError("A fiscal year overlapping these dates already exists.", "fy_overlap")
    name = str(start_year) if m == 1 else f"{start_year}/{end_year % 100:02d}"
    fy = FiscalYear.objects.create(company=company, name=name, start_date=start, end_date=end, created_by=user)
    y, mo = start_year, m
    for n in range(1, 13):
        last = calendar.monthrange(y, mo)[1]
        FiscalPeriod.objects.create(company=company, fiscal_year=fy, number=n,
                                    name=f"{calendar.month_abbr[mo]} {y}", start_date=date_cls(y, mo, 1),
                                    end_date=date_cls(y, mo, last), created_by=user)
        mo += 1
        if mo > 12:
            mo, y = 1, y + 1
    audit.record("create_fiscal_year", fy)
    return fy


def _check_intercompany_reconciled(company, as_of):
    """Block a close/lock if any of this company's intercompany partners are out of balance with
    their mirror record (or have no mirror at all) as of the close date -- per the FC's go-live
    requirement: a mandatory partner code, a mirror entry, a reconciliation report and a lock
    before close. Same gate pattern as the draft-entries / earlier-open-period checks below."""
    from apps.ledger import reports
    ic = reports.intercompany_reconciliation(as_of, company=company)
    bad = [r for r in ic["rows"] if not r["reconciled"]]
    if bad:
        no_mirror = sum(1 for r in bad if r["mirror_partner_id"] is None)
        detail = f"{len(bad)} intercompany partner(s) are not reconciled with their mirror as of {as_of}"
        if no_mirror:
            detail += f" ({no_mirror} have no mirror record in the linked company)"
        raise BusinessError(detail + ".", "intercompany_unreconciled")


def set_period_state(period, state, user, *, force_reopen=False):
    """`force_reopen` is only ever passed True by apply_period_reopen() below, once a
    PeriodReopenRequest has cleared the generic approval flow -- never from a view, so a locked
    *or closed* period can still never be reopened by a single actor (item #8 / FC's Section 3
    and Section 17 item 4 review; extended to CLOSED periods per FC's 2026-12-16 transaction-test
    report, item #1 -- reopening a CLOSED period used to need only ledger.period.close, the same
    permission that closed it, so the same Controller could reopen and post into it alone, with
    no second approval or recorded reason)."""
    perms = user.permissions_for(period.company_id)
    if period.state == PeriodState.LOCKED and not force_reopen:
        raise BusinessError("A locked period cannot be reopened directly. Submit a reopen request instead.",
                            "period_locked")
    if period.state == PeriodState.CLOSED and state == PeriodState.OPEN and not force_reopen:
        raise BusinessError("A closed period cannot be reopened directly. Submit a reopen request instead.",
                            "period_closed")
    need = "ledger.period.lock" if state == PeriodState.LOCKED else "ledger.period.close"
    if need not in perms:
        raise BusinessError(f"Missing permission: {need}", "forbidden")
    if state == PeriodState.LOCKED:
        earlier_open = FiscalPeriod.objects.filter(company_id=period.company_id, start_date__lt=period.start_date,
                                                   state=PeriodState.OPEN).exists()
        if earlier_open:
            raise BusinessError("Close all earlier periods before locking this one.", "earlier_open")
        _check_intercompany_reconciled(period.company, period.end_date)
    if state in (PeriodState.CLOSED, PeriodState.LOCKED):
        drafts = JournalEntry.objects.filter(company_id=period.company_id, state=EntryState.DRAFT,
                                             date__gte=period.start_date, date__lte=period.end_date).count()
        if drafts and state == PeriodState.LOCKED:
            raise BusinessError(f"{drafts} draft entries are dated in this period. Post or delete them first.",
                                "drafts_in_period")
    old = period.state
    period.state = state
    period.save(update_fields=["state", "updated_at"])
    audit.record("period_state", period, {"state": [old, state]})
    return period


@transaction.atomic
def request_period_reopen(period, user, *, reason=""):
    """Open a maker-checker request to reopen a LOCKED or CLOSED period (item #8, FC's Section 3
    and Section 17 item 4 review; extended to CLOSED periods per FC's 2026-12-16 transaction-test
    report, item #1). The maker still needs ledger.period.close; the period only actually reopens
    once a second, CFO/CEO-level approver clears it -- see apply_period_reopen() and
    set_period_state()'s force_reopen guard."""
    if period.state not in (PeriodState.LOCKED, PeriodState.CLOSED):
        raise BusinessError("Only a locked or closed period can be reopened.", "not_reopenable")
    if "ledger.period.close" not in user.permissions_for(period.company_id):
        raise BusinessError("Missing permission: ledger.period.close", "forbidden")
    req = PeriodReopenRequest.objects.create(
        company=period.company, period=period, from_state=period.state, reason=reason, created_by=user)
    if ensure_approved(period.company, DocumentType.PERIOD_REOPEN, req, 0, user):
        req.state = "approved"
        req.save(update_fields=["state"])
    return req


@transaction.atomic
def apply_period_reopen(req, user):
    """Reopen the period onto OPEN -- the only path that may ever move a LOCKED or CLOSED period
    back to OPEN, and only once `req` has cleared approval."""
    if req.state != "approved":
        raise BusinessError("This reopen request must be approved before it can be applied.", "not_approved")
    period = set_period_state(req.period, PeriodState.OPEN, user, force_reopen=True)
    req.state = "done"
    req.save(update_fields=["state"])
    audit.record("apply_period_reopen", period, {"request": req.pk, "reason": req.reason})
    return period


@transaction.atomic
def request_closed_period_posting(period, user, *, reason=""):
    """Maker step for item #9 (FC's Section 17 item 4 review continued): posting into a CLOSED
    period, which ledger.period.post_closed alone used to authorise outright, now also needs a
    second, CFO/CEO-level approval with a recorded reason -- see check_posting_date(), which
    consumes the approved request the moment something actually posts into `period`."""
    if period.state != PeriodState.CLOSED:
        raise BusinessError("Only a closed (not open or locked) period needs a posting-override request.",
                            "not_closed")
    if "ledger.period.post_closed" not in user.permissions_for(period.company_id):
        raise BusinessError("Missing permission: ledger.period.post_closed", "forbidden")
    req = ClosedPeriodPostingRequest.objects.create(company=period.company, period=period, reason=reason,
                                                     created_by=user)
    if ensure_approved(period.company, DocumentType.CLOSED_PERIOD_POSTING, req, 0, user):
        req.state = "approved"
        req.save(update_fields=["state"])
    return req


# --------------------------------------------------------------------------- entries

@transaction.atomic
def create_entry(company, journal, on_date, lines, *, user=None, reference="", narration="",
                 currency=None, rate=None, source=None, is_closing=False, branch=None) -> JournalEntry:
    if journal.company_id != company.pk:
        raise BusinessError("Journal belongs to another company.", "cross_company")
    branch = branch or default_branch(company)
    if branch.company_id != company.pk:
        raise BusinessError("Branch belongs to another company.", "cross_company")
    currency_code = getattr(currency, "code", currency) or company.base_currency_id
    rate = resolve_rate(company, currency_code, on_date, rate)
    entry = JournalEntry.objects.create(
        company=company, journal=journal, branch=branch, date=on_date, reference=reference[:120],
        narration=narration, currency_id=currency_code, rate=rate, created_by=user, is_closing=is_closing,
        source_type=source[0] if source else "", source_id=source[1] if source else None,
    )
    _write_lines(entry, lines)
    audit.record("create", entry, {"journal": journal.code, "lines": len(lines)})
    return entry


def _write_lines(entry, lines):
    company = entry.company
    objs = []
    for i, s in enumerate(lines, start=1):
        # Normalise to one non-negative side (a negative debit is a credit and vice versa).
        net = round_to(D(s.debit) - D(s.credit), base_decimals(company))
        debit, credit = (net, ZERO) if net > 0 else (ZERO, -net)
        if not net:
            continue  # zero lines carry no information
        amount_currency = s.amount_currency if s.amount_currency is not None else debit - credit
        objs.append(JournalLine(
            entry=entry, company=company, sequence=i, account=s.account, partner=s.partner,
            description=(s.description or "")[:255], debit=debit, credit=credit, currency_id=entry.currency_id,
            amount_currency=amount_currency, cost_center=s.cost_center, project=s.project, sector=s.sector, tax=s.tax,
            tax_base=D(s.tax_base),
            product=s.product, quantity=D(s.quantity), due_date=s.due_date, date=entry.date,
            account_type=s.account.account_type, branch_id=entry.branch_id,
        ))
    JournalLine.objects.bulk_create(objs)


@transaction.atomic
def replace_lines(entry, lines):
    if entry.state != EntryState.DRAFT:
        raise BusinessError("Only draft entries can be edited.", "not_draft")
    old_count = entry.lines.count()
    entry.lines.all().delete()
    _write_lines(entry, lines)
    audit.record("update_lines", entry, {"lines": [old_count, len(lines)]})


def draft_warnings(entry) -> list:
    """Non-blocking preview, at draft-save time, of the control-account and closed/locked-period
    checks post_entry() enforces at submission -- so the preparer sees the problem immediately
    instead of only once they try to submit (FC's 2026-12-20 transaction-test report, round 4,
    "Checks at entry"). A draft must stay saveable either way; this never raises."""
    warnings = []
    if entry.is_manual:
        for ln in entry.lines.select_related("account"):
            acc = ln.account
            if acc.is_control:
                tag = f"Line {ln.sequence} ({acc.code})"
                if acc.account_type in TAX_CONTROL_TYPES:
                    warnings.append(f"{tag}: '{acc.name}' is a tax control account; post it via tax codes on "
                                    f"invoices/bills, or a manual entry in the Tax Settlements journal.")
                else:
                    warnings.append(f"{tag}: '{acc.name}' is a control account; use invoices/payments/stock "
                                    f"operations.")
    try:
        check_posting_date(entry.company, entry.date, entry.created_by, entry=entry, dry_run=True)
    except BusinessError as e:
        if e.code in ("period_locked", "year_closed", "period_closed", "period_closed_needs_approval", "lock_date"):
            warnings.append(e.message)
    return warnings


@transaction.atomic
def post_entry(entry, user, *, allow_control=False, closing=False) -> JournalEntry:
    entry = JournalEntry.objects.select_for_update().select_related("journal", "company").get(pk=entry.pk)
    company = entry.company
    if entry.state == EntryState.TO_APPROVE:
        raise BusinessError("This document is waiting for approval.", "awaiting_approval")
    if entry.state not in (EntryState.DRAFT, EntryState.APPROVED):
        raise BusinessError(f"Entry {entry} cannot be posted from state '{entry.state}'.", "not_draft")
    if not entry.journal.active:
        raise BusinessError("Journal is inactive.", "journal_inactive")
    if entry.is_manual and not entry.journal.allow_manual and not closing:
        raise BusinessError(f"Journal {entry.journal.code} does not accept manual entries.", "journal_not_manual")

    lines = list(entry.lines.select_related("account"))
    errors = []
    if len(lines) < 2:
        errors.append("An entry needs at least two lines.")
    total_debit = total_credit = ZERO
    for ln in lines:
        acc = ln.account
        tag = f"Line {ln.sequence} ({acc.code})"
        if acc.company_id != company.pk:
            errors.append(f"{tag}: account belongs to another company.")
        if acc.is_group:
            errors.append(f"{tag}: '{acc.name}' is a group account; post to one of its sub-accounts.")
        if not acc.active:
            errors.append(f"{tag}: account is inactive.")
        if acc.is_control and entry.is_manual and not allow_control:
            if acc.account_type in TAX_CONTROL_TYPES:
                if entry.journal.code != "TAX":
                    errors.append(f"{tag}: '{acc.name}' is a tax control account; post it via tax codes on "
                                  f"invoices/bills, or a manual entry in the Tax Settlements journal.")
            else:
                errors.append(f"{tag}: '{acc.name}' is a control account; use invoices/payments/stock operations.")
        if acc.reconcilable and not ln.partner_id:
            errors.append(f"{tag}: a customer/vendor is required on receivable/payable accounts.")
        # FC screen-review item #3 (2026-12-13): without a partner tag, 110207/210106 balances
        # can never be broken out per related company -- see reports.related_party_balances(),
        # which reuses the same partner filter general_ledger() already applies generically.
        # Scoped to current_asset/current_liability (mirrors consolidation.BS_IC_TYPES) -- NOT
        # every is_intercompany account: 410105/510104/420106/530106 are intercompany P&L
        # accounts whose line, on an ordinary invoice, never carries a partner by design (see
        # consolidation.py's docstring, mechanism 1 vs. 2), and 120401/120402/310301 are the
        # investment/NCI accounts consolidation.py deliberately excludes from this tradeable-
        # balance reasoning entirely.
        if acc.is_intercompany and acc.account_type in ("current_asset", "current_liability") and not ln.partner_id:
            errors.append(f"{tag}: a related-company partner is required on intercompany accounts.")
        # FC's 2026-12-23 round-5 addendum, item #9: a company can require a cost center on every
        # expense-class account at once, instead of flipping Account.requires_cost_center on each
        # one individually.
        if (acc.requires_cost_center or
                (company.require_cost_center_on_expenses and acc.account_class == AccountClass.EXPENSE)
           ) and not ln.cost_center_id:
            errors.append(f"{tag}: a cost center is required for this account.")
        if acc.currency_id and acc.currency_id != entry.currency_id:
            errors.append(f"{tag}: account only accepts {acc.currency_id}.")
        if ln.partner_id and ln.partner.company_id != company.pk:
            errors.append(f"{tag}: partner belongs to another company.")
        total_debit += ln.debit
        total_credit += ln.credit
    if total_debit != total_credit:
        errors.append(f"Entry is not balanced: debits {total_debit} ≠ credits {total_credit} "
                      f"(difference {total_debit - total_credit}).")
    if total_debit == 0:
        errors.append("Entry total is zero.")
    if errors:
        raise BusinessError("The entry cannot be posted.", "invalid_entry", {"errors": errors})
    check_imprest(entry, lines, user)
    # FC screen-review item #2 (2026-12-16 transaction-test report): validate the posting date --
    # including the closed/locked-period rules -- *before* the entry is ever sent for approval,
    # not only when it is actually posted. Previously these checks (and the ones above) ran only
    # once an approver had already cleared the entry, so an entry on a tax control account, or
    # dated into a closed period with no override, could be approved and then get permanently
    # stuck in "approved" with nothing able to post it (see cancel_entry() for the escape hatch).
    # dry_run=True: must not yet consume a closed-period override -- only the real post below does.
    check_posting_date(company, entry.date, user, closing=closing, entry=entry, dry_run=True)

    if (entry.state == EntryState.DRAFT and entry.is_manual
            and not ensure_approved(company, DocumentType.JOURNAL_ENTRY, entry, total_debit, user)):
        return JournalEntry.objects.get(pk=entry.pk)  # now "to_approve"

    period = check_posting_date(company, entry.date, user, closing=closing, entry=entry)
    fy = period.fiscal_year
    entry.number = Sequence.next_number(company, f"journal:{entry.journal.code}", fy.start_date.year,
                                        entry.journal.code)
    entry.lines.update(posted=True, date=entry.date)
    entry.period = period
    entry.total_debit = total_debit
    entry.total_credit = total_credit
    entry.state = EntryState.POSTED
    entry.posted_by = user
    entry.posted_at = timezone.now()
    entry.save()
    audit.record("post", entry, {"number": entry.number, "total": str(total_debit), "journal": entry.journal.code})
    from apps.integrations.events import emit
    emit(company, "journal_entry.posted", {"id": entry.pk, "number": entry.number, "date": entry.date,
                                           "total": total_debit, "source_type": entry.source_type})
    if entry.auto_reverse_date and not entry.reversal_of_id:
        if entry.auto_reverse_date <= entry.date:
            raise BusinessError("The auto-reversal date must be after the entry date.", "invalid_reverse_date")
        reverse_entry(entry, user, entry.auto_reverse_date, f"Automatic reversal of accrual {entry.number}",
                      allow_source=True)
    return entry


@transaction.atomic
def reverse_entry(entry, user, on_date=None, reason="", *, allow_source=False) -> JournalEntry:
    entry = JournalEntry.objects.select_for_update().get(pk=entry.pk)
    if entry.state != EntryState.POSTED:
        raise BusinessError("Only posted entries can be reversed.", "not_posted")
    if JournalEntry.objects.filter(reversal_of=entry).exists():
        raise BusinessError(f"Entry {entry.number} is already reversed.", "already_reversed")
    if entry.reversal_of_id:
        raise BusinessError("A reversal cannot itself be reversed; post a new entry instead.", "reversal_of_reversal")
    if entry.source_type and not allow_source:
        raise BusinessError(f"This entry was generated by a {entry.source_type}. Cancel or credit the "
                            f"source document instead.", "source_document")
    on_date = on_date or entry.date
    specs = [LineSpec(account=ln.account, debit=ln.credit, credit=ln.debit, amount_currency=-ln.amount_currency,
                      partner=ln.partner, description=ln.description, cost_center=ln.cost_center,
                      project=ln.project, sector=ln.sector, tax=ln.tax,
                      tax_base=-ln.tax_base, product=ln.product, quantity=ln.quantity, due_date=ln.due_date)
             for ln in entry.lines.select_related("account", "partner")]
    rev = create_entry(entry.company, entry.journal, on_date, specs, user=user,
                       reference=f"Reversal of {entry.number}", narration=reason or f"Reversal of {entry.number}",
                       currency=entry.currency_id, rate=entry.rate,
                       source=(entry.source_type, entry.source_id) if entry.source_type else None)
    rev.reversal_of = entry
    rev.save(update_fields=["reversal_of"])
    # FC's 2026-12-20 transaction-test report, round 4, "Approval rules": no rule covered
    # reversals at all -- they posted at once however large. Checked unconditionally here (not
    # left to post_entry()'s own manual-entry gate) so it also applies to a reversal of a non-
    # manual document (invoice, bill, ...), which is_manual would otherwise exempt entirely.
    if not ensure_approved(entry.company, DocumentType.REVERSAL, rev, entry.total_debit, user):
        return rev  # now "to_approve"; a human posts it once approved (see awaiting_posting())
    rev = post_entry(rev, user, allow_control=True)
    audit.record("reverse", entry, {"reversal": rev.number, "reason": reason})
    from apps.integrations.events import emit
    emit(entry.company, "journal_entry.reversed", {"id": entry.pk, "number": entry.number, "reversal": rev.number})
    return rev


@transaction.atomic
def cancel_entry(entry, user, reason="") -> JournalEntry:
    """Clear an entry stuck in TO_APPROVE or APPROVED without ever posting it. Added per FC's
    2026-12-16 transaction-test report (item #2/#3): post_entry() now validates an entry fully
    before it is ever sent for approval, but older or otherwise-unanticipated cases can still slip
    an unpostable entry past approval (as draft #659 did, approved on a tax control account before
    this fix existed) -- this is the only way to clear one of those, since nothing else can move
    an entry out of "approved". A DRAFT entry is deleted outright instead (see perform_destroy);
    a POSTED entry is permanent and must go through reverse_entry() instead."""
    entry = JournalEntry.objects.select_for_update().get(pk=entry.pk)
    if entry.state not in (EntryState.TO_APPROVE, EntryState.APPROVED):
        raise BusinessError(f"Entry {entry} cannot be cancelled from state '{entry.state}'.", "not_cancellable")
    if not reason:
        raise BusinessError("Please give a reason for cancelling.", "comment_required")
    old_state = entry.state
    entry.state = EntryState.CANCELLED
    update_fields = ["state"]
    # FC's 2026-12-23 round-5 addendum, new finding #2: reversal_of is a OneToOneField, so even
    # with the original "already reversed" check excluded, the DB's own unique constraint on
    # reversal_of_id would still block a second reversal from ever being created -- a cancelled
    # reversal never actually went through, so free up the original for a fresh, correct reversal
    # (this also makes get_reversed_by() stop showing it on the original -- same relation).
    if entry.reversal_of_id:
        entry.reversal_of = None
        update_fields.append("reversal_of")
    entry.save(update_fields=update_fields)
    from apps.approvals.models import ApprovalRequest
    ApprovalRequest.objects.filter(company=entry.company, document_type=DocumentType.JOURNAL_ENTRY,
                                   document_id=entry.pk, state=ApprovalRequest.State.PENDING).update(
        state=ApprovalRequest.State.CANCELLED)
    audit.record("cancel", entry, {"from_state": old_state, "reason": reason})
    return entry


def withdraw_entry(entry, user) -> JournalEntry:
    """Let the preparer pull an entry they submitted back out of approval, to fix a mistake found
    before anyone has decided it, without needing a level-3+ user to cancel it outright. FC's
    2026-12-16 transaction-test report, open item #8. Unlike cancel_entry(), this returns the
    entry to DRAFT -- editable and resubmittable -- rather than closing it permanently, and is
    restricted to the entry's own preparer rather than anyone who can create entries."""
    entry = JournalEntry.objects.select_for_update().get(pk=entry.pk)
    if entry.state != EntryState.TO_APPROVE:
        raise BusinessError(f"Entry {entry} cannot be withdrawn from state '{entry.state}'.", "not_withdrawable")
    if entry.created_by_id != user.pk:
        raise BusinessError("Only the person who submitted this entry can withdraw it.", "forbidden")
    entry.state = EntryState.DRAFT
    entry.save(update_fields=["state"])
    from apps.approvals.models import ApprovalRequest
    ApprovalRequest.objects.filter(company=entry.company, document_type=DocumentType.JOURNAL_ENTRY,
                                   document_id=entry.pk, state=ApprovalRequest.State.PENDING).update(
        state=ApprovalRequest.State.CANCELLED)
    audit.record("withdraw", entry, {})
    return entry


def settings_for(company) -> AccountingSettings:
    s, _ = AccountingSettings.objects.get_or_create(company=company)
    return s


def require_account(acc, label):
    if acc is None:
        raise BusinessError(f"No {label} account configured. Set it in Accounting Settings.", "missing_account")
    return acc


def journal_for(company, attr, label) -> Journal:
    j = getattr(settings_for(company), attr)
    if j is None:
        raise BusinessError(f"No {label} journal configured.", "missing_journal")
    return j


# --------------------------------------------------------------------------- year end

@transaction.atomic
def close_fiscal_year(fy, user) -> JournalEntry | None:
    company = fy.company
    if "ledger.year.close" not in user.permissions_for(company.pk):
        raise BusinessError("Missing permission: ledger.year.close", "forbidden")
    if fy.closed:
        raise BusinessError("Fiscal year already closed.", "year_closed")
    open_periods = fy.periods.filter(state=PeriodState.OPEN).count()
    if open_periods:
        raise BusinessError(f"{open_periods} periods are still open. Close all periods first.", "periods_open")
    drafts = JournalEntry.objects.filter(company=company, state=EntryState.DRAFT,
                                         date__gte=fy.start_date, date__lte=fy.end_date).count()
    if drafts:
        raise BusinessError(f"{drafts} draft entries exist in this year.", "drafts_in_year")
    _check_intercompany_reconciled(company, fy.end_date)
    st = settings_for(company)
    re_acc = require_account(st.retained_earnings_account, "retained earnings")
    journal = journal_for(company, "closing_journal", "closing")
    balances = (JournalLine.objects.filter(company=company, posted=True, date__gte=fy.start_date,
                                           date__lte=fy.end_date, account__account_class__in=PL_CLASSES)
                .values("account").annotate(d=Sum("debit"), c=Sum("credit")))
    specs, net = [], ZERO
    accounts = {a.pk: a for a in Account.objects.filter(pk__in=[b["account"] for b in balances])}
    for b in balances:
        bal = (b["d"] or ZERO) - (b["c"] or ZERO)
        if bal == 0:
            continue
        net += bal
        specs.append(LineSpec(account=accounts[b["account"]], debit=-bal if bal < 0 else ZERO,
                              credit=bal if bal > 0 else ZERO, description=f"Close {fy.name}"))
    entry = None
    if specs:
        # net > 0 means expenses exceeded income (a loss): debit retained earnings
        specs.append(LineSpec(account=re_acc, debit=net if net > 0 else ZERO, credit=-net if net < 0 else ZERO,
                              description=f"{'Loss' if net > 0 else 'Profit'} for {fy.name}"))
        entry = create_entry(company, journal, fy.end_date, specs, user=user, reference=f"Year-end close {fy.name}",
                             narration=f"Closing of income and expense accounts for {fy.name}", is_closing=True)
        post_entry(entry, user, allow_control=True, closing=True)
    fy.closed = True
    fy.closing_entry = entry
    fy.save(update_fields=["closed", "closing_entry", "updated_at"])
    audit.record("close_year", fy, {"net_result": str(-net), "entry": entry.number if entry else None})
    return entry


@transaction.atomic
def request_year_end_close(fy, user, *, reason=""):
    """Open a maker-checker request to run the year-end close (item #8, FC's Section 17 item 4
    review). The maker still needs ledger.year.close and the usual pre-conditions (all periods
    closed, no drafts); the closing entry is only actually posted by apply_year_end_close() once
    a second, CFO/CEO-level approver clears it."""
    company = fy.company
    if fy.closed:
        raise BusinessError("Fiscal year already closed.", "year_closed")
    if "ledger.year.close" not in user.permissions_for(company.pk):
        raise BusinessError("Missing permission: ledger.year.close", "forbidden")
    open_periods = fy.periods.filter(state=PeriodState.OPEN).count()
    if open_periods:
        raise BusinessError(f"{open_periods} periods are still open. Close all periods first.", "periods_open")
    req = YearEndCloseRequest.objects.create(company=company, fiscal_year=fy, reason=reason, created_by=user)
    if ensure_approved(company, DocumentType.YEAR_END_CLOSE, req, 0, user):
        req.state = "approved"
        req.save(update_fields=["state"])
    return req


@transaction.atomic
def apply_year_end_close(req, user):
    """Actually run the closing entry -- the only path that may ever close a fiscal year, and
    only once `req` has cleared approval. Re-validates the same pre-conditions close_fiscal_year
    always has (periods could have been reopened since the request was made)."""
    if req.state != "approved":
        raise BusinessError("This year-end close must be approved before it can be applied.", "not_approved")
    entry = close_fiscal_year(req.fiscal_year, user)
    req.state = "done"
    req.save(update_fields=["state"])
    audit.record("apply_year_end_close", req.fiscal_year, {"request": req.pk, "reason": req.reason})
    return entry


@transaction.atomic
def request_tax_rate_change(tax, user, *, proposed_rate, reason=""):
    """Open a maker-checker request to change `tax`'s rate (item #3, FC review Section 17). Never
    writes to Tax.rate directly -- see apply_tax_rate_change() for the only path that does, and
    only once this request has been approved (CFO level, per the seeded ApprovalRule)."""
    proposed_rate = D(proposed_rate)
    if not (0 <= proposed_rate <= 100):
        raise BusinessError("Rate must be between 0 and 100.", "invalid_rate")
    if proposed_rate == tax.rate:
        raise BusinessError("The proposed rate is the same as the current rate.", "no_change")
    req = TaxRateChangeRequest.objects.create(
        company=tax.company, tax=tax, current_rate=tax.rate, proposed_rate=proposed_rate, reason=reason,
        created_by=user)
    # Same "always route through approved" fallback as request_bank_change(): the seeded
    # ApprovalRule has min_amount=0 (unconditional), but if a company somehow has no matching rule
    # yet, ensure_approved() returns True without touching req.state -- still mark it "approved" so
    # apply_tax_rate_change() isn't skipped.
    if ensure_approved(tax.company, DocumentType.TAX_RATE_CHANGE, req, 0, user):
        req.state = "approved"
        req.save(update_fields=["state"])
    return req


@transaction.atomic
def apply_tax_rate_change(req, user):
    """Copy the proposed rate onto the real Tax row -- the only place that ever writes to
    Tax.rate for an existing code."""
    if req.state != "approved":
        raise BusinessError("This rate change must be approved before it can be applied.", "not_approved")
    tax = req.tax
    tax.rate = req.proposed_rate
    tax.save(update_fields=["rate"])
    req.state = "done"
    req.save(update_fields=["state"])
    audit.record("apply_tax_rate_change", tax, {"request": req.pk, "old_rate": str(req.current_rate),
                                                "new_rate": str(req.proposed_rate)})
    return tax


def finalize_cit_worksheet(ws, user):
    """Item #24 -- lock the worksheet once the Financial Controller is done with it. Purely a
    flag: booking tax_due is a normal manual journal entry against the existing Corporate
    Income Tax Expense/Payable accounts, same as before this worksheet existed."""
    if ws.state == CitWorksheetState.FINAL:
        raise BusinessError("This worksheet is already final.", "already_final")
    ws.state = CitWorksheetState.FINAL
    ws.save(update_fields=["state"])
    audit.record("finalize", ws, {"tax_due": str(ws.tax_due)})
    return ws


def reopen_cit_worksheet(ws, user):
    if ws.state == CitWorksheetState.DRAFT:
        raise BusinessError("This worksheet is already in draft.", "already_draft")
    ws.state = CitWorksheetState.DRAFT
    ws.save(update_fields=["state"])
    audit.record("reopen", ws, {})
    return ws
